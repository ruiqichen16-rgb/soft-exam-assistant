# -*- coding: utf-8 -*-
"""问答窗口：每次点击“问答”新建独立 AI 会话；读取 data/tutor 学情记忆；
回答后由内嵌 AI 追加更新 learning_profile.md / style_guide.md / knowledge_notes.md。
"""
import os, re, json, time, queue, threading, subprocess, datetime, traceback, hashlib, shutil, io, base64
from pathlib import Path
import tkinter as tk
from ui_kit import RoundButton
from platform_utils import open_external
import practice_store as PS
import llm_client as LC
from memory_store import MemoryStore, build_learning_context, ANTI_HALLUCINATION_RULES
from settings_gui import open_settings
from tkinter import messagebox, ttk, filedialog
from PIL import Image, ImageGrab, ImageTk

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("PLAN_APP_DATA", str(APP_DIR / "data")))
TUTOR_DIR = DATA_DIR / "tutor"
INBOX = TUTOR_DIR / "inbox"
OUTBOX = TUTOR_DIR / "outbox"
QA_LOG = TUTOR_DIR / "qalog.jsonl"
LOG_DIR = DATA_DIR / "logs"
QA_IMG_DIR = DATA_DIR / "qa_images"
FONT = "Noto Sans CJK SC"


class QAWindow:
    def __init__(self, master, date_str: str, unit_date: str = None, on_close=None):
        self.master = master
        self.date_str = date_str
        self.unit_date = unit_date or date_str
        self.on_close = on_close
        self.q = queue.Queue()
        self.busy = False
        self.session = ""
        self.turn = 0
        self.pending_images = []
        QA_IMG_DIR.mkdir(parents=True, exist_ok=True)
        TUTOR_DIR.mkdir(parents=True, exist_ok=True)
        INBOX.mkdir(parents=True, exist_ok=True)
        OUTBOX.mkdir(parents=True, exist_ok=True)
        try:
            self.qb = json.load(open(DATA_DIR / "question_bank.json", encoding="utf-8"))["records"]
        except Exception:
            self.qb = []

        self.win = tk.Toplevel(master)
        self.win.title("问答 · 软考学习答疑")
        self.win.geometry("1020x820")
        self.win.minsize(860, 640)
        self.win.configure(bg="#ECF3FC")
        self.win.protocol("WM_DELETE_WINDOW", self._close)
        self._build_ui()
        self._refresh_attach()
        self.new_conversation()

    def _f(self, size=10, bold=False):
        return (FONT, int(round(size)), "bold" if bold else "normal")

    # ---------- UI ----------
    def _build_ui(self):
        top = tk.Frame(self.win, bg="#ECF3FC")
        top.pack(fill="x", padx=16, pady=(8, 4))
        try:
            self._banner_qa = ImageTk.PhotoImage(Image.open(APP_DIR / "assets" / "glass_banner_qa.png").resize((600, 45)))
            tk.Label(top, image=self._banner_qa, bg="#ECF3FC", bd=0).pack(side="left")
        except Exception:
            self._banner_qa = None
        tk.Button  # noqa
        RoundButton(top, text="返回任务", command=self._close, font=self._f(9.5), relief="groove", padx=10).pack(side="right")
        RoundButton(top, text="打开记忆文件夹", command=self._open_memory, font=self._f(9.5), relief="groove", padx=10).pack(side="right", padx=6)
        RoundButton(top, text="新对话", command=self.new_conversation, font=self._f(9.5, True), bg="#233B5D", fg="#FFFFFF", relief="flat", padx=12).pack(side="right", padx=6)
        RoundButton(top, text="粘贴图片", command=self.paste_image, font=self._f(9.5), relief="groove", padx=10).pack(side="right", padx=4)
        RoundButton(top, text="选图", command=self.choose_image, font=self._f(9.5), relief="groove", padx=10).pack(side="right", padx=4)

        self.lbl_sess = tk.Label(self.win, text="", font=self._f(9), bg="#ECF3FC", fg="#666666", anchor="w")
        self.lbl_sess.pack(fill="x", padx=18)

        wrap = tk.Frame(self.win, bg="#FFFFFF", highlightthickness=1, highlightbackground="#D3E2F5")
        wrap.pack(fill="both", expand=True, padx=16, pady=(4, 6))
        self.chat = tk.Text(wrap, wrap="word", font=self._f(10.5), bg="#FFFFFF", fg="#1B1B1B",
                            relief="flat", padx=12, pady=10, state="disabled")
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.chat.yview)
        self.chat.configure(yscrollcommand=sb.set)
        self.chat.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.chat.tag_configure("user", foreground="#1F4E79", font=self._f(10.5, True), spacing1=6, spacing3=2)
        self.chat.tag_configure("tutor", foreground="#111111", font=self._f(10.5), spacing1=4, spacing3=8)
        self.chat.tag_configure("sys", foreground="#777777", font=self._f(9), spacing1=2, spacing3=4)

        self.attach_frame = tk.Frame(self.win, bg="#ECF3FC")
        self.attach_frame.pack(fill="x", padx=16, pady=(0, 2))
        self.attach_label = tk.Label(self.attach_frame, text="", font=self._f(9), bg="#ECF3FC", fg="#475569", anchor="w")
        self.attach_label.pack(side="left")
        RoundButton(self.attach_frame, text="清空图片", command=self.clear_images, font=self._f(8.5), padx=8, pady=2).pack(side="right")
        inp = tk.Frame(self.win, bg="#ECF3FC")
        inp.pack(fill="x", padx=16, pady=(0, 12))
        self.txt = tk.Text(inp, height=4, font=self._f(10.5), wrap="word", bg="#FFFFFF", fg="#111111", relief="solid", bd=1)
        self.txt.pack(side="left", fill="x", expand=True)
        self.txt.bind("<Control-v>", self._on_paste_event)
        self.txt.bind("<Control-V>", self._on_paste_event)
        self.txt.bind("<Command-v>", self._on_paste_event)
        self.txt.bind("<Control-Return>", lambda e: (self._send(), "break")[1])
        right = tk.Frame(inp, bg="#ECF3FC")
        right.pack(side="left", fill="y", padx=(8, 0))
        self.btn_send = RoundButton(right, text="发送\n(Ctrl+Enter)", command=self._send, font=self._f(10, True),
                                  bg="#233B5D", fg="#FFFFFF", activeforeground="#FFFFFF", activebackground="#1B2F4B",
                                  relief="flat", padx=14, pady=8)
        self.btn_send.pack(fill="x")
        self.lbl_status = tk.Label(right, text="就绪", font=self._f(8.5), bg="#ECF3FC", fg="#666666")
        self.lbl_status.pack(pady=(4, 0))

    def _refresh_attach(self):
        try:
            n = len(self.pending_images)
            if n:
                names = "、".join(Path(x["path"]).name for x in self.pending_images)
                self.attach_label.configure(text=f"已附加图片 {n} 张：{names}（发送时一起提交）")
            else:
                self.attach_label.configure(text="支持在输入框 Ctrl+V 粘贴图片；也可点顶部“粘贴图片/选图”。")
        except Exception:
            pass

    def clear_images(self):
        self.pending_images = []
        self._refresh_attach()

    def _add_image(self, im):
        try:
            QA_IMG_DIR.mkdir(parents=True, exist_ok=True)
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGB")
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
            path = QA_IMG_DIR / f"qa_{stamp}.png"
            im.save(path, "PNG")
            self.pending_images.append({"path": str(path)})
            if len(self.pending_images) > 4:
                self.pending_images = self.pending_images[-4:]
            self._refresh_attach()
            self.lbl_status.configure(text=f"已添加图片（{len(self.pending_images)} 张）")
            return True
        except Exception as e:
            messagebox.showwarning("图片附加失败", str(e), parent=self.win)
            return False

    def _grab_clipboard(self):
        try:
            g = ImageGrab.grabclipboard()
            if isinstance(g, Image.Image):
                return g
            if isinstance(g, list):
                for f in g:
                    fp = str(f)
                    if os.path.isfile(fp) and fp.lower().endswith((".png", ".jpg", ".jpeg", ".bmp", ".webp")):
                        return Image.open(fp)
        except Exception:
            pass
        try:
            r = subprocess.run(["xclip", "-selection", "clipboard", "-t", "image/png", "-o"], capture_output=True, timeout=2)
            if r.returncode == 0 and r.stdout:
                return Image.open(io.BytesIO(r.stdout))
        except Exception:
            pass
        return None

    def paste_image(self):
        im = self._grab_clipboard()
        if im is None:
            messagebox.showinfo("粘贴图片", "剪贴板里没有图片。请先截图或复制图片后重试；Docker 版也可把图片放进共享文件夹再用“选图”。", parent=self.win)
            return False
        return self._add_image(im)

    def _on_paste_event(self, event=None):
        if self.paste_image():
            return "break"
        return None

    def choose_image(self):
        try:
            QA_IMG_DIR.mkdir(parents=True, exist_ok=True)
            p = filedialog.askopenfilename(parent=self.win, initialdir=str(QA_IMG_DIR),
                                           title="选择图片",
                                           filetypes=[("图片", "*.png *.jpg *.jpeg *.bmp *.webp *.gif"), ("所有文件", "*.*")])
            if not p:
                return
            return self._add_image(Image.open(p))
        except Exception as e:
            messagebox.showwarning("选图失败", str(e), parent=self.win)

    def _append(self, who, text):
        self.chat.configure(state="normal")
        if who == "user":
            self.chat.insert("end", "你：\n", "user")
            self.chat.insert("end", text.strip() + "\n\n", "tutor")
        elif who == "tutor":
            self.chat.insert("end", "老师：\n", "user")
            self.chat.insert("end", text.strip() + "\n\n", "tutor")
        else:
            self.chat.insert("end", text.strip() + "\n\n", "sys")
        self.chat.configure(state="disabled")
        self.chat.see("end")

    def update_date(self, date_str, unit_date=None):
        self.date_str = date_str
        self.unit_date = unit_date or date_str

    def _open_memory(self):
        try:
            if os.name != "nt":
                open_external(TUTOR_DIR)
            else:
                os.startfile(str(TUTOR_DIR))
        except Exception:
            pass

    def _close(self):
        try:
            if callable(self.on_close):
                self.on_close()
        except Exception:
            pass
        self.win.destroy()

    # ---------- session ----------
    def new_conversation(self):
        if self.busy:
            messagebox.showinfo("问答", "老师正在回答，请稍候再开新对话。")
            return
        now = datetime.datetime.now()
        stamp = now.strftime("%Y%m%d-%H%M%S") + f"-{now.microsecond // 1000:03d}"
        self.session = f"软考问答-{stamp}"
        self.turn = 0
        self.chat.configure(state="normal"); self.chat.delete("1.0", "end"); self.chat.configure(state="disabled")
        self.lbl_sess.configure(text=f"本次新对话：{self.session} ｜ 依据文件夹：{TUTOR_DIR} ｜ 日期锚点：{self.date_str}")
        # 记忆摘要
        try:
            prof = (TUTOR_DIR / "learning_profile.md").read_text(encoding="utf-8")
            notes = (TUTOR_DIR / "knowledge_notes.md").read_text(encoding="utf-8")
            has_notes = "（暂无记录）" not in notes
            tail = [x for x in prof.splitlines() if x.strip()][-2:]
            n_notes = sum(1 for ln in notes.splitlines() if ln.startswith("## "))
            self._append("sys", f"已载入学情记忆：learning_profile.md、style_guide.md、knowledge_notes.md（{'已有 ' + str(n_notes) + ' 条知识记录' if has_notes else '暂无知识记录，首次问答后开始固化'}）。")
        except Exception:
            self._append("sys", "已载入 data/tutor 学情记忆文件夹。")
        self._append("tutor", "可以开始了。直接说哪里没懂、哪道题绕，或者想让我用什么讲法；我会按你的学情记忆来回答，并把这次要点写回记忆文件夹。")

    # ---------- snapshot ----------
    def _read_json(self, p, default=None):
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:
            return default

    def _study_snapshot(self):
        lines = []
        try:
            plan = self._read_json(DATA_DIR / "plan.json", {}) or {}
            day = plan.get("days", {}).get(getattr(self, "unit_date", self.date_str))
            if day:
                lines.append(f"【当前计划】{self.date_str} {day.get('week')} {day.get('phase')}")
                for it in day.get("items", []):
                    tg = str(it.get("tag", "")); tx = str(it.get("text", ""))
                    if tx.startswith(tg + "："):
                        tx = tx[len(tg) + 1:]
                    lines.append(f"- {tg}：{tx}")
            # last 7 days progress
            pdir = DATA_DIR / "progress"
            d0 = datetime.date.fromisoformat(self.date_str)
            prog_lines = []
            for k in range(7):
                d = d0 - datetime.timedelta(days=k)
                f = pdir / f"{d.isoformat()}.json"
                if not f.exists():
                    continue
                p = self._read_json(f, {}) or {}
                its = p.get("items", [])
                done = sum(1 for x in its if x.get("status") == "done")
                undone = [x for x in its if x.get("status") == "undone"]
                s = f"- {d.isoformat()}：{done}/{len(its)} 完成"
                if undone:
                    s += "；未完成：" + "；".join(f"{x.get('tag')}（{str(x.get('remark') or '无备注')[:40]}）" for x in undone[:4])
                prog_lines.append(s)
            lines.append("【近 7 天打卡】\n" + ("\n".join(prog_lines) if prog_lines else "尚无打卡记录"))
            # practice (per-module stores)
            qm = {q["id"]: q for q in self.qb}
            st = PS.stats(DATA_DIR, "daily")
            n_today, c_today = PS.attempts_on(DATA_DIR, "daily", self.date_str)
            acc = f"{st['accuracy']*100:.0f}%" if st["accuracy"] is not None else "—"
            wrongs = PS.wrong_details(DATA_DIR, "daily")
            chs = {}
            for x in wrongs:
                ch = qm.get(x["qid"], {}).get("chapter", 0)
                chs[ch] = chs.get(ch, 0) + 1
            top = sorted(chs.items(), key=lambda x: -x[1])[:4]
            lines.append(f"【每日任务题库】已练 {st['seen']} 题，累计错题本 {st['wrong']} 题；今日答题 {n_today} 题（每日任务不统计正确率）" +
                         (f"；错题最多章节：{top}" if top else ""))
            for m in ("random", "chapter", "recent", "custom"):
                sm = PS.stats(DATA_DIR, m)
                lines.append(f"【{m} 板块】已练 {sm['seen']}，错题本 {sm['wrong']}")
            try:
                prof = (DATA_DIR / "profile" / "learning_profile.md").read_text(encoding="utf-8")
                lines.append("【学习画像摘录】\n" + prof[:900])
            except Exception:
                pass
            # latest analysis
            mds = sorted((DATA_DIR / "analysis").glob("*.md")) if (DATA_DIR / "analysis").exists() else []
            if mds:
                txt = mds[-1].read_text(encoding="utf-8")
                lines.append(f"【最近分析 {mds[-1].name} 摘录】\n{txt[:500]}")
            lines.append(build_learning_context(MemoryStore(DATA_DIR), DATA_DIR / "profile" / "learning_profile.md", self.date_str, since_days=14, limit=8))
        except Exception:
            pass
        return "\n".join(lines) if lines else "（暂无学习过程数据）"

    # ---------- ask ----------
    def _send(self):
        if self.busy:
            return
        if not LC.is_configured(data_dir=DATA_DIR):
            if messagebox.askyesno("API 未配置", "尚未配置内嵌大模型 API Key。现在打开 API 设置？", parent=self.win):
                open_settings(self.win, DATA_DIR)
            return
        qtext = self.txt.get("1.0", "end").strip()
        images = [x["path"] for x in self.pending_images]
        if not qtext and not images:
            return
        if not qtext:
            qtext = "请解释图片中的题目。"
        self.txt.delete("1.0", "end")
        self._append("user", qtext + (f"（附图 {len(images)} 张）" if images else ""))
        self.pending_images = []
        self._refresh_attach()
        self.busy = True
        self.turn += 1
        self.btn_send.configure(state="disabled", text="思考中…")
        self.lbl_status.configure(text="AI 思考中（中速推理）…")
        turn_id = f"{self.session}_t{self.turn:02d}"
        threading.Thread(target=self._ask_worker, args=(qtext, turn_id, images), daemon=True).start()
        self.win.after(500, self._poll)

    def _build_messages(self, question, mem, images=None):
        prof_t = ""
        prof_m = ""
        style = ""
        notes = ""
        try:
            prof_t = (TUTOR_DIR / "learning_profile.md").read_text(encoding="utf-8")[:1600]
        except Exception:
            pass
        try:
            prof_m = (DATA_DIR / "profile" / "learning_profile.md").read_text(encoding="utf-8")[:1600]
        except Exception:
            pass
        try:
            style = (TUTOR_DIR / "style_guide.md").read_text(encoding="utf-8")[:900]
        except Exception:
            pass
        try:
            notes = (TUTOR_DIR / "knowledge_notes.md").read_text(encoding="utf-8")[-1800:]
        except Exception:
            pass
        recall = mem.search(question, limit=5)
        recall_txt = "\n".join(f"- [{r[1]}] {str(r[2])[:220]}" for r in recall) or "（暂无）"
        system = ("你是一位严谨、会讲人话的软考高项辅导老师，正在给学生一对一答疑。"
                  "先给一句话结论，再用生活化比方/分步解释，最后给一个现在就能做的小动作；中文，少堆术语。"
                  "必须结合下面的学习画像、讲法规则和学生最近学情来调整讲法。"
                  "事实以【学情快照】为准；学习记忆/画像是带日期的历史线索，可能过时，冲突时以学情快照为准，不得编造进度、分数、题号或日期；无法确认就说待确认。"
                  "只输出一个 JSON 对象，字段：answer（回答正文）、knowledge_note（1–3 行可复习要点，没有就空）、"
                  "profile_update（≤3 行本次暴露的薄弱点或教学调整，没有就空）、style_update（仅当学生明确表达讲法偏好时写 1 行，否则空）、"
                  "tags（2–5 个关键词数组）、summary（≤30 字）。不要 Markdown 代码块。")
        user = f"""【本次日期锚点】{self.date_str}（内容单元 {getattr(self,'unit_date',self.date_str)}）
【学情快照】
{self._study_snapshot()}
【相关长期记忆】
{recall_txt}
【问答记忆·learning_profile.md】
{prof_t or '（暂无）'}
【学习画像·profile/learning_profile.md】
{prof_m or '（暂无）'}
【讲法规则 style_guide.md】
{style or '（暂无）'}
【知识点笔记（末尾摘录）】
{notes or '（暂无）'}
【学生本次提问】
{question}
{chr(10).join(ANTI_HALLUCINATION_RULES)}
""" + (f"\n【学生附图】共 {len(images)} 张，已随本条消息附上；请先读清图片里的题干/选项/图表，再回答。\n" if images else "")
        msgs = [{"role": "system", "content": system}]
        for role, content, ts in mem.recent_messages(self.session, 6):
            if role in ("user", "assistant"):
                msgs.append({"role": role, "content": str(content)[:1200]})
        if images:
            parts = [{"type": "text", "text": user}]
            for ip in images:
                try:
                    b = Path(ip).read_bytes()
                    ext = Path(ip).suffix.lower()
                    mime = {"jpg": "image/jpeg", "jpeg": "image/jpeg", ".jpg": "image/jpeg"}.get(ext, "image/png")
                    if ext in (".jpg", ".jpeg"): mime = "image/jpeg"
                    elif ext == ".webp": mime = "image/webp"
                    else: mime = "image/png"
                    parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(b).decode()}"}})
                except Exception:
                    pass
            msgs.append({"role": "user", "content": parts})
        else:
            msgs.append({"role": "user", "content": user})
        return msgs

    def _ask_worker(self, question, turn_id, images=None):
        ok, ans = False, ""
        changed = {}
        mem_files = ["knowledge_notes.md", "learning_profile.md", "style_guide.md"]
        before = {}
        for fn in mem_files:
            try:
                before[fn] = hashlib.sha256((TUTOR_DIR / fn).read_bytes()).hexdigest()
            except Exception:
                before[fn] = ""
        try:
            if not LC.is_configured(data_dir=DATA_DIR):
                raise LC.LLMError("尚未配置 API Key，请先点右上角“API 设置”填写。")
            mem = MemoryStore(DATA_DIR)
            msgs = self._build_messages(question, mem, images)
            j = LC.chat_json(msgs, data_dir=DATA_DIR, max_tokens=7000, temperature=0.35, reasoning="medium")
            ans = str(j.get("answer") or "").strip()
            if not ans:
                raise LC.LLMError("模型没有返回 answer")
            kn = str(j.get("knowledge_note") or "").strip()
            pu = str(j.get("profile_update") or "").strip()
            su = str(j.get("style_update") or "").strip()
            nowd = self.date_str
            if kn:
                with open(TUTOR_DIR / "knowledge_notes.md", "a", encoding="utf-8") as f:
                    f.write(f"\n## {nowd} {str(j.get('summary') or question)[:24]}\n- {kn}\n")
            if pu:
                with open(TUTOR_DIR / "learning_profile.md", "a", encoding="utf-8") as f:
                    f.write(f"\n- {nowd}（问答）：{pu}\n")
                pp = DATA_DIR / "profile" / "learning_profile.md"
                try:
                    pp.parent.mkdir(parents=True, exist_ok=True)
                    with open(pp, "a", encoding="utf-8") as f:
                        f.write(f"\n- {nowd}（问答）：{pu}\n")
                except Exception:
                    pass
            if su:
                with open(TUTOR_DIR / "style_guide.md", "a", encoding="utf-8") as f:
                    f.write(f"\n- {nowd}：{su}\n")
            tags = j.get("tags") or []
            if isinstance(tags, list):
                tags = ",".join(str(x) for x in tags[:6])
            mem.add("qa", f"{nowd} 问：{question[:160]}{' [附图' + str(len(images)) + '张]' if images else ''}\n答：{ans[:360]}", str(tags), "qa", date_key=nowd)
            mem.add_message(self.session, "user", question + (f" [附图{len(images)}张]" if images else ""))
            mem.add_message(self.session, "assistant", ans)
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            (LOG_DIR / f"{turn_id}.json").write_text(json.dumps(j, ensure_ascii=False, indent=1), encoding="utf-8")
            for fn in mem_files:
                try:
                    after = hashlib.sha256((TUTOR_DIR / fn).read_bytes()).hexdigest()
                except Exception:
                    after = ""
                changed[fn] = bool(after and after != before.get(fn, ""))
            ok = True
        except Exception as e:
            ans = f"（调用失败：{e}）"
            try:
                (LOG_DIR / f"{turn_id}.err.log").write_text(traceback.format_exc(), encoding="utf-8")
            except Exception:
                pass
        self.q.put((ok, ans, turn_id, question, changed))

    def _poll(self):
        try:
            ok, ans, turn_id, question, changed = self.q.get_nowait()
        except queue.Empty:
            try:
                if self.win.winfo_exists():
                    self.win.after(500, self._poll)
            except Exception:
                pass
            return
        self.busy = False
        try:
            self.btn_send.configure(state="normal", text="发送\n(Ctrl+Enter)")
            self.lbl_status.configure(text="完成" if ok else "失败")
            self._append("tutor", ans if ans else "（没有拿到回答，请重试）")
            if ok:
                upd = [k for k, v in (changed or {}).items() if v]
                if upd:
                    self._append("sys", "学情记忆已自动更新：" + "、".join(upd))
                else:
                    self._append("sys", "提示：本次未检测到学情记忆文件更新（老师可能漏写）。")
            # log
            try:
                with open(QA_LOG, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"ts": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                                        "session": self.session, "turn": turn_id, "question": question, "images": images or [],
                                        "answer": ans}, ensure_ascii=False) + "\n")
            except Exception:
                pass
        except Exception:
            pass
