# -*- coding: utf-8 -*-
"""复盘板块：读取今日打卡、错题与学习画像，调用内嵌 AI 复盘并更新画像。"""
import os, re, json, time, queue, threading, subprocess, datetime, traceback
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from ui_kit import RoundButton
from platform_utils import open_external
from PIL import Image, ImageTk
import practice_store as PS
import llm_client as LC
from memory_store import MemoryStore, build_learning_context, profile_recent, ANTI_HALLUCINATION_RULES
from settings_gui import open_settings

APP_DIR = Path(__file__).resolve().parent

QID_RE = re.compile(r"(?<![A-Za-z0-9])Q\d{2,}(?![A-Za-z0-9])")


def strip_qids(text):
    """面向学生的复盘正文/回答禁止出现 Q 编号/题号；题号只留给画像与记忆。"""
    if not text:
        return text
    t = str(text)
    t = re.sub(r"[（(\[【]\s*(?:Q\d{2,}\s*[、,，;；/和及与]?\s*)+[）)\]】]", "", t)
    t = re.sub(r"(?m)^\s*Q\d{2,}\s*[：:、,，\-—–]?\s*", "", t)
    t = re.sub(r"第\s*\d+\s*题\s*[：:、,，]?\s*", "", t)
    t = re.sub(r"(?<![A-Za-z0-9])Q\d{2,}(?![A-Za-z0-9])\s*[、,，;；:：]?", "", t)
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r"\(\s*\)|（\s*）|\[\s*\]|【\s*】", "", t)
    t = re.sub(r"[ \t]+([，。；：])", r"\1", t)
    return t

FONT = "Noto Sans CJK SC"


class ReviewWindow:
    def __init__(self, master, data_dir: Path, date_str: str, unit_date: str, on_done=None):
        self.master = master
        self.data_dir = Path(data_dir)
        self.date_str = date_str
        self.unit_date = unit_date or date_str
        self.on_done = on_done
        self.q = queue.Queue()
        self.busy = False
        self.follow_n = 0
        self.qb = json.load(open(self.data_dir / "question_bank.json", encoding="utf-8"))["records"]
        self.qmap = {q["id"]: q for q in self.qb}
        self.plan = json.load(open(self.data_dir / "plan.json", encoding="utf-8"))
        now = datetime.datetime.now()
        self.session = "软考复盘-" + now.strftime("%Y%m%d-%H%M%S") + f"-{now.microsecond//1000:03d}"
        self.win = tk.Toplevel(master)
        self.win.title(f"复盘 · 今日错题与学情 · {date_str}")
        self.win.geometry("1040x860")
        self.win.minsize(900, 700)
        self.win.configure(bg="#ECF3FC")
        self.win.protocol("WM_DELETE_WINDOW", self._close)
        self._build()
        self.refresh_summary()

    def _f(self, size=10, bold=False):
        return (FONT, int(round(size)), "bold" if bold else "normal")

    def _close(self):
        self.win.destroy()

    def _build(self):
        top = tk.Frame(self.win, bg="#ECF3FC")
        top.pack(fill="x", padx=16, pady=(8, 4))
        try:
            self._banner_rev = ImageTk.PhotoImage(Image.open(APP_DIR / "assets" / "glass_banner_review.png"))
            tk.Label(top, image=self._banner_rev, bg="#ECF3FC", bd=0).pack(side="left")
        except Exception:
            self._banner_rev = None
        RoundButton(top, text="返回任务", command=self._close, font=self._f(9.5), padx=10, pady=4).pack(side="right")
        RoundButton(top, text="打开学习画像", command=self._open_profile, font=self._f(9.5), padx=10, pady=4).pack(side="right", padx=6)

        self.lbl_sess = tk.Label(self.win, text=f"复盘会话：{self.session} ｜ 日期 {self.date_str} ｜ 内容单元 {self.unit_date}", font=self._f(9), bg="#ECF3FC", fg="#64748B", anchor="w")
        self.lbl_sess.pack(fill="x", padx=18)

        # summary panel
        sumbox = tk.Frame(self.win, bg="#FFFFFF", highlightthickness=1, highlightbackground="#D3E2F5")
        sumbox.pack(fill="x", padx=16, pady=(4, 6))
        self.lbl_sum = tk.Label(sumbox, text="", font=self._f(10.5, True), bg="#FFFFFF", fg="#0F172A", justify="left", anchor="w")
        self.lbl_sum.pack(fill="x", padx=12, pady=(8, 2))
        self.txt_wrong = tk.Text(sumbox, height=5, font=self._f(9.5), bg="#FFFFFF", fg="#334155", relief="flat", wrap="word")
        self.txt_wrong.pack(fill="x", padx=10, pady=(0, 8))
        self.txt_wrong.configure(state="disabled")

        # self report
        tk.Label(self.win, text="复盘自述（可选）：今天哪题/哪个知识点最没把握？错题现在懂了没？明天先补什么？", font=self._f(9.5), bg="#ECF3FC", fg="#334155").pack(anchor="w", padx=18)
        self.txt_self = tk.Text(self.win, height=3, font=self._f(10), wrap="word")
        self.txt_self.pack(fill="x", padx=16, pady=(2, 4))

        bar = tk.Frame(self.win, bg="#ECF3FC"); bar.pack(fill="x", padx=16, pady=(0, 6))
        self.btn_review = RoundButton(bar, text="AI 开始复盘（并更新学习画像）", command=self.start_review,
                                      font=self._f(10.5, True), bg="#7C3AED", fg="#FFFFFF", padx=14, pady=6)
        self.btn_review.pack(side="left")
        self.lbl_status = tk.Label(bar, text="就绪", font=self._f(9), bg="#ECF3FC", fg="#64748B")
        self.lbl_status.pack(side="left", padx=12)

        # report area
        wrap = tk.Frame(self.win, bg="#FFFFFF", highlightthickness=1, highlightbackground="#D3E2F5")
        wrap.pack(fill="both", expand=True, padx=16, pady=(0, 4))
        self.chat = tk.Text(wrap, wrap="word", font=self._f(10), bg="#FFFFFF", fg="#111111", relief="flat", padx=10, pady=8, state="disabled")
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.chat.yview)
        self.chat.configure(yscrollcommand=sb.set); self.chat.pack(side="left", fill="both", expand=True); sb.pack(side="right", fill="y")
        self.chat.tag_configure("head", font=self._f(10.5, True), foreground="#1E3A8A", spacing1=6)
        self.chat.tag_configure("body", font=self._f(10), foreground="#111111", spacing3=6)
        self.chat.tag_configure("me", font=self._f(10, True), foreground="#4F46E5", spacing1=6)

        # followup
        fu = tk.Frame(self.win, bg="#ECF3FC"); fu.pack(fill="x", padx=16, pady=(0, 10))
        self.txt_follow = tk.Text(fu, height=2, font=self._f(10), wrap="word")
        self.txt_follow.pack(side="left", fill="x", expand=True)
        self.btn_follow = RoundButton(fu, text="继续追问", command=self.follow_up, font=self._f(10), bg="#2563EB", fg="#FFFFFF", padx=12, pady=5)
        self.btn_follow.pack(side="right", padx=(8, 0))
        self._append("head", "复盘说明")
        self._append("body", "点上面的开始按钮：内嵌 AI 会读取今日打卡、每日题库错题、学习画像，生成复盘报告并追加更新学习画像；复盘完成后“复盘”任务会自动勾选。也可以先写复盘自述再点。")

    def _open_profile(self):
        try:
            p = self.data_dir / "profile" / "learning_profile.md"
            if os.name != "nt":
                open_external(p)
            else:
                os.startfile(str(p))
        except Exception as e:
            messagebox.showinfo("学习画像", str(e))

    def _append(self, tag, text):
        self.chat.configure(state="normal")
        self.chat.insert("end", text.strip() + "\n\n", tag)
        self.chat.configure(state="disabled")
        self.chat.see("end")

    def _wrong_block(self):
        st = PS.stats(self.data_dir, "daily")
        acc = f"{st['accuracy']*100:.0f}%" if st["accuracy"] is not None else "—"
        n, c = PS.attempts_on(self.data_dir, "daily", self.date_str)
        lines = ["（内部溯源用 qid：仅用于画像/记忆，禁止把 Q 编号或题号写进面向学生的正文）",
                 f"每日任务题库：已练 {st['seen']} 题（每日任务不统计正确率），累计错题本 {st['wrong']} 题；今日答题 {n} 题。错题本一旦进入不移除。"]
        tod = PS.wrong_details(self.data_dir, "daily", date=self.date_str)
        if tod:
            lines.append("今日错题：")
            for x in tod[:20]:
                q = self.qmap.get(x["qid"], {})
                stem = q.get("text", "")
                import re
                stem = re.sub(r"^试题\s*\d+\s*[-—–－一]\s*【[^】]*】", "", stem).strip()
                stem = re.split(r"(?=[A-D][\.．、])", stem)[0].strip()[:50]
                ch = x.get("first_chosen") or "未记录"
                lines.append(f"- {x['qid']}｜第{q.get('chapter','?')}章｜{q.get('source','')}｜p{q.get('page','?')}｜首答 {ch}｜正确答案 {q.get('answer','?')}｜重做 {x.get('times',1)} 次｜{stem}")
        return "\n".join(lines)

    def refresh_summary(self):
        try:
            pf = self.data_dir / "progress" / f"{self.date_str}.json"
            task_txt = "无打卡文件"
            if pf.exists():
                p = json.load(open(pf, encoding="utf-8"))
                its = p.get("items", [])
                done = sum(1 for x in its if x.get("status") == "done")
                undone = [x.get("tag") for x in its if x.get("status") == "undone"]
                task_txt = f"今日任务 {done}/{len(its)} 完成" + (f"；未完成：{'、'.join(undone)}" if undone else "")
            st = PS.stats(self.data_dir, "daily")
            self.lbl_sum.configure(text=f"{task_txt} ｜ 累计错题本 {st['wrong']} 题")
            block = self._wrong_block()
            self.txt_wrong.configure(state="normal"); self.txt_wrong.delete("1.0", "end"); self.txt_wrong.insert("1.0", block); self.txt_wrong.configure(state="disabled")
        except Exception:
            pass

    def start_review(self):
        if self.busy:
            return
        if not LC.is_configured(data_dir=self.data_dir):
            if messagebox.askyesno("API 未配置", "尚未配置内嵌大模型 API Key。现在打开 API 设置？", parent=self.win):
                open_settings(self.win, self.data_dir)
            return
        self.busy = True
        self.btn_review.configure(state="disabled", text="AI 复盘中…")
        self.btn_follow.configure(state="disabled")
        self.lbl_status.configure(text="AI 正在复盘（约 10–40 秒）…")
        self_report = self.txt_self.get("1.0", "end").strip()
        threading.Thread(target=self._worker, args=("main", self_report), daemon=True).start()
        self.win.after(500, self._poll)

    def follow_up(self):
        if self.busy:
            return
        q = self.txt_follow.get("1.0", "end").strip()
        if not q:
            return
        self.txt_follow.delete("1.0", "end")
        self._append("me", "你：" + q)
        self.busy = True
        self.btn_review.configure(state="disabled")
        self.btn_follow.configure(state="disabled")
        self.lbl_status.configure(text="AI 回答中…")
        self.follow_n += 1
        threading.Thread(target=self._worker, args=("follow", q), daemon=True).start()
        self.win.after(500, self._poll)

    def _append_profile(self, text, tag="复盘"):
        text = str(text or "").strip()
        if not text:
            return
        pp = self.data_dir / "profile" / "learning_profile.md"
        pp.parent.mkdir(parents=True, exist_ok=True)
        try:
            old = pp.read_text(encoding="utf-8") if pp.exists() else "# 学习画像\n"
        except Exception:
            old = ""
        pp.write_text(old.rstrip() + f"\n\n- {self.date_str}（{tag}）：{text}\n", encoding="utf-8")

    def _build_main_prompt(self, self_report):
        prof = profile_recent(self.data_dir / "profile" / "learning_profile.md", self.date_str, days=14, max_chars=1400)
        mem = MemoryStore(self.data_dir)
        ctx = build_learning_context(mem, self.data_dir / "profile" / "learning_profile.md", self.date_str, since_days=14, limit=8)
        return f"""今日日期：{self.date_str}，内容单元：{self.unit_date}。
【今日复盘数据（来自本程序题库数据库，实时事实）】
{self._wrong_block()}

{ctx}

【近期学习画像（仅近14天）】
{prof or '（暂无）'}

【学生复盘自述】
{self_report or '（未填写）'}
"""
    def _build_main_user(self, self_report):
        base = self._build_main_prompt(self_report)
        return base + """
【输出要求】只输出一个合法 JSON 对象：
{
 "report_md": "面向学生的复盘报告 Markdown（禁止出现 Q 编号/题号；六段：今日概览 / 最需要补的知识点（按主题归纳、说人话、逐点讲透） / 易混概念对比或知识框架 / 错因归类 / 明日三步 / 一段提醒；1200–1800字）",
 "profile_update": "内部画像用：本次复盘要追加的 1–6 行要点（可带 qid/章节依据；不写进 report_md；没有则空）",
 "summary": "≤30字摘要"
}
要求：
1. report_md 是给学生看的正文：**禁止出现任何 Q 编号或题号（如 Q0603、第 3 题）**；不要以题号做标题或索引。profile_update 是内部记忆，可保留 qid/章节/页码供溯源。
2. 先按知识点主题归纳 2–4 个最需要补的内容，用直白通俗的人话讲清楚：一句话结论 → 专业术语用大白话解释 → 与相邻概念的边界 → 这类题怎么识别（题眼） → 为什么会错 → 小例子或记忆口诀。保留必要专业术语，但语言要像老师当面讲，不要堆术语、不要只给“看第几页/重做某题”的指针。
3. 六段：今日概览 / 最需要补的知识点（按主题归纳，逐点讲透） / 易混概念对比或知识框架 / 错因归类（概念混淆/未读先做/审题/记忆/计算） / 明日三步 / 一段提醒；1200–1800 字。
4. 结合学习画像判断是否重复；给出明天可执行的 3 步。
5. 禁止推算或写出“每日任务正确率/首答正确率”（如 12/20=60%），只用“已练 X 题、错题 Y 题”描述。
6. 事实只以今日实时复盘数据为准；学习记忆/画像只是带日期的历史线索，若与实时数据冲突以实时数据为准，并在 profile_update 中纠正旧认识；不得编造题目、分数、进度或日期。

""" + "\n".join(ANTI_HALLUCINATION_RULES)

    def _build_follow_messages(self, q):
        prof = profile_recent(self.data_dir / "profile" / "learning_profile.md", self.date_str, days=14, max_chars=1200)
        system = ("你是软考高项复盘教练，正在同一场复盘中回答学生的追问。"
                  "用直白通俗的人话回答，先结论再解释，讲清知识点而不是指题号；回答正文禁止 Q 编号/题号（profile_update 可留内部溯源）；只输出 JSON："
                  "{\"answer\":\"回答正文\",\"profile_update\":\"如需追加到画像的≤3行要点，否则空\",\"tags\":[\"关键词\"]}。")
        memctx = build_learning_context(MemoryStore(self.data_dir), self.data_dir / "profile" / "learning_profile.md", self.date_str, since_days=14, limit=8)
        user = f"""【今日复盘背景】
{self._wrong_block()}
{memctx}
【近期学习画像（仅近14天）】
{prof or '（暂无）'}
【防幻觉规则】
{chr(10).join(ANTI_HALLUCINATION_RULES)}
【学生追问】
{q}
"""
        mem = MemoryStore(self.data_dir)
        msgs = [{"role": "system", "content": system}]
        for role, content, ts in mem.recent_messages(self.session, 6):
            if role in ("user", "assistant"):
                msgs.append({"role": role, "content": str(content)[:1000]})
        msgs.append({"role": "user", "content": user})
        return msgs

    def _worker(self, kind, payload):
        ok, ans = False, ""
        try:
            if not LC.is_configured(data_dir=self.data_dir):
                raise LC.LLMError("尚未配置 API Key，请先点“API 设置”填写。")
            mem = MemoryStore(self.data_dir)
            if kind == "main":
                msgs = [{"role": "system", "content": "你是一位严谨的软考高项复盘教练，只输出合法 JSON。"},
                        {"role": "user", "content": self._build_main_user(payload)}]
                j = LC.chat_json(msgs, data_dir=self.data_dir, max_tokens=7000, temperature=0.3)
                ans = strip_qids(str(j.get("report_md") or "")).strip()
                if not ans:
                    raise LC.LLMError("模型没有返回 report_md")
                ap = self.data_dir / "analysis"; ap.mkdir(parents=True, exist_ok=True)
                (ap / f"review_{self.date_str}.md").write_text(ans, encoding="utf-8")
                self._append_profile(j.get("profile_update"), "复盘")
                mem.add("review", f"{self.date_str} 复盘：{str(j.get('profile_update') or ans)[:300]}", "复盘", "review", date_key=self.date_str)
                mem.add_message(self.session, "user", payload or "（未填写复盘自述）")
                mem.add_message(self.session, "assistant", ans)
                try:
                    with open(self.data_dir / "review_log.jsonl", "a", encoding="utf-8") as f:
                        f.write(json.dumps({"ts": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                                            "date": self.date_str, "session": self.session,
                                            "self_report": payload}, ensure_ascii=False) + "\n")
                except Exception:
                    pass
            else:
                msgs = self._build_follow_messages(payload)
                j = LC.chat_json(msgs, data_dir=self.data_dir, max_tokens=5000, temperature=0.35)
                ans = strip_qids(str(j.get("answer") or "")).strip()
                if not ans:
                    raise LC.LLMError("模型没有返回 answer")
                if j.get("profile_update"):
                    self._append_profile(j.get("profile_update"), "复盘追问")
                mem.add("qa", f"{self.date_str} 复盘追问：{payload[:100]}\n答：{ans[:300]}", "复盘", "review", date_key=self.date_str)
                mem.add_message(self.session, "user", payload)
                mem.add_message(self.session, "assistant", ans)
            ok = True
        except Exception as e:
            ans = f"（调用失败：{e}）"
            try:
                (self.data_dir / "logs").mkdir(parents=True, exist_ok=True)
                (self.data_dir / "logs" / f"review_{self.date_str}_{kind}.err.log").write_text(traceback.format_exc(), encoding="utf-8")
            except Exception:
                pass
        self.q.put((kind, ok, ans))

    def _poll(self):
        try:
            kind, ok, ans = self.q.get_nowait()
        except queue.Empty:
            try:
                if self.busy:
                    self.win.after(500, self._poll)
            except Exception:
                pass
            return
        self.busy = False
        try:
            self.btn_review.configure(state="normal", text="AI 开始复盘（并更新学习画像）")
            self.btn_follow.configure(state="normal")
            self.lbl_status.configure(text="复盘完成 ✔" if ok else "复盘失败")
            self._append("head", "复盘报告" if kind == "main" else "追问回答")
            self._append("body", ans)
            if kind == "main" and ok:
                try:
                    if callable(self.on_done):
                        self.on_done()
                except Exception:
                    pass
                self.refresh_summary()
        except Exception:
            pass
