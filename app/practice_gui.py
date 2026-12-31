# -*- coding: utf-8 -*-
"""写题板块（v2 分板块独立数据库）
- 四个板块各自独立 SQLite 数据库：每日任务 / 随机题库 / 按章练习 / 近三年真题
- 每日任务只统计错题本；随机题库/近三年真题按轮显示正确率（每轮刷新）
- 每日任务板块另有「今日错题本」「累计错题本」；AI 加题并入每日任务板块共享错题本
"""
import os, json, re, datetime, random, threading, queue, subprocess, traceback
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox
from PIL import Image, ImageTk
from ui_kit import RoundButton
import practice_store as PS
import practice_logic as PL
import llm_client as LC
from memory_store import MemoryStore

FONT = "Noto Sans CJK SC"
APP_DIR = Path(__file__).resolve().parent
MODE_NAMES = {"daily": "每日任务题库", "random": "随机题库", "chapter": "按章练习", "recent": "近三年真题", "custom": "综合出题"}
MODE_COLORS = {"daily": "#2563EB", "random": "#0D9488", "chapter": "#D97706", "recent": "#7C3AED", "custom": "#BE185D"}



def extra_scope(day):
    return PL.plan_scope(day)

class PracticeWindow:
    def __init__(self, master, data_dir: Path, date_str: str, unit_date: str = None, on_close=None):
        self.master = master
        self.data_dir = Path(data_dir)
        self.date_str = date_str
        self.unit_date = unit_date or date_str
        self.on_close = on_close
        self.qb = json.load(open(self.data_dir / "question_bank.json", encoding="utf-8"))["records"]
        self.qmap = {q["id"]: q for q in self.qb}
        self.plan = json.load(open(self.data_dir / "plan.json", encoding="utf-8"))
        self.mode = "daily"
        self.session = []
        self.idx = 0
        self.session_ans = {}
        self.review_mode = False
        self.session_tag = ""
        self.cur_q = None
        self._imgs = []
        self.busy_extra = False
        self.round_stats = {"random": {"total": 0, "correct": 0}, "recent": {"total": 0, "correct": 0}}
        self.extra_q = queue.Queue()
        self.win = tk.Toplevel(master)
        self.win.title(f"写题板块 · 分板块题库 · {date_str}")
        self.win.geometry("1200x920")
        self.win.minsize(980, 720)
        self.win.configure(bg="#ECF3FC")
        self.win.protocol("WM_DELETE_WINDOW", self._close_window)
        self._build_top()
        self._build_canvas()
        self.show_home()

    # ---------- helpers ----------
    def _f(self, size=10, bold=False):
        return (FONT, int(round(size)), "bold" if bold else "normal")

    def _close_window(self):
        try:
            if callable(self.on_close):
                self.on_close()
        except Exception:
            pass
        self.win.destroy()

    def update_date(self, date_str, unit_date=None):
        self.date_str = date_str
        self.unit_date = unit_date or date_str
        try:
            self.plan = json.load(open(self.data_dir / "plan.json", encoding="utf-8"))
        except Exception:
            pass
        self.win.title(f"写题板块 · 分板块题库 · {date_str}")
        self.show_home()

    def _load_plan(self):
        try:
            self.plan = json.load(open(self.data_dir / "plan.json", encoding="utf-8"))
        except Exception:
            pass

    # ---------- UI ----------
    def _build_top(self):
        top = tk.Frame(self.win, bg="#ECF3FC")
        top.pack(fill="x", padx=16, pady=(8, 2))
        try:
            self._banner_pr = ImageTk.PhotoImage(Image.open(APP_DIR / "assets" / "glass_banner_practice.png"))
            tk.Label(top, image=self._banner_pr, bg="#ECF3FC", bd=0).pack(side="left")
        except Exception:
            self._banner_pr = None
        RoundButton(top, text="返回任务", command=self._close_window, font=self._f(9), padx=10, pady=4).pack(side="right")
        self.lbl_mode_stat = tk.Label(self.win, text="", font=self._f(9.5), bg="#ECF3FC", fg="#334155", anchor="w", justify="left", wraplength=1120)
        self.lbl_mode_stat.pack(fill="x", padx=18, pady=(2, 4))
        tabs = tk.Frame(self.win, bg="#ECF3FC")
        tabs.pack(fill="x", padx=16, pady=(2, 6))
        self.tab_btns = {}
        for m in PS.MODES:
            b = RoundButton(tabs, text=MODE_NAMES[m], command=lambda mm=m: self.switch_mode(mm),
                            font=self._f(10, True), bg=MODE_COLORS[m] if m == self.mode else "#FFFFFF",
                            padx=14, pady=6)
            b.pack(side="left", padx=(0, 8))
            self.tab_btns[m] = b

    def _build_canvas(self):
        wrap = tk.Frame(self.win, bg="#FFFFFF", highlightthickness=1, highlightbackground="#CBD5E1")
        wrap.pack(fill="both", expand=True, padx=16, pady=(2, 12))
        self.canvas = tk.Canvas(wrap, bg="#FFFFFF", highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg="#FFFFFF")
        self.win_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfig(self.win_id, width=e.width))
        self.canvas.bind_all("<MouseWheel>", self._on_wheel)

    def _on_wheel(self, e):
        try:
            if self.win.winfo_exists() and str(self.win.focus_get()).startswith(str(self.win)):
                self.canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")
        except Exception:
            pass

    def _clear(self):
        for w in self.inner.winfo_children():
            w.destroy()
        self._imgs = []
        self.canvas.yview_moveto(0)

    def _img_label(self, rel_path, max_w=940):
        if not rel_path:
            return None
        p = self.data_dir / rel_path
        if not p.exists():
            return tk.Label(self.inner, text=f"（缺图 {rel_path}）", font=self._f(9), fg="#999999", bg="#FFFFFF")
        im = Image.open(p).convert("RGB")
        if im.width > max_w:
            h = int(im.height * max_w / im.width)
            im = im.resize((max_w, h), Image.LANCZOS)
        ph = ImageTk.PhotoImage(im)
        self._imgs.append(ph)
        return tk.Label(self.inner, image=ph, bg="#FFFFFF")

    # ---------- stats ----------
    def _mode_stats_text(self, mode):
        st = PS.stats(self.data_dir, mode)
        if mode == "daily":
            n, c = PS.attempts_on(self.data_dir, "daily", self.date_str)
            tw = PS.today_wrong_ids(self.data_dir, self.date_str)
            return f"每日任务题库｜已练 {st['seen']}｜错题本 {st['wrong']}｜今日答题 {n}｜今日错题 {len(tw)}"
        if mode in ("random", "recent"):
            rs = self.round_stats.get(mode, {})
            a = rs.get("total", 0)
            c = rs.get("correct", 0)
            acc = f"{c / a * 100:.0f}%" if a else "—"
            return f"{MODE_NAMES[mode]}｜本轮答题 {a}｜本轮对 {c}｜本轮正确率 {acc}｜错题本 {st['wrong']}｜累计已练 {st['seen']}"
        return f"{MODE_NAMES[mode]}｜已练 {st['seen']}｜错题本 {st['wrong']}"

    def _refresh_stat(self):
        self.lbl_mode_stat.configure(text=self._mode_stats_text(self.mode))
        for m, b in self.tab_btns.items():
            if m == self.mode:
                b.configure(bg=MODE_COLORS[m], fg="#FFFFFF")
            else:
                b.configure(bg="#FFFFFF", fg="#1E293B")

    def switch_mode(self, mode):
        if self.busy_extra:
            messagebox.showinfo("加题中", "AI 正在挑题，请稍候。")
            return
        self.mode = mode
        self._refresh_stat()
        self.show_home()

    # ---------- sets ----------
    def _daily_qids(self):
        self._load_plan()
        base_default = PL.today_qids(self.data_dir, self.unit_date)
        base, extra = PS.get_daily_set(self.data_dir, self.date_str, self.unit_date, base_default)
        ok = lambda x: bool(self.qmap.get(x)) and (not self.qmap[x].get("multi")) and bool(self.qmap[x].get("answer"))
        return [x for x in base if ok(x)], [x for x in extra if ok(x)]

    def _daily_questions(self):
        base, extra = self._daily_qids()
        return [self.qmap[x] for x in base + extra]

    def _chapter_list(self):
        cs = {}
        for q in self.qb:
            cs[q["chapter"]] = cs.get(q["chapter"], 0) + 1
        return cs

    def _recent_list(self):
        return [q for q in self.qb if any(y in q.get("source", "") for y in ("2024年", "2025年", "2026年"))]

    def _seen_row(self, qid):
        try:
            con = PS.connect(self.data_dir, self.mode)
            r = con.execute("SELECT first_chosen, first_correct, ever_wrong, times, last_chosen, last_correct FROM seen WHERE qid=?", (qid,)).fetchone()
            con.close()
            if r:
                return {"first_chosen": r[0] or "", "first_correct": bool(r[1]), "ever_wrong": r[2], "times": r[3],
                        "last_chosen": r[4] or "", "last_correct": bool(r[5]),
                        "chosen": (r[0] or ""), "correct": bool(r[1])}
        except Exception:
            pass
        return None

    def _unanswered_daily(self, qs):
        return [q for q in qs if self._seen_row(q["id"]) is None]

    def start_review_session(self, qs, title=None):
        self._refresh_stat()
        if not qs:
            messagebox.showinfo("今日题目", "还没有可回看的题目。")
            return
        self.session = list(qs)
        self.session_title = title or f"今日题目回看（{self.date_str}）"
        self.idx = 0
        self.session_ans = {}
        self.review_mode = True
        self.session_tag = "review"
        self.show_question()

    def start_today(self):
        self.mode = "daily"; self._refresh_stat()
        qs = self._daily_questions()
        if not qs:
            messagebox.showinfo("每日任务题库", "今天没有每日题目。")
            return
        unseen = self._unanswered_daily(qs)
        if unseen:
            self.start_session(unseen, f"今日题目（未完成 {len(unseen)} 题）", tag="today")
        else:
            self.start_review_session(qs, f"今日题目回看（{self.date_str}）")

    def start_today_wrongs(self):
        self.mode = "daily"; self._refresh_stat()
        ids = PS.today_wrong_ids(self.data_dir, self.date_str)
        qs = [self.qmap[i] for i in ids if i in self.qmap]
        if not qs:
            messagebox.showinfo("今日错题本", "今天还没有错题。")
            return
        self.start_review_session(qs, "今日错题本（每日任务）· 回顾")

    def start_daily_cum_wrongs(self):
        self.mode = "daily"; self._refresh_stat()
        ids = PS.wrong_ids(self.data_dir, "daily")
        qs = [self.qmap[i] for i in ids if i in self.qmap]
        if not qs:
            messagebox.showinfo("累计错题本", "每日任务还没有错题。")
            return
        self.start_review_session(qs, "累计错题本（每日任务）· 回顾")

    def start_random(self):
        self.mode = "random"; self._refresh_stat()
        qs = random.sample(self.qb, min(20, len(self.qb)))
        self.start_session(qs, "随机 20 题")

    def start_mode_wrongs(self, mode):
        self.mode = mode; self._refresh_stat()
        ids = PS.wrong_ids(self.data_dir, mode)
        qs = [self.qmap[i] for i in ids if i in self.qmap]
        if not qs:
            messagebox.showinfo("错题本", "这个板块还没有错题。")
            return
        self.start_review_session(qs, f"{MODE_NAMES[mode]}错题本 · 回顾")

    def start_recent(self):
        self.mode = "recent"; self._refresh_stat()
        self.start_session(self._recent_list(), "近三年真题")

    def start_by_chapter(self):
        val = self.var_ch.get()
        m = re.match(r"第(\d+)章", val)
        if not m:
            messagebox.showinfo("按章练习", "请先选择章节。")
            return
        ch = int(m.group(1))
        self.mode = "chapter"; self._refresh_stat()
        qs = [q for q in self.qb if q["chapter"] == ch]
        self.start_session(qs, f"第 {ch} 章")

    # ---------- home views ----------
    def show_home(self):
        self._clear()
        self._refresh_stat()
        m = self.mode
        if m == "daily":
            base, extra = self._daily_qids()
            qs = self._daily_questions()
            unseen = self._unanswered_daily(qs)
            tk.Label(self.inner, text="每日任务题库", font=self._f(15, True), bg="#FFFFFF", fg="#1E3A8A").pack(anchor="w", padx=18, pady=(14, 2))
            tk.Label(self.inner, text=f"今日日期 {self.date_str} ｜ 计划内容单元 {self.unit_date} ｜ 题目 {len(qs)} 题（基础 {len(base)} ＋ AI 加题 {len(extra)}）",
                     font=self._f(10), bg="#FFFFFF", fg="#475569").pack(anchor="w", padx=18)
            tk.Label(self.inner, text="本板块统计错题本与累计错题本（不统计正确率）；正确率只在随机题库与近三年真题按轮显示。加题也计入本板块并共享错题本。",
                     font=self._f(9.5), bg="#FFFFFF", fg="#64748B").pack(anchor="w", padx=18, pady=(4, 8))
            row = tk.Frame(self.inner, bg="#FFFFFF"); row.pack(anchor="w", padx=18, pady=4)
            _lab = (f"继续今日题目（未完成 {len(unseen)} 题）" if unseen else f"回看今日题目（{len(qs)} 题·已完成）")
            RoundButton(row, text=_lab, command=self.start_today, font=self._f(11, True), bg="#2563EB", fg="#FFFFFF", padx=16, pady=7).pack(side="left")
            RoundButton(row, text="AI 加题（今日范围）", command=self.ask_extra, font=self._f(10), bg="#4F46E5", fg="#FFFFFF", padx=12, pady=7).pack(side="left", padx=(8, 0))
            row2 = tk.Frame(self.inner, bg="#FFFFFF"); row2.pack(anchor="w", padx=18, pady=4)
            RoundButton(row2, text=f"今日错题本（{len(PS.today_wrong_ids(self.data_dir, self.date_str))}）", command=self.start_today_wrongs, font=self._f(10), bg="#B91C1C", fg="#FFFFFF", padx=12, pady=6).pack(side="left")
            RoundButton(row2, text=f"累计错题本（{PS.stats(self.data_dir,'daily')['wrong']}）", command=self.start_daily_cum_wrongs, font=self._f(10), bg="#DC2626", fg="#FFFFFF", padx=12, pady=6).pack(side="left", padx=(8, 0))
            self.lbl_status_home = tk.Label(self.inner, text=("AI 加题中…" if self.busy_extra else ""), font=self._f(9.5), bg="#FFFFFF", fg="#4F46E5")
            self.lbl_status_home.pack(anchor="w", padx=18, pady=(6, 0))
        elif m == "random":
            self._simple_home("随机题库", "从全部 2,086 题中随机抽 20 题；本板块数据库与错题本独立，不计入每日任务累计错题本。",
                              lambda r: RoundButton(r, text="开始随机 20 题", command=self.start_random, font=self._f(11, True), bg=MODE_COLORS["random"], fg="#FFFFFF", padx=16, pady=7).pack(side="left"),
                              lambda r: RoundButton(r, text=f"随机错题本（{PS.stats(self.data_dir,'random')['wrong']}）", command=lambda: self.start_mode_wrongs("random"), font=self._f(10), bg="#B91C1C", fg="#FFFFFF", padx=12, pady=7).pack(side="left", padx=(8, 0)))
        elif m == "chapter":
            tk.Label(self.inner, text="按章练习", font=self._f(15, True), bg="#FFFFFF", fg="#92400E").pack(anchor="w", padx=18, pady=(14, 2))
            tk.Label(self.inner, text="按章练习有独立数据库/正确率/错题本；不影响每日任务题库。", font=self._f(10), bg="#FFFFFF", fg="#64748B").pack(anchor="w", padx=18)
            row = tk.Frame(self.inner, bg="#FFFFFF"); row.pack(anchor="w", padx=18, pady=8)
            cs = self._chapter_list()
            vals = ["按章选择…"] + [f"第{c}章（{cs[c]} 题）" for c in sorted(cs)]
            self.var_ch = tk.StringVar(value=vals[0])
            cmb = ttk.Combobox(row, textvariable=self.var_ch, values=vals, width=18, state="readonly", font=self._f(9.5))
            cmb.pack(side="left")
            RoundButton(row, text="开始按章练习", command=self.start_by_chapter, font=self._f(10, True), bg=MODE_COLORS["chapter"], fg="#FFFFFF", padx=14, pady=6).pack(side="left", padx=(8, 0))
            RoundButton(row, text=f"按章错题本（{PS.stats(self.data_dir,'chapter')['wrong']}）", command=lambda: self.start_mode_wrongs("chapter"), font=self._f(10), bg="#B91C1C", fg="#FFFFFF", padx=12, pady=6).pack(side="left", padx=(8, 0))
        elif m == "custom":
            self._simple_home("综合出题（自选章节）", "自由选择章节与题量（20/40 题），从所选章节内随机抽题；独立数据库与错题本，不影响每日任务统计。", 
                              lambda r: RoundButton(r, text="开始综合出题", command=self.open_custom_dialog, font=self._f(11, True), bg=MODE_COLORS["custom"], fg="#FFFFFF", padx=16, pady=7).pack(side="left"),
                              lambda r: RoundButton(r, text=f"综合出题错题本（{PS.stats(self.data_dir,'custom')['wrong']}）", command=lambda: self.start_mode_wrongs("custom"), font=self._f(10), bg="#B91C1C", fg="#FFFFFF", padx=12, pady=7).pack(side="left", padx=(8, 0)))
        elif m == "recent":
            self._simple_home("近三年真题", f"2024–2026 年真题共 {len(self._recent_list())} 题；独立数据库/正确率/错题本，不计入每日任务累计错题本。",
                              lambda r: RoundButton(r, text="开始近三年真题", command=self.start_recent, font=self._f(11, True), bg=MODE_COLORS["recent"], fg="#FFFFFF", padx=16, pady=7).pack(side="left"),
                              lambda r: RoundButton(r, text=f"近三年错题本（{PS.stats(self.data_dir,'recent')['wrong']}）", command=lambda: self.start_mode_wrongs("recent"), font=self._f(10), bg="#B91C1C", fg="#FFFFFF", padx=12, pady=7).pack(side="left", padx=(8, 0)))

    def sample_custom(self, sel_chapters, n):
        sel = set(int(x) for x in sel_chapters)
        pool = [q for q in self.qb if int(q.get("chapter", 0) or 0) in sel and (not q.get("multi")) and q.get("answer")]
        if len(pool) < n:
            return None, len(pool)
        return random.sample(pool, n), len(pool)

    def open_custom_dialog(self):
        top = tk.Toplevel(self.win)
        top.title("综合出题（自选章节）")
        top.geometry("620x640")
        top.configure(bg="#ECF3FC")
        top.transient(self.win)
        tk.Label(top, text="综合出题 · 自选章节", font=self._f(15, True), bg="#ECF3FC", fg="#831843").pack(anchor="w", padx=18, pady=(14, 2))
        tk.Label(top, text="选择出题数量和章节（可多选）；从所选章节的可用题目中随机抽题。", font=self._f(9.5), bg="#ECF3FC", fg="#475569").pack(anchor="w", padx=18)
        row = tk.Frame(top, bg="#ECF3FC"); row.pack(fill="x", padx=18, pady=(10, 2))
        tk.Label(row, text="题量：", font=self._f(10, True), bg="#ECF3FC").pack(side="left")
        cnt_var = tk.IntVar(value=20)
        for n in (20, 40):
            tk.Radiobutton(row, text=f"{n} 题", variable=cnt_var, value=n, bg="#ECF3FC", activebackground="#ECF3FC", font=self._f(10)).pack(side="left", padx=(6, 12))
        counts = {}
        for q in self.qb:
            if q.get("multi") or not q.get("answer"):
                continue
            ch = int(q.get("chapter", 0) or 0)
            if ch:
                counts[ch] = counts.get(ch, 0) + 1
        chapters = sorted(counts)
        vars_ = {c: tk.BooleanVar(value=True) for c in chapters}
        btnrow = tk.Frame(top, bg="#ECF3FC"); btnrow.pack(fill="x", padx=18, pady=(4, 2))
        def set_all(val):
            for v in vars_.values(): v.set(val)
        tk.Button(btnrow, text="全选", command=lambda: set_all(True), font=self._f(9)).pack(side="left")
        tk.Button(btnrow, text="清空", command=lambda: set_all(False), font=self._f(9)).pack(side="left", padx=6)
        tk.Label(btnrow, text=f"共 {len(chapters)} 章，可用题 {sum(counts.values())} 道", font=self._f(9), bg="#ECF3FC", fg="#64748B").pack(side="right")
        wrap = tk.Frame(top, bg="#FFFFFF", highlightthickness=1, highlightbackground="#CBD5E1")
        wrap.pack(fill="both", expand=True, padx=18, pady=(6, 8))
        cv = tk.Canvas(wrap, bg="#FFFFFF", highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y"); cv.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(cv, bg="#FFFFFF")
        cv.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        for i, c in enumerate(chapters):
            tk.Checkbutton(inner, text=f"第 {c} 章（{counts[c]} 题）", variable=vars_[c], bg="#FFFFFF", anchor="w", font=self._f(10)).grid(row=i // 2, column=i % 2, sticky="w", padx=10, pady=2)
        def start():
            sel = [c for c in chapters if vars_[c].get()]
            if not sel:
                messagebox.showwarning("综合出题", "请至少选择一个章节。", parent=top); return
            n = int(cnt_var.get())
            qs, total = self.sample_custom(sel, n)
            if qs is None:
                messagebox.showwarning("综合出题", f"所选章节共有 {total} 道可用题，不足 {n} 道。请增加章节或改选 20 题。", parent=top); return
            top.destroy()
            self.mode = "custom"; self._refresh_stat()
            self.start_session(qs, f"综合出题（{len(sel)} 章 · {n} 题）", tag="custom")
        bar = tk.Frame(top, bg="#ECF3FC"); bar.pack(fill="x", padx=18, pady=(0, 12))
        RoundButton(bar, text="开始出题", command=start, font=self._f(10.5, True), bg="#BE185D", fg="#FFFFFF", padx=16, pady=6).pack(side="right")
        RoundButton(bar, text="取消", command=top.destroy, font=self._f(9.5), padx=12, pady=6).pack(side="right", padx=(0, 8))

    def _simple_home(self, title, desc, mk1, mk2):
        tk.Label(self.inner, text=title, font=self._f(15, True), bg="#FFFFFF", fg="#1E293B").pack(anchor="w", padx=18, pady=(14, 2))
        tk.Label(self.inner, text=desc, font=self._f(10), bg="#FFFFFF", fg="#64748B", wraplength=860, justify="left").pack(anchor="w", padx=18, pady=(0, 8))
        row = tk.Frame(self.inner, bg="#FFFFFF"); row.pack(anchor="w", padx=18, pady=4)
        mk1(row); mk2(row)

    # ---------- AI extra ----------
    def ask_extra(self):
        if self.busy_extra:
            messagebox.showinfo("加题", "AI 正在挑题，请稍候。")
            return
        if not messagebox.askyesno("请 AI 加题", "将调用内嵌大模型从题库数据库中选择今天章节范围的额外题目（约 10 道），并入每日任务题库（共享首答统计与累计错题本）。继续？", parent=self.win):
            return
        self.busy_extra = True
        self._refresh_stat()
        self.lbl_status_home.configure(text="AI 正在题库中挑题（约 10–30 秒）…")
        threading.Thread(target=self._extra_worker, daemon=True).start()
        self.win.after(500, self._poll_extra)

    def _extra_worker(self):
        ok, msg, qids = False, "", []
        try:
            if not LC.is_configured(data_dir=self.data_dir):
                raise LC.LLMError("尚未配置 API Key，请先在主界面右上角“API 设置”填写。")
            day = self.plan.get("days", {}).get(self.unit_date, {})
            chapters, scope_lines, page_ranges = extra_scope(day)
            if not chapters and not page_ranges:
                raise RuntimeError("今日没有可定位的考试范围（既无具体小节也无 04 书页码），无法加题。")
            scope_txt = "\n".join("- " + x for x in scope_lines) or ("（今日无精读小节；按允许的 04 书页码范围）" if page_ranges else "（今日无精读小节；按允许章节范围）")
            page_txt = "、".join((f"p{a}–p{b}" if b != a else f"p{a}") for a, b in page_ranges) or "（无）"
            base, extra = self._daily_qids()
            used = set(base) | set(extra)
            import sqlite3
            con = sqlite3.connect(str(self.data_dir / "question_bank.db"))
            rows = con.execute("select id,source,page,text,chapter from questions where multi=0 and answer is not null and answer != ''").fetchall()
            con.close()
            cand = []
            for qid, src, page, text, ch in rows:
                if qid in used:
                    continue
                pg = int(page or 0)
                in_scope = False
                if chapters:
                    in_scope = (ch in chapters) and ((not page_ranges) or any(a0 <= pg <= b0 for a0, b0 in page_ranges))
                elif page_ranges:
                    in_scope = any(a0 <= pg <= b0 for a0, b0 in page_ranges)
                if not in_scope:
                    continue
                m = re.search(r"(20\d{2})年", src or "")
                yr = int(m.group(1)) if m else 0
                cand.append((yr, qid, src or "", page, str(text or "")))
            # 2024+ 真题优先，再按 id 稳定排序
            cand.sort(key=lambda x: (-(x[0] >= 2024), -x[0], x[1]))
            cand = cand[:80]
            if not cand:
                raise LC.LLMError("今天章节范围内没有更多可加的题。")
            cand_txt = "\n".join(f"{qid}｜{src}｜p{page}｜{text[:52]}" for yr, qid, src, page, text in cand)
            prompt = f"""今日范围：内容单元 {self.unit_date}。
今日精读的具体小节（只有这些算新学内容）：
{scope_txt}
允许章节：{chapters or "（无新章节）"}；允许 04 书页码范围：{page_txt}；已有今日题目（不可再选）：{sorted(used)}
（注意：仅出现“章首/学习建议/考情/内容概要”而没有具体小节的章节不算今日范围，严禁选该章节题目！）
若允许章节与页码同时存在，题目必须同时满足 chapter 在允许章节内且 page 在允许页范围内；若无新章节，则只按允许页范围取题。
候选题（只能从下列 id 中选，其它 id 一律无效）：
{cand_txt}

请选出最多 10 道最适合今日加练的题：候选题已按今日范围过滤（允许章节/页码），只能从候选 id 中选；题目知识点必须明确属于今日已学具体小节；优先 2024–2026 真题，其次自编/教材题；若符合范围的题不足，宁少勿滥，不得超纲凑数；避免同一知识点堆叠。
只输出 JSON：{{"qids": ["Qxxxx", ...], "note": "不超过40字的选题说明"}}"""
            j = LC.chat_json([
                {"role": "system", "content": "你是一位严谨的软考高项辅导老师，只输出合法 JSON。"},
                {"role": "user", "content": prompt}],
                data_dir=self.data_dir, max_tokens=6000, temperature=0.2)
            valid = {x[1] for x in cand}
            qs = [q for q in j.get("qids", []) if isinstance(q, str) and q in valid]
            seen = []
            for q in qs:
                if q not in seen:
                    seen.append(q)
            qs = seen[:12]
            if qs:
                PS.add_daily_extra(self.data_dir, self.date_str, self.unit_date, base, qs)
                try:
                    MemoryStore(self.data_dir).add("extra", f"{self.date_str} AI 加题 {len(qs)} 道：{', '.join(qs)}", "每日题库", "extra")
                except Exception:
                    pass
                ok = True; qids = qs; msg = j.get("note", "")
            else:
                msg = "模型没有返回有效题号，请重试。"
        except Exception as e:
            msg = str(e)
        self.extra_q.put((ok, msg, qids))

    def _poll_extra(self):
        try:
            ok, msg, qids = self.extra_q.get_nowait()
        except queue.Empty:
            try:
                if self.busy_extra:
                    self.win.after(500, self._poll_extra)
            except Exception:
                pass
            return
        self.busy_extra = False
        if ok:
            self.show_home()
            messagebox.showinfo("加题成功", f"已向每日任务题库加入 {len(qids)} 道今日范围题：{', '.join(qids[:12])}\n现在直接从新题开始写；完成后自动并入今日总练习（回看）。")
            qs = [self.qmap[x] for x in qids if x in self.qmap]
            if qs:
                self.start_session(qs, f"今日加题（{len(qs)} 题）", tag="extra")
        else:
            self.show_home()
            messagebox.showerror("加题失败", msg)

    # ---------- quiz ----------
    def start_session(self, qs, title, tag="", review=False):
        if not qs:
            messagebox.showinfo("写题", "这组没有题目。")
            return
        self.session = list(qs); self.session_title = title
        self.idx = 0; self.session_ans = {}
        self.review_mode = bool(review); self.session_tag = tag
        if self.mode in ("random", "recent"):
            self.round_stats[self.mode] = {"total": 0, "correct": 0}
            try: self._refresh_stat()
            except Exception: pass
        self.show_question()

    def _show_review_question(self, q):
        self.cur_q = q
        self._clear()
        top = tk.Frame(self.inner, bg="#FFFFFF"); top.pack(fill="x", padx=18, pady=(12, 2))
        tk.Label(top, text=f"{self.session_title} · 第 {self.idx+1}/{len(self.session)} 题（回看结果）", font=self._f(12, True), bg="#FFFFFF", fg="#0F172A").pack(side="left")
        tk.Label(top, text=f"第 {q['chapter']} 章 ｜ {q['source']} ｜ 04 书 p{q['page']}", font=self._f(9.5), bg="#FFFFFF", fg="#64748B").pack(side="right")
        if q.get("q_img"):
            self._img_label(q["q_img"]).pack(anchor="w", padx=18, pady=6)
        rec = self._seen_row(q["id"]) or {}
        ans = q.get("answer") or ""
        chosen = rec.get("first_chosen") or ""
        opt = tk.Frame(self.inner, bg="#FFFFFF"); opt.pack(anchor="w", padx=18, pady=(4, 6))
        self.opt_btns = {}
        for letter in "ABCD":
            b = RoundButton(opt, text=letter, font=self._f(13, True), bg="#FFFFFF", fg="#1E293B", padx=16, pady=5, state="disabled")
            b.pack(side="left", padx=6)
            self.opt_btns[letter] = b
        self._paint_options(q, chosen)
        if q.get("multi"):
            res = "本题为多空题，不计对错"
        elif not ans:
            res = "答案未识别，见解析图"
        elif rec and rec.get("first_correct"):
            res = "首答正确 ✔"
        elif chosen:
            res = "首答错误 ✘"
        else:
            res = "首答错误（原错选未记录）"
        extra_t = ""
        if rec and rec.get("times", 1) > 1:
            lc = rec.get("last_chosen") or "—"
            extra_t = f"｜最近一次：{lc}（{'对' if rec.get('last_correct') else '错'}，已重做 {rec.get('times',1)-1} 次）"
        my_ans = chosen or ("未记录" if rec else "未作答")
        color = "#1F6B3A" if (rec and rec.get("first_correct")) else "#9B2C2C"
        tk.Label(self.inner, text=f"首答：{my_ans} ｜ 正确答案：{ans or '见解析'} ｜ 结果：{res}{extra_t}",
                 font=self._f(10.5, True), bg="#FFFFFF", fg=color).pack(anchor="w", padx=18)
        bar = tk.Frame(self.inner, bg="#FFFFFF"); bar.pack(anchor="w", padx=18, pady=(8, 4))
        if self.idx > 0:
            RoundButton(bar, text="← 上一题", command=lambda: self._review_goto(self.idx - 1), font=self._f(9.5), padx=10, pady=4).pack(side="left", padx=(0, 6))
        if self.idx < len(self.session) - 1:
            RoundButton(bar, text="下一题 →", command=lambda: self._review_goto(self.idx + 1), font=self._f(9.5), bg="#2563EB", fg="#FFFFFF", padx=10, pady=4).pack(side="left", padx=(0, 6))
        RoundButton(bar, text="重做本题", command=lambda: self.start_session([q], f"重做 {q['id']}", tag="redo"), font=self._f(9.5, True), bg="#D97706", fg="#FFFFFF", padx=10, pady=4).pack(side="left", padx=(0, 6))
        RoundButton(bar, text=f"重做全部（{len(self.session)} 题）", command=self._redo_all_today, font=self._f(9.5, True), bg="#DC2626", fg="#FFFFFF", padx=10, pady=4).pack(side="left", padx=(0, 6))
        RoundButton(bar, text="返回列表", command=self.show_home, font=self._f(9.5), padx=10, pady=4).pack(side="left")
        ai = self._img_label(q.get("a_img"))
        if ai:
            tk.Label(self.inner, text="答案与解析（原书页）：", font=self._f(9.5, True), bg="#FFFFFF").pack(anchor="w", padx=18, pady=(8, 2))
            ai.pack(anchor="w", padx=18, pady=4)
        self.canvas.yview_moveto(0)

    def _redo_all_today(self):
        qs = list(self.session)
        if not qs:
            messagebox.showinfo("重做", "当前没有可重做的题目。")
            return
        self.start_session(qs, f"重做全部（{len(qs)} 题）", tag="redo_all")

    def _review_goto(self, idx):
        self.idx = idx
        self.show_question()

    def show_question(self):
        if self.idx >= len(self.session):
            self.show_done(); return
        q = self.session[self.idx]
        if self.review_mode:
            self._show_review_question(q); return
        self.cur_q = q
        self._clear()
        top = tk.Frame(self.inner, bg="#FFFFFF"); top.pack(fill="x", padx=18, pady=(12, 2))
        tk.Label(top, text=f"{self.session_title} · 第 {self.idx+1}/{len(self.session)} 题", font=self._f(12, True), bg="#FFFFFF", fg="#0F172A").pack(side="left")
        tk.Label(top, text=f"第 {q['chapter']} 章 ｜ {q['source']} ｜ 04 书 p{q['page']}", font=self._f(9.5), bg="#FFFFFF", fg="#64748B").pack(side="right")

        self._img_label(q.get("q_img")).pack(anchor="w", padx=18, pady=6) if q.get("q_img") else None
        ans = q.get("answer") or ""
        chosen = self.session_ans.get(q["id"])
        opt = tk.Frame(self.inner, bg="#FFFFFF"); opt.pack(anchor="w", padx=18, pady=(4, 8))
        self.opt_btns = {}
        for letter in "ABCD":
            b = RoundButton(opt, text=letter, font=self._f(13, True), bg="#FFFFFF", fg="#1E293B", padx=16, pady=5,
                            command=lambda L=letter: self._choose(L))
            b.pack(side="left", padx=6)
            self.opt_btns[letter] = b
            if chosen: b.configure(state="disabled")
        if chosen:
            self._paint_options(q, chosen); self._after_answer(q, chosen)
        else:
            tk.Label(self.inner, text="请选择一个选项（A–D），提交后显示答案与解析图；本板块错题本独立记录（不统计正确率）。",
                     font=self._f(9.5), bg="#FFFFFF", fg="#64748B").pack(anchor="w", padx=18)
        self.canvas.yview_moveto(0)

    def _choose(self, letter):
        q = self.cur_q
        if not q or q["id"] in self.session_ans:
            return
        self.session_ans[q["id"]] = letter
        ans = q.get("answer") or ""
        ungraded = bool(q.get("multi")) or not ans
        if not ungraded:
            correct = (letter == ans)
            PS.record(self.data_dir, self.mode, self.date_str, q["id"], letter, correct, self.session_title,
                      redo=(self.session_tag in ("redo", "redo_all")))
            if self.mode in ("random", "recent"):
                rs = self.round_stats.setdefault(self.mode, {"total": 0, "correct": 0})
                rs["total"] = rs.get("total", 0) + 1
                if correct:
                    rs["correct"] = rs.get("correct", 0) + 1
        self._refresh_stat()
        self.show_question()

    def _paint_options(self, q, chosen):
        ans = q.get("answer") or ""
        for L, b in getattr(self, "opt_btns", {}).items():
            b.configure(state="disabled")
            if L == ans:
                b.configure(bg="#DDF0E3", fg="#1F6B3A")
            elif L == chosen and L != ans:
                b.configure(bg="#F8DCDC", fg="#9B2C2C")
            else:
                b.configure(bg="#ECF3FC", fg="#94A3B8")

    def _after_answer(self, q, chosen):
        ans = q.get("answer") or ""
        already_wrong = False
        try:
            con = PS.connect(self.data_dir, self.mode)
            r = con.execute("SELECT ever_wrong, first_correct FROM seen WHERE qid=?", (q["id"],)).fetchone()
            con.close()
            already_wrong = bool(r and r[0])
        except Exception:
            pass
        if q.get("multi"):
            txt, col = "本题为两空题/多空题，不计对错；请看解析图。", "#8A5A00"
        elif not ans:
            txt, col = "答案未识别，请看解析图（不计对错）。", "#8A5A00"
        elif chosen == ans:
            txt, col = (f"回答正确 ✔（正确答案：{ans}）" + ("；该题仍在错题本中（重做不删除）" if already_wrong else "")), "#1F6B3A"
        else:
            txt, col = f"回答错误 ✘（你选 {chosen}，正确答案：{ans}）；已记入本板块错题本", "#9B2C2C"
        f = tk.Frame(self.inner, bg="#FFFFFF"); f.pack(anchor="w", padx=18, pady=(2, 4))
        tk.Label(f, text=txt, font=self._f(11, True), fg=col, bg="#FFFFFF").pack(side="left")
        RoundButton(f, text="下一题 →", command=self._next, font=self._f(10, True), bg="#2563EB", fg="#FFFFFF", padx=12, pady=4).pack(side="left", padx=(20, 0))
        ai = self._img_label(q.get("a_img"))
        if ai:
            tk.Label(self.inner, text="答案与解析（原书页）：", font=self._f(9.5, True), bg="#FFFFFF").pack(anchor="w", padx=18, pady=(8, 2))
            ai.pack(anchor="w", padx=18, pady=4)

    def _next(self):
        self.idx += 1
        self.show_question()

    def show_done(self):
        self._clear()
        correct = 0; total = 0
        for q in self.session:
            chosen = self.session_ans.get(q["id"])
            if chosen is None or not q.get("answer"):
                continue
            total += 1
            if chosen == q["answer"]:
                correct += 1
        tk.Label(self.inner, text="本组完成", font=self._f(16, True), bg="#FFFFFF").pack(anchor="w", padx=18, pady=(20, 6))
        if self.mode in ("random", "recent"):
            rate = f"{correct / total * 100:.0f}%" if total else "—"
            done_txt = f"{self.session_title}：本轮作答 {total} 题，答对 {correct} 题，本轮正确率 {rate}。"
        elif self.mode == "daily":
            done_txt = f"{self.session_title}：本组完成 {total} 题（每日任务不统计正确率，错题见错题本）。"
        else:
            done_txt = f"{self.session_title}：本组作答 {total} 题。"
        tk.Label(self.inner, text=done_txt, font=self._f(11), bg="#FFFFFF").pack(anchor="w", padx=18)
        if self.session_tag == "extra":
            n_all = len(self._daily_questions())
            tk.Label(self.inner, text=f"加题已完成：新增 {len(self.session)} 题已并入今日题目总练习（今日共 {n_all} 题）。",
                     font=self._f(10), bg="#FFFFFF", fg="#1F6B3A").pack(anchor="w", padx=18, pady=(4, 0))
        tk.Label(self.inner, text="提示：错题已在对应板块错题本中；重做正确不会移除错题。", font=self._f(9.5), bg="#FFFFFF", fg="#64748B").pack(anchor="w", padx=18, pady=(4, 0))
        bar = tk.Frame(self.inner, bg="#FFFFFF"); bar.pack(anchor="w", padx=18, pady=(14, 0))
        if self.session_tag in ("today", "extra", "redo", "redo_all"):
            RoundButton(bar, text="查看今日题目（回看）", command=self.start_today, font=self._f(10, True), bg="#2563EB", fg="#FFFFFF", padx=12, pady=5).pack(side="left", padx=(0, 8))
        RoundButton(bar, text="返回本板块首页", command=self.show_home, font=self._f(10), padx=12, pady=5).pack(side="left")
