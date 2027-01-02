# -*- coding: utf-8 -*-
"""进阶刷题模块：分板块刷题入口 + 用户画像 + 错题图谱（内嵌 AI 分析，不依赖 Hermes）。"""
import os, json, datetime, threading, queue, traceback
from pathlib import Path
from collections import defaultdict
import tkinter as tk
from tkinter import ttk, messagebox
from ui_kit import RoundButton
import practice_store as PS
import llm_client as LC
from memory_store import MemoryStore, build_learning_context, profile_recent, ANTI_HALLUCINATION_RULES
from settings_gui import open_settings
from PIL import Image, ImageTk

APP_DIR = Path(__file__).resolve().parent
FONT = "Noto Sans CJK SC"
MODE_CN = {"daily": "每日任务", "random": "随机题库", "chapter": "按章练习", "recent": "近三年真题", "custom": "综合出题"}


class AdvancedModule:
    def __init__(self, parent, data_dir, app=None):
        self.parent = parent
        self.data_dir = Path(data_dir)
        self.app = app
        self.qb = json.load(open(self.data_dir / "question_bank.json", encoding="utf-8"))["records"]
        self.qmap = {q["id"]: q for q in self.qb}
        self.q = queue.Queue()
        self.busy = False
        self._build()
        self.refresh()

    def _f(self, size=10, bold=False):
        return (FONT, int(round(size)), "bold" if bold else "normal")

    def _build(self):
        # header
        hdr = tk.Frame(self.parent, bg="#ECF3FC"); hdr.pack(fill="x", padx=18, pady=(10, 2))
        try:
            self._bn = ImageTk.PhotoImage(Image.open(APP_DIR / "assets" / "glass_banner_advanced.png").resize((760, 52)))
            tk.Label(hdr, image=self._bn, bg="#ECF3FC", bd=0).pack(side="left")
        except Exception:
            tk.Label(hdr, text="进阶刷题", font=self._f(16, True), bg="#ECF3FC", fg="#1E293B").pack(side="left")
        RoundButton(hdr, text="AI 问答", command=self.open_qa, font=self._f(10, True), bg="#7C3AED", fg="#FFFFFF", padx=12, pady=5).pack(side="right", padx=4)
        RoundButton(hdr, text="AI 复盘今日", command=self.open_review, font=self._f(10, True), bg="#4F46E5", fg="#FFFFFF", padx=12, pady=5).pack(side="right", padx=4)
        RoundButton(hdr, text="打开答题窗", command=lambda: self.quick_practice("daily"), font=self._f(10, True), bg="#2563EB", fg="#FFFFFF", padx=12, pady=5).pack(side="right", padx=4)

        # stat cards
        cards = tk.Frame(self.parent, bg="#ECF3FC"); cards.pack(fill="x", padx=18, pady=(4, 2))
        self.vals = {}
        for i, (k, c) in enumerate([("已练", "#2563EB"), ("错题章节", "#D97706"), ("累计错题", "#DC2626"), ("活跃板块", "#0D9488")]):
            cards.grid_columnconfigure(i, weight=1)
            f = tk.Frame(cards, bg="#FFFFFF", highlightthickness=1, highlightbackground="#D3E2F5")
            f.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 6, 0))
            tk.Frame(f, bg=c, width=4).pack(side="left", fill="y")
            inn = tk.Frame(f, bg="#FFFFFF"); inn.pack(side="left", fill="both", expand=True, padx=10, pady=4)
            tk.Label(inn, text=k, font=self._f(8.5), bg="#FFFFFF", fg="#64748B").pack(anchor="w")
            v = tk.Label(inn, text="—", font=self._f(14, True), bg="#FFFFFF", fg="#0F172A"); v.pack(anchor="w")
            self.vals[k] = v

        # quick actions
        qa = tk.Frame(self.parent, bg="#ECF3FC"); qa.pack(fill="x", padx=18, pady=(4, 2))
        tk.Label(qa, text="刷题入口：", font=self._f(9.5, True), bg="#ECF3FC", fg="#334155").pack(side="left")
        for m, t in [("daily", "每日任务题库"), ("random", "随机题库"), ("chapter", "按章练习"), ("recent", "近三年真题"), ("custom", "综合出题")]:
            RoundButton(qa, text=t, command=lambda mm=m: self.quick_practice(mm), font=self._f(9.5), bg="#FFFFFF", padx=10, pady=4).pack(side="left", padx=3)
        RoundButton(qa, text="累计错题本", command=self.open_daily_wrongs, font=self._f(9.5), bg="#DC2626", fg="#FFFFFF", padx=10, pady=4).pack(side="left", padx=3)
        RoundButton(qa, text="刷新", command=self.refresh, font=self._f(9.5), padx=10, pady=4).pack(side="right")

        # body: left graph, right profile
        body = tk.Frame(self.parent, bg="#ECF3FC"); body.pack(fill="both", expand=True, padx=18, pady=(4, 10))
        body.grid_columnconfigure(0, weight=1); body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)
        # graph
        lf = tk.Frame(body, bg="#FFFFFF", highlightthickness=1, highlightbackground="#D3E2F5")
        lf.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        top_l = tk.Frame(lf, bg="#FFFFFF"); top_l.pack(fill="x", padx=10, pady=(8, 2))
        tk.Label(top_l, text="错题图谱（按章节薄弱度）", font=self._f(11, True), bg="#FFFFFF", fg="#1E3A8A").pack(side="left")
        RoundButton(top_l, text="AI 深度分析错题图谱", command=self.ai_graph, font=self._f(9), bg="#0D9488", fg="#FFFFFF", padx=10, pady=4).pack(side="right")
        self.cv_graph = tk.Canvas(lf, bg="#FFFFFF", highlightthickness=0, height=300)
        self.cv_graph.pack(fill="both", expand=True, padx=8, pady=2)
        self.txt_graph = tk.Text(lf, height=7, font=self._f(9), bg="#F8FBFF", fg="#334155", wrap="word", relief="flat")
        self.txt_graph.pack(fill="x", padx=8, pady=(2, 6))
        self.txt_graph.configure(state="disabled")
        # profile
        rf = tk.Frame(body, bg="#FFFFFF", highlightthickness=1, highlightbackground="#D3E2F5")
        rf.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        top_r = tk.Frame(rf, bg="#FFFFFF"); top_r.pack(fill="x", padx=10, pady=(8, 2))
        tk.Label(top_r, text="用户画像（学习画像）", font=self._f(11, True), bg="#FFFFFF", fg="#1E3A8A").pack(side="left")
        RoundButton(top_r, text="AI 更新画像", command=self.ai_profile, font=self._f(9), bg="#2563EB", fg="#FFFFFF", padx=10, pady=4).pack(side="right")
        self.txt_profile = tk.Text(rf, font=self._f(9.5), bg="#FFFFFF", fg="#222222", wrap="word", relief="flat")
        self.txt_profile.pack(fill="both", expand=True, padx=8, pady=(2, 6))
        self.lbl_st = tk.Label(rf, text="", font=self._f(9), bg="#FFFFFF", fg="#64748B", anchor="w")
        self.lbl_st.pack(fill="x", padx=10, pady=(0, 4))

    # ---------- data ----------
    def _all_stats(self):
        total_seen = total_fc = total_wrong = 0
        active = 0
        for m in PS.MODES:
            st = PS.stats(self.data_dir, m)
            total_seen += st["seen"]; total_fc += st["first_correct"]; total_wrong += st["wrong"]
            if st["seen"]:
                active += 1
        acc = (total_fc / total_seen) if total_seen else None
        return total_seen, total_fc, total_wrong, active, acc

    def _chapter_data(self):
        """返回 {chapter: {'wrong': n, 'seen': n, 'fc': n, 'daily_wrong': n}}，按错题降序。"""
        ch = defaultdict(lambda: {"wrong": 0, "seen": 0, "fc": 0, "daily_wrong": 0})
        for m in PS.MODES:
            con = PS.connect(self.data_dir, m)
            rows = con.execute("select qid, first_correct, ever_wrong from seen").fetchall()
            con.close()
            for qid, fc, ew in rows:
                c = int(self.qmap.get(qid, {}).get("chapter", 0) or 0)
                if not c:
                    continue
                ch[c]["seen"] += 1; ch[c]["fc"] += 1 if fc else 0; ch[c]["wrong"] += 1 if ew else 0
                if m == "daily" and ew:
                    ch[c]["daily_wrong"] += 1
        return dict(sorted(ch.items(), key=lambda kv: (-kv[1]["wrong"], -kv[1]["seen"])))

    def _wrong_details_all(self, limit=40):
        rows = []
        for m in PS.MODES:
            for x in PS.wrong_details(self.data_dir, m):
                q = self.qmap.get(x["qid"], {})
                rows.append((m, x, q))
        return rows[:limit]

    # ---------- refresh ----------
    def refresh(self):
        try:
            seen, fc, wrong, active, acc = self._all_stats()
            ch = self._chapter_data()
            wch = sum(1 for c, d in ch.items() if d.get("wrong", 0) > 0)
            self.vals["已练"].configure(text=str(seen))
            self.vals["累计错题"].configure(text=str(wrong))
            self.vals["活跃板块"].configure(text=str(active))
            self.vals["错题章节"].configure(text=str(wch))
            self._draw_graph(ch)
            lines = []
            for c, d in list(ch.items())[:10]:
                if d["wrong"] == 0 and d["seen"] == 0:
                    continue
                lines.append(f"第{c}章 {self._chapter_name(c)}：错 {d['wrong']} / 已练 {d['seen']}（每日任务错 {d['daily_wrong']}）")
            for m in PS.MODES:
                st = PS.stats(self.data_dir, m)
                lines.append(f"{MODE_CN[m]}：已练 {st['seen']}，错题本 {st['wrong']}")
            self._set_text(self.txt_graph, "\n".join(lines) or "暂无做题数据")
            prof = ""
            try:
                prof = (self.data_dir / "profile" / "learning_profile.md").read_text(encoding="utf-8")
            except Exception:
                prof = "（暂无学习画像，点右上角“AI 更新画像”生成）"
            self._set_text(self.txt_profile, prof)
        except Exception:
            pass

    def _chapter_name(self, c):
        for q in self.qb:
            if q.get("chapter") == c:
                # 章名从章节标题取：用第6章等；教材章名在 chapter_meta.json
                break
        try:
            meta = json.load(open(self.data_dir / "chapter_meta.json", encoding="utf-8"))
            return meta.get(str(c), {}).get("title", "")
        except Exception:
            return ""

    def _set_text(self, w, text):
        w.configure(state="normal"); w.delete("1.0", "end"); w.insert("1.0", text); w.configure(state="disabled" if w is not self.txt_profile else "normal")

    def _draw_graph(self, ch):
        cv = self.cv_graph
        cv.delete("all")
        cv.update_idletasks()
        W = max(480, cv.winfo_width() or 560); H = 300
        items = [(c, d) for c, d in ch.items() if d["wrong"] > 0][:8]
        if not items:
            cv.create_text(W/2, H/2, text="暂无错题数据，先做几题再来", fill="#94A3B8", font=self._f(10))
            return
        maxv = max(d["wrong"] for c, d in items)
        top = 26; rowh = max(26, (H - top - 10) / len(items))
        for i, (c, d) in enumerate(items):
            y = top + i * rowh
            cv.create_text(8, y + 8, anchor="w", text=f"第{c}章", font=self._f(9, True), fill="#334155")
            bx0 = 68; bx1 = W - 46
            cv.create_rectangle(bx0, y, bx1, y + 16, outline="", fill="#EDF2FA")
            bw = (bx1 - bx0) * d["wrong"] / maxv
            color = "#DC2626" if i == 0 else ("#F59E0B" if i < 3 else "#60A5FA")
            cv.create_rectangle(bx0, y, bx0 + max(6, bw), y + 16, outline="", fill=color)
            cv.create_text(bx1 + 6, y + 8, anchor="w", text=str(d["wrong"]), font=self._f(9), fill="#334155")

    # ---------- actions ----------
    def quick_practice(self, mode):
        if not self.app:
            return
        self.app.open_practice()
        pw = getattr(self.app, "practice_win", None)
        if pw is not None:
            try:
                pw.switch_mode(mode)
            except Exception:
                pass

    def open_daily_wrongs(self):
        if not self.app:
            return
        self.app.open_practice()
        pw = getattr(self.app, "practice_win", None)
        if pw is not None:
            try:
                pw.switch_mode("daily"); pw.start_daily_cum_wrongs()
            except Exception:
                pass

    def open_qa(self):
        if self.app:
            self.app.switch_module("plan") if False else None
            self.app.open_qa()

    def open_review(self):
        try:
            import review_gui
            review_gui.ReviewWindow(self.parent.winfo_toplevel(), self.data_dir, datetime.date.today().isoformat(), None, on_done=self.refresh)
        except Exception as e:
            messagebox.showerror("复盘", str(e))

    def _ensure_llm(self):
        if LC.is_configured(data_dir=self.data_dir):
            return True
        if messagebox.askyesno("API 未配置", "尚未配置内嵌大模型 API Key。现在打开 API 设置？", parent=self.parent):
            open_settings(self.parent, self.data_dir)
        return False

    def ai_profile(self):
        if self.busy or not self._ensure_llm():
            return
        self.busy = True; self.lbl_st.configure(text="AI 正在生成用户画像（约 10–30 秒）…")
        threading.Thread(target=self._profile_worker, daemon=True).start()
        self.parent.after(400, self._poll)

    def ai_graph(self):
        if self.busy or not self._ensure_llm():
            return
        self.busy = True; self.lbl_st.configure(text="AI 正在分析错题图谱（约 10–30 秒）…")
        threading.Thread(target=self._graph_worker, daemon=True).start()
        self.parent.after(400, self._poll)

    def _stats_text(self):
        seen, fc, wrong, active, acc = self._all_stats()
        ch = self._chapter_data()
        lines = [f"总已练 {seen}（每日任务不统计正确率）", f"累计错题 {wrong}，活跃板块 {active}"]
        for c, d in list(ch.items())[:10]:
            lines.append(f"第{c}章 {self._chapter_name(c)}：错题 {d['wrong']}，已练 {d['seen']}")
        lines.append("错题明细：")
        for m, x, q in self._wrong_details_all(35):
            lines.append(f"- [{MODE_CN[m]}] {x['qid']}｜第{q.get('chapter','?')}章｜{q.get('source','')}｜p{q.get('page','?')}｜首答错｜重做 {x.get('times',1)} 次")
        return "\n".join(lines)

    def _profile_worker(self):
        try:
            pp = self.data_dir / "profile" / "learning_profile.md"
            ds = datetime.date.today().isoformat()
            mem = MemoryStore(self.data_dir)
            ctx = build_learning_context(mem, pp, ds, since_days=14, limit=8)
            old_full = ""
            try:
                old_full = pp.read_text(encoding="utf-8")[:4000]
            except Exception:
                pass
            prompt = f"""请根据下面的实时做题统计与错题明细，生成/更新一份详细的软考高项学生“学习画像”。
【实时统计与错题（事实源）】
{self._stats_text()}
{ctx}
【旧画像长期内容（完整保留其中仍有效的长期结论、薄弱知识点与教学约定；若与实时统计/近期状态冲突，按实时事实纠正，不要整份丢弃长期有效信息）】
{old_full or '（无）'}
{chr(10).join(ANTI_HALLUCINATION_RULES)}
【输出 JSON】{{"profile_md":"完整 Markdown 学习画像：总体水平 / 各板块已练与错题 / 薄弱章节与知识点（带 qid/章节）/ 错因倾向 / 教学与复习建议；≤1600字；必须保留旧画像长期有效记录并纳入近期状态，仅纠正过时冲突","summary":"≤40字摘要"}}"""
            j = LC.chat_json([{"role": "system", "content": "你是一位严谨的软考高项学习分析老师，只输出合法 JSON。"},
                              {"role": "user", "content": prompt}], data_dir=self.data_dir, max_tokens=7000, temperature=0.3)
            md = str(j.get("profile_md") or "").strip()
            if not md:
                raise LC.LLMError("模型没有返回 profile_md")
            pp.parent.mkdir(parents=True, exist_ok=True)
            try:
                if pp.exists():
                    oldb = pp.read_text(encoding="utf-8")
                    (pp.parent / "learning_profile.last.md").write_text(oldb, encoding="utf-8")
                    bdir = pp.parent / "backups"; bdir.mkdir(parents=True, exist_ok=True)
                    (bdir / f"learning_profile_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.md").write_text(oldb, encoding="utf-8")
                    bs = sorted(bdir.glob("learning_profile_*.md"))
                    for oldf in bs[:-10]:
                        oldf.unlink(missing_ok=True)
            except Exception:
                pass
            pp.write_text(md, encoding="utf-8")
            mem.add("profile", str(j.get("summary") or md)[:400], "学习画像", "embedded-ai", date_key=datetime.date.today().isoformat())
            self.q.put(("profile", True, "学习画像已更新"))
        except Exception as e:
            self.q.put(("profile", False, str(e)))

    def _graph_worker(self):
        try:
            _m = MemoryStore(self.data_dir)
            _pp = self.data_dir / "profile" / "learning_profile.md"
            _ds = datetime.date.today().isoformat()
            _ctx = build_learning_context(_m, _pp, _ds, since_days=14, limit=8)
            prompt = f"""请分析下面的错题图谱数据，找出最值得优先补的薄弱章节/知识点簇与复习路径。
【错题图谱数据（实时事实源）】
{self._stats_text()}
{_ctx}
{chr(10).join(ANTI_HALLUCINATION_RULES)}
【输出 JSON】{{"graph_md":"错题图谱分析（≤600字）：薄弱章节/知识点簇 / 错因链 / 复习优先级与可执行路径","focus_topics":["3–5 个知识点"],"profile_update":"追加到学习画像的≤4行要点"}}"""
            j = LC.chat_json([{"role": "system", "content": "你是一位严谨的软考高项学习分析老师，只输出合法 JSON。"},
                              {"role": "user", "content": prompt}], data_dir=self.data_dir, max_tokens=7000, temperature=0.3)
            md = str(j.get("graph_md") or "").strip()
            if not md:
                raise LC.LLMError("模型没有返回 graph_md")
            ds = datetime.date.today().isoformat()
            ap = self.data_dir / "analysis"; ap.mkdir(parents=True, exist_ok=True)
            (ap / f"wrong_graph_{ds}.md").write_text(md, encoding="utf-8")
            (ap / f"wrong_graph_{ds}.json").write_text(json.dumps({"date": ds, "focus_topics": j.get("focus_topics", []), "md": md}, ensure_ascii=False, indent=1), encoding="utf-8")
            if j.get("profile_update"):
                pp = self.data_dir / "profile" / "learning_profile.md"; pp.parent.mkdir(parents=True, exist_ok=True)
                old = pp.read_text(encoding="utf-8") if pp.exists() else "# 学习画像\n"
                pp.write_text(old.rstrip() + f"\n\n- {ds}（错题图谱）：{j.get('profile_update')}\n", encoding="utf-8")
            MemoryStore(self.data_dir).add("analysis", f"{ds} 错题图谱：{md[:300]}", "错题图谱", "embedded-ai", date_key=ds)
            self.q.put(("graph", True, md))
        except Exception as e:
            self.q.put(("graph", False, str(e)))

    def _poll(self):
        try:
            kind, ok, msg = self.q.get_nowait()
        except queue.Empty:
            if self.busy:
                self.parent.after(400, self._poll)
            return
        self.busy = False
        if ok:
            self.lbl_st.configure(text=("画像已更新" if kind == "profile" else "错题图谱已更新"))
            if kind == "graph":
                self._set_text(self.txt_graph, msg + "\n\n" + self._graph_brief())
            self.refresh()
        else:
            self.lbl_st.configure(text="失败：" + msg[:80])
            messagebox.showerror("AI 分析", msg, parent=self.parent)

    def _graph_brief(self):
        ch = self._chapter_data()
        return "\n".join(f"第{c}章 {self._chapter_name(c)}：错题 {d['wrong']}" for c, d in list(ch.items())[:8] if d["wrong"])
