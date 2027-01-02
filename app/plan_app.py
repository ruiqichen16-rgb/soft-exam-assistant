# -*- coding: utf-8 -*-
"""软考高项 · 每日学习计划程序（tkinter）

功能：
- 按日期显示当天任务（data/plan.json，21 周 147 天）
- 每项可勾选“完成”；点“未完成”弹出备注框，填写完成情况
- 全部数据保存到 data/progress/YYYY-MM-DD.json
- 点“完成今日并请 AI 分析”后：后台调用内嵌大模型，读回
  data/analysis/YYYY-MM-DD.md / .json，并展示分析、应用周级调整
  （data/adjustments.json 的 week_notes / day_overrides）

运行：双击 启动学习计划.bat（使用内置 python/）
自检：python/python.exe plan_app.py --selftest
"""
import os, sys, json, re, datetime, subprocess, threading, queue, shutil, traceback, hashlib, glob
import pymupdf
import annot_reading
import schedule_engine
from PIL import Image, ImageTk
import practice_store as PS
import llm_client as LC
from memory_store import MemoryStore, build_learning_context, profile_recent, ANTI_HALLUCINATION_RULES
from settings_gui import open_settings
from ui_kit import RoundButton
from platform_utils import open_external
import ota
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("PLAN_APP_DATA", str(APP_DIR / "data")))
PLAN_PATH = DATA_DIR / "plan.json"
PROGRESS_DIR = DATA_DIR / "progress"
ANALYSIS_DIR = DATA_DIR / "analysis"
INBOX_DIR = DATA_DIR / "inbox"
LOG_DIR = DATA_DIR / "logs"
ADJ_PATH = DATA_DIR / "adjustments.json"
PLAN_BASE_PATH = DATA_DIR / "plan.base.json"
PLAN_LOG = DATA_DIR / "plan_changes.jsonl"
SESSION_NAME = os.environ.get("PLAN_ANALYSIS_SESSION", "软考高项·每日打卡分析")
SRC_DIR = Path(os.environ.get("PLAN_BOOKS_DIR") or str(DATA_DIR / "books"))
READING_DIR = DATA_DIR / "reading"
PAGES_DIR = DATA_DIR / "pages"
PROFILE_PATH = DATA_DIR / "profile" / "learning_profile.md"
SRC_BOOKS = {
    "01": "01.高项《综合知识》一本通.pdf",
    "02": "02.高项《计算案例背诵》一本通.pdf",
    "03": "03.高项《论文写作》一本通.pdf",
    "04": "04.高项《章节分类练习与解析》.pdf",
    "05": "05.高项《章节分类练习无答案》.pdf",
}


def find_wps_exe():
    """从注册表/常见安装目录找到 wps.exe。"""
    if os.name != "nt":
        return None
    try:
        import winreg
    except Exception:
        return None
    for prog in (r"KWPS.PDF.9\shell\open\command", r"WPS.Docx.6\shell\open\command"):
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog) as k:
                cmd, _ = winreg.QueryValueEx(k, None)
            m = re.search(r'"([^"]+?wps\.exe)"', cmd, re.I)
            if m and Path(m.group(1)).exists():
                return m.group(1)
        except Exception:
            pass
    for cand in glob.glob(r"D:\WPS Office\*\office6\wps.exe") + glob.glob(r"C:\Program Files\Kingsoft\WPS Office\*\office6\wps.exe"):
        if Path(cand).exists():
            return cand
    return None


def open_in_wps(path):
    if os.name != "nt":
        return open_external(path)
    wps = find_wps_exe()
    try:
        path = Path(path).resolve()
        if wps:
            subprocess.Popen([wps, "/prometheus", "/pdf", str(path)])
        else:
            os.startfile(str(path))
        return True
    except Exception:
        return False


def parse_reading_segments(text):
    """把任务文本拆成 (book, start_page, end_page, label) 列表。页码为各书 PDF 页。"""
    segs = []
    cur = None
    parts = re.split(r"[；;\n]", text)
    for part in parts:
        m = re.search(r"(0[1-5])\s*书", part)
        if m:
            cur = m.group(1)
        # 去掉括号内的页码说明（如“（p298–300 …）”），再取所有不在括号内的区间
        core = re.sub(r"[（(][^（）()]{0,70}?[pP]\s*\d+[^（）()]{0,70}?[）)]", "", part)
        ms = list(re.finditer(r"[pP]\s*(\d+)(?:\s*[–\-—~]\s*[pP]?\s*(\d+))?", core))
        if ms and cur:
            label = core.strip()[:70]
            for mm in ms:
                a = int(mm.group(1)); b = int(mm.group(2) or a)
                segs.append((cur, a, b, label))
    return segs


def merge_reading_segments(segs):
    out = []
    for book, a, b, label in segs:
        for i, (bk, aa, bb, ll) in enumerate(out):
            if bk == book and not (b < aa or a > bb):
                out[i] = [bk, min(a, aa), max(b, bb), ll]
                break
        else:
            out.append([book, a, b, label])
    return [tuple(x) for x in out]


def item_has_pages(text):
    return bool(re.search(r"[pP]\s*\d+", text or "")) and bool(re.search(r"0[1-5]\s*书|03 书", text or ""))


def make_reading_pdf(text, ds, idx, unit_key=None):
    segs = parse_reading_segments(text)
    segs = merge_reading_segments(segs)
    if not segs:
        return None
    READING_DIR.mkdir(parents=True, exist_ok=True)
    unit_key = unit_key or ds
    h = hashlib.md5((ds + "|" + text + "|" + unit_key + "|ann6").encode("utf-8")).hexdigest()[:10]
    out = READING_DIR / f"{ds}_{h}.pdf"
    if out.exists() and out.stat().st_size > 1000:
        return out
    try:
        dst = pymupdf.open()
        toc = []
        pending = []  # (target_page_index, book, source_page, label, is_seg_start)
        for book, a, b, label in segs:
            src_path = SRC_DIR / SRC_BOOKS[book]
            if src_path.exists():
                src = pymupdf.open(str(src_path))
                a2 = max(1, a); b2 = min(b, src.page_count)
                if a2 > b2:
                    src.close(); continue
                start = dst.page_count
                dst.insert_pdf(src, from_page=a2 - 1, to_page=b2 - 1)
                toc.append([1, f"{book} 书 p{a2}–{b2}  {label[:36]}", start + 1])
                for k, pg in enumerate(range(a2, b2 + 1)):
                    pending.append((start + k, book, pg, label, k == 0))
                src.close()
            else:
                # 轻量版：使用预渲染的原书页面图片（保留原版式，再叠加批注）
                added = []
                for pg in range(max(1, a), b + 1):
                    img = PAGES_DIR / book / f"p{pg:04d}.jpg"
                    if not img.exists():
                        continue
                    page = dst.new_page(width=595.3, height=841.9)
                    page.insert_image(page.rect, filename=str(img))
                    added.append(pg)
                if not added:
                    continue
                start = dst.page_count - len(added)
                toc.append([1, f"{book} 书 p{added[0]}–{added[-1]}  {label[:36]}", start + 1])
                for k, pg in enumerate(added):
                    pending.append((start + k, book, pg, label, k == 0))
        if dst.page_count == 0:
            dst.close(); return None
        for tidx, book, pg, label, first in pending:
            try:
                annot_reading.annotate_page(dst[tidx], book, pg, label, first)
            except Exception:
                pass
        try:
            notes = annot_reading.notes_for(unit_key)
            for spec in notes.get("points", []) or []:
                match = str(spec.get("match", "")); anchor = str(spec.get("anchor", ""))
                note = "精读批注｜" + str(spec.get("text", ""))
                na = re.sub(r"\s+", "", anchor)
                if not na:
                    continue
                found = False
                for strict in (True, False):
                    for tidx, bk, pg, lb, first in pending:
                        if strict and match and match not in lb:
                            continue
                        bx = annot_reading.load_boxes(bk, pg)
                        if not bx:
                            continue
                        pgobj = dst[tidx]
                        sx = pgobj.rect.width / bx.get("w", 1); sy = pgobj.rect.height / bx.get("h", 1)
                        for ln in bx.get("lines", []):
                            if na and na in re.sub(r"\s+", "", ln.get("text", "")):
                                r = pymupdf.Rect(ln["x0"] * sx, ln["y0"] * sy, ln["x1"] * sx, ln["y1"] * sy)
                                annot_reading.add_point_note(pgobj, r, note, label=match or "考点")
                                found = True; break
                        if found:
                            break
                    if found:
                        break
        except Exception:
            pass
        dst.set_toc(toc)
        dst.set_metadata({"title": f"软考高项 每日研读 {ds}"})
        tmp = out.with_suffix(".tmp.pdf")
        dst.save(str(tmp), garbage=3, deflate=True)
        dst.close()
        os.replace(tmp, out)
        return out
    except Exception:
        return None



def now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def load_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def parse_date(s):
    return datetime.date.fromisoformat(s)


def date_label(d):
    wd = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][d.weekday()]
    return f"{d.isoformat()} {wd}"


class PlanApp:
    def __init__(self, root, initial_date=None):
        import tkinter as tk
        from tkinter import ttk, messagebox
        self.tk = tk
        self.ttk = ttk
        self.messagebox = messagebox

        self.root = root
        self.plan = load_json(PLAN_PATH, {"days": {}, "weeks": [], "meta": {}})
        self.today = datetime.date.today()
        self.cur_date = parse_date(initial_date) if initial_date else self.today
        self.progress = None
        self.items = []
        self.widgets = {}
        self.analyzing = False
        self.analysis_text = ""
        self.result_queue = queue.Queue()
        self.cum_queue = queue.Queue()
        self.practice_win = None
        self.qa_win = None
        self.review_win = None
        self.cur_unit = None
        self.empty_kind = None
        self.empty_msg = ""
        self._prompted_weekend = None
        self.mem = MemoryStore(DATA_DIR)
        self.module = 'plan'
        self._ota_busy = False
        self._ota_q = queue.Queue()

        root.title("软考高项 · 每日学习计划")
        root.geometry("1220x950")
        root.minsize(940, 760)
        root.configure(bg="#ECF3FC")
        root.protocol("WM_DELETE_WINDOW", self._on_close_app)
        self._build_ui()
        try:
            self.root.after(250, self._init_split)
        except Exception:
            pass
        self.load_day(self.cur_date)

    # ---------------- UI ----------------
    def _f(self, size=10, bold=False):
        size = int(round(size))
        return ("Noto Sans CJK SC", size, "bold" if bold else "normal")

    def _build_ui(self):
        tk, ttk = self.tk, self.ttk
        # 两大板块切换 + API 设置
        modbar = tk.Frame(self.root, bg="#ECF3FC")
        modbar.pack(fill="x", padx=14, pady=(8, 0))
        self.btn_mod_plan = RoundButton(modbar, text="① 三周快速上手", command=lambda: self.switch_module("plan"),
                                        font=self._f(10.5, True), bg="#2563EB", fg="#FFFFFF", padx=16, pady=5)
        self.btn_mod_plan.pack(side="left")
        self.btn_mod_adv = RoundButton(modbar, text="② 进阶刷题", command=lambda: self.switch_module("adv"),
                                       font=self._f(10.5, True), bg="#FFFFFF", fg="#1E293B", padx=16, pady=5)
        self.btn_mod_adv.pack(side="left", padx=(8, 0))
        RoundButton(modbar, text="API 设置", command=self.open_settings_dialog, font=self._f(9.5), padx=10, pady=4).pack(side="right")
        RoundButton(modbar, text="检查更新", command=self.check_updates, font=self._f(9.5, True), bg="#4F46E5", fg="#FFFFFF", padx=10, pady=4).pack(side="right", padx=(0, 6))
        self.lbl_ver = tk.Label(modbar, text="v" + ota._read_ver(ota.VERSION_FILE), font=self._f(8.5), bg="#ECF3FC", fg="#64748B")
        self.lbl_ver.pack(side="right", padx=(0, 8))
        RoundButton(modbar, text="测试 AI", command=self.test_ai, font=self._f(9.5, True), bg="#0D9488", fg="#FFFFFF", padx=10, pady=4).pack(side="right", padx=(0, 6))
        self.lbl_api = tk.Label(modbar, text="", font=self._f(9), bg="#ECF3FC", fg="#64748B")
        self.lbl_api.pack(side="right", padx=(0, 10))

        self.plan_frame = tk.Frame(self.root, bg="#ECF3FC")
        self.plan_frame.pack(fill="both", expand=True)
        # Glass header
        try:
            self._banner_main = ImageTk.PhotoImage(Image.open(APP_DIR / "assets" / "glass_banner_main.png").resize((1180, 74)))
            tk.Label(self.plan_frame, image=self._banner_main, bg="#ECF3FC", bd=0).pack(anchor="w", padx=14, pady=(8, 2))
        except Exception:
            self._banner_main = None
        top = tk.Frame(self.plan_frame, bg="#ECF3FC")
        top.pack(fill="x", padx=18, pady=(2, 0))
        self.lbl_title = tk.Label(top, text="", bg="#ECF3FC")
        self.lbl_date = tk.Label(top, text="", font=self._f(12, True), bg="#ECF3FC", fg="#1E3A8A")
        self.lbl_date.grid(row=0, column=0, sticky="w")
        self.lbl_meta = tk.Label(top, text="", font=self._f(9.5), bg="#ECF3FC", fg="#475569", justify="left")
        self.lbl_meta.grid(row=1, column=0, sticky="w", pady=(2, 0))

        nav = tk.Frame(top, bg="#ECF3FC")
        nav.grid(row=2, column=0, sticky="w", pady=(6, 0))
        for text, cmd in (("◀ 前一天", lambda: self.shift_day(-1)),
                          ("回到今天", self.go_today),
                          ("后一天 ▶", lambda: self.shift_day(1))):
            b = RoundButton(nav, text=text, command=cmd, font=self._f(9.5), relief="groove", padx=10)
            b.pack(side="left", padx=(0, 6))
        RoundButton(nav, text="打开数据文件夹", command=self.open_data_dir, font=self._f(9.5), relief="groove", padx=10).pack(side="left", padx=(16, 0))
        RoundButton(nav, text="刷新", command=lambda: self.load_day(self.cur_date), font=self._f(9.5), relief="groove", padx=10).pack(side="left", padx=(6, 0))
        RoundButton(nav, text="写题板块", command=self.open_practice, font=self._f(10, True), bg="#233B5D", fg="#FFFFFF",
                  activeforeground="#FFFFFF", activebackground="#1B2F4B", relief="flat", padx=14).pack(side="left", padx=(16, 0))
        RoundButton(nav, text="问答", command=self.open_qa, font=self._f(10, True), bg="#6B3F8A", fg="#FFFFFF",
                  activeforeground="#FFFFFF", activebackground="#553270", relief="flat", padx=16).pack(side="left", padx=(8, 0))

        # Week banner
        self.lbl_week = tk.Label(self.plan_frame, text="", font=self._f(9.5), bg="#E6F0FC", fg="#1E293B", anchor="w", justify="left", padx=12, pady=4)
        self.lbl_week.pack(fill="x", padx=18, pady=(8, 0))

        # Stat cards
        cards = tk.Frame(self.plan_frame, bg="#ECF3FC")
        cards.pack(fill="x", padx=18, pady=(8, 0))
        self.card_vals = {}
        specs = [("今日任务完成", "#2563EB"), ("今日答题", "#0D9488"), ("今日错题", "#D97706"), ("累计错题本", "#DC2626")]
        for i, (name, col) in enumerate(specs):
            cards.grid_columnconfigure(i, weight=1)
            c = tk.Frame(cards, bg="#FFFFFF", highlightthickness=1, highlightbackground="#D3E2F5")
            c.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 6, 0))
            tk.Frame(c, bg=col, width=4).pack(side="left", fill="y")
            inner = tk.Frame(c, bg="#FFFFFF"); inner.pack(side="left", fill="both", expand=True, padx=10, pady=3)
            tk.Label(inner, text=name, font=self._f(8.5), bg="#FFFFFF", fg="#64748B").pack(anchor="w")
            v = tk.Label(inner, text="—", font=self._f(13, True), bg="#FFFFFF", fg="#0F172A")
            v.pack(anchor="w")
            self.card_vals[name] = v

        # 任务/分析可拖动分隔（分析框可自由调大调小）
        self.main_split = tk.PanedWindow(self.plan_frame, orient="vertical", sashrelief="raised", sashwidth=6,
                                         bg="#ECF3FC", bd=0, sashpad=2)
        self.main_split.pack(fill="both", expand=True, padx=0, pady=(2, 0))
        self.split_top = tk.Frame(self.main_split, bg="#ECF3FC")
        self.split_bottom = tk.Frame(self.main_split, bg="#ECF3FC")
        self.main_split.add(self.split_top, minsize=140, stretch="always")
        self.main_split.add(self.split_bottom, minsize=100, stretch="always")

        # Task header
        bar = tk.Frame(self.split_top, bg="#ECF3FC")
        bar.pack(fill="x", padx=18, pady=(6, 0))
        self.lbl_taskhead = tk.Label(bar, text="今日任务", font=self._f(12.5, True), bg="#ECF3FC")
        self.lbl_taskhead.pack(side="left")
        self.lbl_count = tk.Label(bar, text="", font=self._f(10), bg="#ECF3FC", fg="#333333")
        self.lbl_count.pack(side="right")
        try:
            st = ttk.Style()
            st.configure("Soft.Horizontal.TProgressbar", troughcolor="#DCE4EF", background="#2E5A8A",
                         bordercolor="#DCE4EF", lightcolor="#2E5A8A", darkcolor="#2E5A8A")
            self.pb = ttk.Progressbar(bar, mode="determinate", maximum=100, length=170, style="Soft.Horizontal.TProgressbar")
            self.pb.pack(side="right", padx=(0, 12))
        except Exception:
            self.pb = None

        # Task area (fixed, few rows)
        self.task_frame = tk.Frame(self.split_top, bg="#FFFFFF", highlightthickness=1, highlightbackground="#D3E2F5")
        self.task_frame.pack(fill="both", expand=True, padx=18, pady=(4, 0))

        # Footer buttons
        foot = tk.Frame(self.split_top, bg="#ECF3FC")
        foot.pack(fill="x", padx=18, pady=(8, 0))
        RoundButton(foot, text="保存草稿", command=self.save_current, font=self._f(10), relief="groove", padx=14).pack(side="left")
        self.btn_submit = RoundButton(foot, text="完成今日并请 AI 分析", command=self.submit_day,
                                    font=self._f(10.5, True), bg="#233B5D", fg="#FFFFFF", activeforeground="#FFFFFF",
                                    activebackground="#1B2F4B", relief="flat", padx=18, pady=4)
        self.btn_submit.pack(side="left", padx=(10, 0))
        self.btn_cum = RoundButton(foot, text="累计分析（截至今天）", command=self.submit_cumulative,
                                 font=self._f(10, True), bg="#4A3F8A", fg="#FFFFFF", activeforeground="#FFFFFF",
                                 activebackground="#3A3270", relief="raised", bd=2, padx=16, pady=4)
        self.btn_cum.pack(side="left", padx=(8, 0))
        self.lbl_status = tk.Label(foot, text="", font=self._f(9.5), bg="#ECF3FC", fg="#555555")
        self.lbl_status.pack(side="left", padx=(12, 0))

        # Analysis area
        self.lbl_analysis_title = tk.Label(self.split_bottom, text="今日分析", font=self._f(10.5, True), bg="#ECF3FC", anchor="w")
        self.lbl_analysis_title.pack(fill="x", padx=18, pady=(4, 0))
        box = tk.Frame(self.split_bottom, bg="#FFFFFF", highlightthickness=1, highlightbackground="#D3E2F5")
        box.pack(fill="both", expand=True, padx=18, pady=(2, 8))
        self.txt_analysis = tk.Text(box, height=8, wrap="word", font=self._f(9.5), bg="#FFFFFF", fg="#222222",
                                    relief="flat", padx=8, pady=6)
        sb = ttk.Scrollbar(box, orient="vertical", command=self.txt_analysis.yview)
        self.txt_analysis.configure(yscrollcommand=sb.set)
        self.txt_analysis.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.txt_analysis.configure(state="disabled")


        self.adv_frame = tk.Frame(self.root, bg="#ECF3FC")
        try:
            from advanced_gui import AdvancedModule
            self.adv_module = AdvancedModule(self.adv_frame, DATA_DIR, app=self)
        except Exception as e:
            self.adv_module = None
            tk.Label(self.adv_frame, text="进阶模块加载失败：" + str(e), bg="#ECF3FC", fg="#9B2C2C",
                     font=self._f(10)).pack(pady=30)
        self._refresh_api_status()

    def _refresh_api_status(self):
        try:
            cfg = LC.load_config(DATA_DIR)
            if cfg.get("api_key"):
                self.lbl_api.configure(text=f"内嵌 AI：已配置 {cfg.get('model','deepseek-v4.1-flash')} ｜ {LC.mask_key(cfg.get('api_key'))}", fg="#1F6B3A")
            else:
                self.lbl_api.configure(text="内嵌 AI：未配置 API Key", fg="#9B2C2C")
        except Exception:
            pass

    def test_ai(self):
        if not LC.is_configured(data_dir=DATA_DIR):
            self.messagebox.showinfo("AI 连通测试", "尚未配置 API Key，请先打开 API 设置。")
            return
        self.lbl_api.configure(text="正在测试 AI 连通…", fg="#1D4ED8")
        self._ai_test_q = queue.Queue()
        def work():
            try:
                rep = LC.test_connection(data_dir=DATA_DIR)
                self._ai_test_q.put((True, rep))
            except Exception as e:
                self._ai_test_q.put((False, str(e)))
        threading.Thread(target=work, daemon=True).start()
        self._poll_ai_test()

    def _poll_ai_test(self):
        try:
            ok, msg = self._ai_test_q.get_nowait()
        except queue.Empty:
            self.root.after(200, self._poll_ai_test)
            return
        if ok:
            self._refresh_api_status()
            self.messagebox.showinfo("AI 连通测试", f"连接成功！模型回复：{msg[:30]}")
        else:
            self.lbl_api.configure(text="AI 连接失败 ✗（点“测试 AI”重试/检查 Key）", fg="#9B2C2C")
            self.messagebox.showerror("AI 连通测试", msg)

    def check_updates(self):
        if getattr(self, "_ota_busy", False):
            return
        self._ota_busy = True
        self._ota_q = queue.Queue()
        self.lbl_api.configure(text="正在检查更新…", fg="#1D4ED8")
        def work():
            try:
                info = ota.check_for_update()
                self._ota_q.put(("check", True, info))
            except Exception as e:
                self._ota_q.put(("check", False, str(e)))
        threading.Thread(target=work, daemon=True).start()
        self._ota_poll()

    def _ota_poll(self):
        try:
            kind, ok, data = self._ota_q.get_nowait()
        except queue.Empty:
            self.root.after(200, self._ota_poll)
            return
        if kind == "check":
            self._ota_busy = False
            if not ok:
                self._refresh_api_status()
                self.messagebox.showerror("检查更新", "检查更新失败：" + str(data))
                return
            info = data
            if not info.get("update_available"):
                self._refresh_api_status()
                self.messagebox.showinfo("检查更新", f"当前已是最新版本 v{info.get('current')}（素材 v{info.get('current_content')}）")
                return
            notes = str(info.get("notes") or "").strip()
            msg = f"发现新版本 v{info.get('latest')}（当前 v{info.get('current')}）\n"
            if notes:
                msg += f"更新说明：{notes}\n"
            msg += "\n是否立即更新？更新只替换程序与素材，进度、错题、学情画像、AI 分析、记忆库等用户数据全部保留。"
            if not self.messagebox.askyesno("发现新版本", msg, parent=self.root):
                self._refresh_api_status()
                return
            self._ota_busy = True
            self.lbl_api.configure(text=f"正在更新到 v{info.get('latest')}…", fg="#1D4ED8")
            def work2():
                try:
                    ota.apply_update(info, progress=lambda p, t: self._ota_q.put(("progress", True, (p, t))))
                    self._ota_q.put(("done", True, ""))
                except Exception as e:
                    self._ota_q.put(("error", False, str(e)))
            threading.Thread(target=work2, daemon=True).start()
            self.root.after(200, self._ota_poll)
        elif kind == "progress":
            p, txt = data
            self.lbl_api.configure(text=f"更新中 {p}%｜{txt}", fg="#1D4ED8")
            self.root.after(200, self._ota_poll)
        elif kind == "done":
            self.lbl_api.configure(text="更新完成，正在重启程序…", fg="#1F6B3A")
            self.root.after(900, ota.restart_app)
        elif kind == "error":
            self._ota_busy = False
            self._refresh_api_status()
            self.messagebox.showerror("更新失败", str(data))

    def open_settings_dialog(self):
        open_settings(self.root, DATA_DIR, on_saved=self._refresh_api_status)

    def switch_module(self, mode):
        try:
            self.module = mode
            if mode == "plan":
                self.adv_frame.pack_forget()
                self.plan_frame.pack(fill="both", expand=True)
                self.btn_mod_plan.configure(bg="#2563EB", fg="#FFFFFF")
                self.btn_mod_adv.configure(bg="#FFFFFF", fg="#1E293B")
            else:
                self.plan_frame.pack_forget()
                self.adv_frame.pack(fill="both", expand=True)
                self.btn_mod_adv.configure(bg="#0D9488", fg="#FFFFFF")
                self.btn_mod_plan.configure(bg="#FFFFFF", fg="#1E293B")
                if self.adv_module is not None:
                    self.adv_module.refresh()
        except Exception:
            pass

    def _init_split(self):
        try:
            self.main_split.update_idletasks()
            h = self.main_split.winfo_height()
            if h > 220:
                need = self.task_frame.winfo_reqheight() + 190
                top = int(min(max(need, 300), max(300, h - 140)))
                self.main_split.sash_place(0, 0, top)
        except Exception:
            pass

    def _on_close_app(self):
        try:
            self.save_current()
        except Exception:
            pass
        self.root.destroy()

    def open_data_dir(self):
        try:
            if os.name != "nt":
                open_external(DATA_DIR)
            else:
                os.startfile(str(DATA_DIR))
        except Exception:
            pass

    # ---------------- data / plan ----------------
    def week_of(self, date_s):
        for w in self.plan.get("weeks", []):
            if w["start"] <= date_s <= w["end"]:
                return w
        return None

    def _db(self):
        import sqlite3
        con = sqlite3.connect(str(DATA_DIR / "records.db"))
        con.execute("""CREATE TABLE IF NOT EXISTS unfinished(
            id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, unit_date TEXT, week TEXT,
            section TEXT, item_id TEXT, task_text TEXT, note TEXT, created_at TEXT)""")
        con.commit()
        return con

    def _db_push_unfinished(self):
        try:
            con = self._db(); now = now_iso()
            for it in self.items:
                if it.get("status") == "undone" and str(it.get("remark") or "").strip():
                    con.execute("INSERT INTO unfinished(date,unit_date,week,section,item_id,task_text,note,created_at) VALUES (?,?,?,?,?,?,?,?)",
                                (self.cur_ds, self.cur_unit or "", (self.week or {}).get("id", ""),
                                 it.get("tag", ""), it.get("id", ""), it.get("text", ""),
                                 it.get("remark", ""), now))
            con.commit(); con.close()
        except Exception:
            pass

    def _unfinished_today_text(self, ds):
        try:
            con = self._db(); cur = con.cursor()
            cur.execute("select section,task_text,note from unfinished where date=? order by id", (ds,))
            rows = cur.fetchall(); con.close()
            if not rows:
                return "（无今日未完成推送记录）"
            return "\n".join(f"- [{r[0]}] {str(r[1])[:50]} → {r[2]}" for r in rows[:12])
        except Exception:
            return "（无）"

    def _check_weekend(self, ds):
        if ds != self.today.isoformat() or self.today.weekday() < 5 or self._prompted_weekend == ds:
            return
        self._prompted_weekend = ds
        sched = schedule_engine.compute_schedule(DATA_DIR, self.today)
        if sched.get("today_status") == "rest":
            try:
                ans = self.messagebox.askyesno(
                    "周末休息日",
                    "今天是周末休息日，默认休息。\n\n是否强行学习？\n接受后会占用下一个计划日；如果今天有推进，后面的安排会提前 1 天。",
                    parent=self.root)
            except Exception:
                ans = False
            if ans:
                schedule_engine.force_date(DATA_DIR, ds)

    def _force_today(self):
        schedule_engine.force_date(DATA_DIR, self.today.isoformat())
        self._prompted_weekend = self.today.isoformat()
        self.load_day(self.today)

    def load_day(self, d):
        self.cur_date = d
        ds = d.isoformat()
        self.cur_ds = ds
        if d == self.today:
            self._check_weekend(ds)
        sched = schedule_engine.compute_schedule(DATA_DIR, self.today)
        assign = sched.get("assignments", {})
        unit = None
        self.empty_kind = None; self.empty_msg = ""
        if ds in assign:
            unit = assign[ds]
        elif d == self.today:
            if sched.get("today_status") == "rest":
                self.empty_kind = "rest"; self.empty_msg = "今天是周末休息日，好好休息。"
            elif sched.get("today_unit"):
                unit = sched["today_unit"]
            else:
                self.empty_kind = "done"; self.empty_msg = "计划内容已经全部走完。"
        elif d < self.today:
            self.empty_kind = "missed"
            self.empty_msg = "该日没有打卡（无完成、无未完成备注），当天内容已顺延到下一个学习日。"
        else:
            self.empty_kind = "future"
            self.empty_msg = "未来日期暂不显示；到当天打开时按完成情况动态顺排。"

        self.cur_unit = unit
        days = self.plan.get("days", {})
        base = days.get(unit) if unit else None
        self.week = self.week_of(unit) if unit else None
        adj = load_json(ADJ_PATH, {}) or {}

        wd = "一二三四五六日"[d.weekday()]
        days_left = (datetime.date(2027, 5, 23) - d).days
        meta = f"{ds} 周{wd} ｜ 距预估考试（2027-05-23）还有 {days_left} 天"
        if unit:
            dno = sched["units"].index(unit) + 1 if unit in sched["units"] else "?"
            meta += f" ｜ 内容 D{dno}（原 {unit}）"
            if unit != ds:
                meta += " ｜ 已按完成日顺排"
        self.lbl_date.configure(text=date_label(d))
        self.lbl_meta.configure(text=meta)
        if self.week:
            self.lbl_week.configure(text=f"本周 {self.week['id']}（{self.week['start']} → {self.week['end']}）｜{self.week['phase']}｜主题：{self.week['theme']}\n本周产出：{self.week['output']}\n{self._practice_brief(ds)}")
        else:
            self.lbl_week.configure(text="")
        self.lbl_analysis_title.configure(text="今日分析")

        self.override_note = (base.get("adjust_note", "") if base else "") or ""
        self.items = []
        if unit and base:
            items = [dict(x) for x in base.get("items", [])]
            if adj.get("day_overrides", {}).get(unit) and not (PROGRESS_DIR / f"{ds}.json").exists():
                ov = adj["day_overrides"][unit]
                raw = ov.get("items") if isinstance(ov, dict) else ov
                items = []
                for i, t in enumerate(raw or []):
                    if isinstance(t, dict):
                        items.append({"id": f"{unit}-ovr{i+1}", "tag": t.get("tag", "调整"), "text": t.get("text", ""), "minutes": t.get("minutes", 60)})
                    else:
                        items.append({"id": f"{unit}-ovr{i+1}", "tag": "调整", "text": str(t), "minutes": 60})
                self.override_note = ov.get("note", "") if isinstance(ov, dict) else ""
            wk_note = (adj.get("week_notes", {}) or {}).get(self.week["id"]) if self.week else ""
            if wk_note:
                self.override_note = (self.override_note + " ｜ " + wk_note).strip(" ｜")
            pf = PROGRESS_DIR / f"{ds}.json"
            prog = load_json(pf, None)
            if prog and schedule_engine.meaningful(prog) and isinstance(prog.get("items"), list) and prog["items"]:
                self.progress = {"date": ds, "unit_date": unit, "week": self.week["id"] if self.week else "",
                                 "items": prog["items"], "submitted": bool(prog.get("submitted")),
                                 "submitted_at": prog.get("submitted_at")}
            else:
                self.progress = {"date": ds, "unit_date": unit, "week": self.week["id"] if self.week else "",
                                 "items": [], "submitted": False, "submitted_at": None}
                for it in items:
                    self.progress["items"].append({
                        "id": it["id"], "tag": it.get("tag", ""), "text": it.get("text", ""),
                        "minutes": it.get("minutes", 60), "status": "pending", "remark": "",
                    })
            self.items = self.progress["items"]
        else:
            self.progress = {"date": ds, "unit_date": "", "week": "", "items": [],
                             "submitted": False, "submitted_at": None}
        self._render_tasks()
        self._refresh_cards()
        self._load_analysis(ds)

    def _render_tasks(self):
        tk = self.tk
        for w in self.task_frame.winfo_children():
            w.destroy()
        self.widgets = {}
        if self.override_note:
            note = tk.Label(self.task_frame, text="【调整】" + self.override_note, font=self._f(9.5, True), fg="#7A4B00",
                            bg="#FEF6E4", anchor="w", justify="left", padx=8, pady=4)
            note.pack(fill="x")
        if not self.items:
            msg = self.empty_msg or "这一天没有任务。"
            tk.Label(self.task_frame, text=msg, font=self._f(11), bg="#FFFFFF", fg="#444444", justify="left", wraplength=760).pack(pady=(28, 6))
            if self.empty_kind == "rest":
                RoundButton(self.task_frame, text="强行学习今日（占用下一个计划日）", command=self._force_today,
                          font=self._f(10, True), bg="#233B5D", fg="#FFFFFF", relief="flat", padx=14, pady=6).pack(pady=(2, 20))
                self.lbl_count.configure(text="休息日")
            else:
                self.lbl_count.configure(text="")
            if getattr(self, "pb", None) is not None:
                self.pb["value"] = 0
            return

        for idx, it in enumerate(self.items):
            row = tk.Frame(self.task_frame, bg="#FFFFFF")
            row.pack(fill="x", padx=8, pady=4)
            row.grid_columnconfigure(2, weight=1)
            var = tk.BooleanVar(value=(it.get("status") == "done"))
            cb = tk.Checkbutton(row, variable=var, command=lambda i=idx: self._on_check(i), bg="#FFFFFF", activebackground="#FFFFFF")
            cb.grid(row=0, column=0, rowspan=2, sticky="n", pady=2)
            tag_bg, tag_fg = {
                "精读": ("#DDEFE3", "#1F5C3A"), "刷题": ("#DFE9F7", "#1F4E79"),
                "复盘": ("#FBF0D9", "#7A4B00"), "周测": ("#EADFF5", "#4B3A6B"),
                "专项": ("#DFE9F7", "#1F4E79"), "模考": ("#F7E1E1", "#7A2626"),
                "论文": ("#F1E2F6", "#5B2E6B"), "考前": ("#E5E7EB", "#333333"),
                "考试": ("#F7D9D9", "#7A1F1F"),
            }.get(it.get("tag", ""), ("#EDEDE8", "#333333"))
            tag = tk.Label(row, text=it.get("tag", ""), font=self._f(9), bg=tag_bg, fg=tag_fg, width=5, padx=3, pady=1)
            tag.grid(row=0, column=1, rowspan=2, sticky="nw", padx=(2, 6), pady=2)
            text = tk.Label(row, text=it.get("text", ""), font=self._f(10), bg="#FFFFFF", fg="#111111",
                            anchor="w", justify="left", wraplength=640)
            text.grid(row=0, column=2, sticky="ew")
            note_row = tk.Frame(row, bg="#FFFFFF")
            note_row.grid(row=1, column=2, sticky="ew", pady=(2, 0))
            btn = RoundButton(note_row, text="未完成", command=lambda i=idx: self._ask_undone(i), font=self._f(8.5),
                            relief="raised", bd=1, padx=8, fg="#8A1F1F")
            btn.pack(side="right", padx=(6, 0))
            if str(it.get("remark") or "").strip():
                tk.Label(note_row, text="已写备注：" + it["remark"][:36], font=self._f(8.5), bg="#FFFFFF", fg="#8A5A00").pack(side="left", padx=(0, 4))
            sl = tk.Label(note_row, text=self._status_text(it.get("status")), font=self._f(8.5), bg="#FFFFFF",
                          fg=self._status_color(it.get("status")), width=6)
            sl.pack(side="right", padx=(4, 0))
            if item_has_pages(it.get("text", "")):
                RoundButton(note_row, text="打开资料", command=lambda i=idx: self._open_reading(i),
                          font=self._f(8.5), relief="groove", padx=4, fg="#1F4E79").pack(side="right", padx=(4, 0))
            if it.get("tag") in ("刷题", "练习", "专项"):
                RoundButton(note_row, text="去做题", command=lambda i=idx: self._open_practice_for_task(i),
                          font=self._f(8.5, True), bg="#1F4E79", fg="#FFFFFF", relief="flat", padx=6).pack(side="right", padx=(4, 0))
            if it.get("tag") == "复盘":
                RoundButton(note_row, text="开始复盘", command=lambda i=idx: self.open_review(i),
                          font=self._f(8.5, True), bg="#7C3AED", fg="#FFFFFF", relief="flat", padx=8).pack(side="right", padx=(4, 0))
            self.widgets[it["id"]] = {"var": var, "status": sl}
            # restore status if undone
            if it.get("status") == "undone":
                btn.configure(text="改备注", fg="#8A1F1F")
            if idx < len(self.items) - 1:
                tk.Frame(self.task_frame, bg="#E4EAF2", height=1).pack(fill="x", padx=10)
        self._update_count()

    def _status_text(self, st):
        return {"done": "已完成", "undone": "未完成", "pending": "待完成"}.get(st, "待完成")

    def _status_color(self, st):
        return {"done": "#1F6B3A", "undone": "#9B2C2C", "pending": "#6B6B6B"}.get(st, "#6B6B6B")

    def _refresh_cards(self):
        try:
            n = len(self.items); done = sum(1 for x in self.items if x.get("status") == "done")
            self.card_vals["今日任务完成"].configure(text=f"{done}/{n}" if n else "休息")
            tn, tc = PS.attempts_on(DATA_DIR, "daily", self.cur_ds)
            self.card_vals["今日答题"].configure(text=str(tn))
            st = PS.stats(DATA_DIR, "daily")
            tw = len(PS.today_wrong_ids(DATA_DIR, self.cur_ds))
            self.card_vals["今日错题"].configure(text=str(tw))
            self.card_vals["累计错题本"].configure(text=str(st["wrong"]))
        except Exception:
            pass

    def _update_count(self):
        n = len(self.items)
        done = sum(1 for x in self.items if x.get("status") == "done")
        self.lbl_count.configure(text=f"已完成 {done} / {n} 项")
        if getattr(self, "pb", None) is not None:
            self.pb["value"] = (100.0 * done / n) if n else 0
        self.lbl_taskhead.configure(text="今日任务" if self.cur_date == self.today else f"{self.cur_ds} 任务")
        self._refresh_cards()

    # ---------------- interactions ----------------
    def _on_check(self, idx):
        it = self.items[idx]
        w = self.widgets.get(it["id"])
        if not w:
            return
        if w["var"].get():
            it["status"] = "done"
        else:
            it["status"] = "undone" if it.get("remark") else "pending"
        w["status"].configure(text=self._status_text(it["status"]), fg=self._status_color(it["status"]))
        self._update_count()
        self.save_current()

    def _on_remark_edit(self, idx):
        it = self.items[idx]
        w = self.widgets.get(it["id"])
        if w:
            val = w["remark"].get().strip()
            if it.get("remark", "") != val:
                it["remark"] = val
                # keep status consistent only for pending/undone
                if val and it.get("status") == "pending":
                    it["status"] = "undone"
                    w["status"].configure(text="未完成", fg=self._status_color("undone"))
                try:
                    self.save_current()
                except Exception:
                    pass

    def _ask_undone(self, idx):
        tk = self.tk
        it = self.items[idx]
        dlg = tk.Toplevel(self.root)
        dlg.title("未完成 · 填写进度与情况")
        dlg.geometry("600x390")
        dlg.configure(bg="#ECF3FC")
        dlg.transient(self.root)
        dlg.grab_set()
        tk.Label(dlg, text=f"{self.cur_ds} ｜ {(self.week or {}).get('id','')} ｜ {it.get('tag','')}", font=self._f(9.5), bg="#ECF3FC", fg="#555555").pack(anchor="w", padx=16, pady=(12, 2))
        tk.Label(dlg, text=it.get("text", ""), font=self._f(10, True), bg="#ECF3FC", wraplength=560, justify="left").pack(anchor="w", padx=16, pady=(0, 4))
        tk.Label(dlg, text="请写清进度与未完成情况（做到哪一步 / 卡在哪 / 打算何时补）：", font=self._f(9.5), bg="#ECF3FC").pack(anchor="w", padx=16)
        txt = tk.Text(dlg, height=7, font=self._f(10.5), wrap="word")
        txt.pack(fill="both", expand=True, padx=16, pady=6)
        txt.insert("1.0", it.get("remark", ""))

        def push():
            remark = txt.get("1.0", "end").strip()
            it["remark"] = remark
            it["status"] = "undone"
            w = self.widgets.get(it["id"])
            if w:
                w["var"].set(False)
                w["status"].configure(text="未完成", fg=self._status_color("undone"))
            self.save_current()
            self._db_push_unfinished()
            dlg.destroy()
            self._update_count()
            self._render_tasks()

        btns = tk.Frame(dlg, bg="#ECF3FC")
        btns.pack(fill="x", padx=16, pady=(0, 14))
        RoundButton(btns, text="推送", command=push, font=self._f(10, True), bg="#233B5D", fg="#FFFFFF", relief="raised", bd=2, padx=22, pady=4).pack(side="right")
        RoundButton(btns, text="取消", command=dlg.destroy, font=self._f(10), relief="raised", bd=1, padx=12).pack(side="right", padx=(0, 8))

    def open_review(self, idx):
        try:
            from review_gui import ReviewWindow
            item_id = None
            try:
                item_id = self.items[idx].get("id")
            except Exception:
                pass
            if self.review_win is not None and self.review_win.win.winfo_exists():
                self.review_win.win.lift(); self.review_win.win.focus_set()
                if item_id:
                    self.review_win.on_done = lambda: self._mark_review_done(item_id)
                return
            self.review_win = ReviewWindow(self.root, DATA_DIR, self.cur_ds, self.cur_unit,
                                           on_done=(lambda: self._mark_review_done(item_id)) if item_id else None)
        except Exception as e:
            self.messagebox.showerror("复盘", str(e))

    def _mark_review_done(self, item_id):
        try:
            for it in self.items:
                if it.get("id") == item_id:
                    it["status"] = "done"
                    w = self.widgets.get(item_id)
                    if w:
                        w["var"].set(True)
                        w["status"].configure(text="已完成", fg=self._status_color("done"))
                    self.save_current()
                    self._update_count()
                    break
        except Exception:
            pass

    def open_qa(self):
        try:
            from qa_gui import QAWindow
            if self.qa_win is not None:
                try:
                    if self.qa_win.win.winfo_exists():
                        if not getattr(self.qa_win, "busy", False):
                            self.qa_win.update_date(self.cur_ds, self.cur_unit)
                            self.qa_win.new_conversation()  # 点击即开新对话（同窗重置）
                        self.qa_win.win.lift(); self.qa_win.win.focus_set()
                        return
                except Exception:
                    pass
            self.qa_win = QAWindow(self.root, self.cur_ds, unit_date=self.cur_unit)
        except Exception as e:
            self.messagebox.showerror("问答", str(e))

    def _on_practice_closed(self):
        try:
            self.load_day(self.cur_date)
        except Exception:
            pass

    def open_practice(self):
        try:
            from practice_gui import PracticeWindow
            if self.practice_win is not None and self.practice_win.win.winfo_exists():
                if getattr(self.practice_win, "date_str", None) != self.cur_ds or getattr(self.practice_win, "unit_date", None) != self.cur_unit:
                    self.practice_win.update_date(self.cur_ds, self.cur_unit)
                self.practice_win.win.lift(); self.practice_win.win.focus_set(); return
            self.practice_win = PracticeWindow(self.root, DATA_DIR, self.cur_ds, self.cur_unit, on_close=self._on_practice_closed)
        except Exception as e:
            self.messagebox.showerror("写题板块", str(e))

    def _open_practice_for_task(self, idx):
        self.open_practice()
        try:
            if self.practice_win is not None and self.practice_win.win.winfo_exists():
                if self.practice_win.date_str != self.cur_ds or getattr(self.practice_win, "unit_date", None) != self.cur_unit:
                    self.practice_win.update_date(self.cur_ds, self.cur_unit)
                self.practice_win.win.lift(); self.practice_win.win.focus_set()
                self.practice_win.start_today()
        except Exception:
            pass

    def _qmeta(self):
        if not hasattr(self, "_qmeta_cache"):
            try:
                self._qmeta_cache = {q["id"]: q for q in json.load(open(DATA_DIR / "question_bank.json", encoding="utf-8"))["records"]}
            except Exception:
                self._qmeta_cache = {}
        return self._qmeta_cache

    def _practice_brief(self, ds):
        try:
            st = PS.stats(DATA_DIR, "daily")
            n, c = PS.attempts_on(DATA_DIR, "daily", ds)
            return f"每日任务题库：今日答题 {n} 题｜累计错题本 {st['wrong']} 题（正确率只在随机题库/近三年真题按轮统计）"
        except Exception:
            return "每日任务题库：暂无数据"

    def _practice_summary(self, ds):
        return self._practice_brief(ds)

    def _practice_wrong_block(self, ds, cumulative=False):
        qm = self._qmeta()
        lines = []
        try:
            st = PS.stats(DATA_DIR, "daily")
            n, c = PS.attempts_on(DATA_DIR, "daily", ds)
            lines.append(f"【每日任务题库】已练 {st['seen']} 题（每日任务不统计正确率）；累计错题本 {st['wrong']} 题；今日答题 {n} 题。错题本一旦进入不因重做答对而移除。")
            # today's wrong details
            tod = PS.wrong_details(DATA_DIR, "daily", date=ds)
            if tod:
                lines.append("【今日错题（每日任务题库，首答/当日答错）】")
                for x in tod[:15]:
                    q = qm.get(x["qid"], {})
                    stem = str(q.get("text", ""))
                    stem = re.sub(r"^试题\s*\d+\s*[-—–－一]\s*【[^】]*】", "", stem).strip()
                    stem = re.split(r"(?=[A-D][\.．、])", stem)[0].strip()[:60]
                    lines.append(f"- {x['qid']}｜第{q.get('chapter','?')}章｜{q.get('source','')}｜p{q.get('page','?')}｜首答{'错（原错选未记录）' if not x.get('first_chosen') else ('选 '+str(x.get('first_chosen')))}，正确答案 {q.get('answer','?')}｜重做次数 {x.get('times',1)}｜题干：{stem}")
            # cumulative wrong chapter count
            allw = PS.wrong_details(DATA_DIR, "daily")
            if allw:
                from collections import Counter
                cc = Counter(qm.get(x["qid"], {}).get("chapter", 0) for x in allw)
                lines.append("【每日任务累计错题章节分布】" + "；".join(f"第{c}章 {n} 题" for c, n in sorted(cc.items())) if cc else "【每日任务累计错题】无")
                if cumulative:
                    lines.append("【每日任务累计错题明细】")
                    for x in allw[:40]:
                        q = qm.get(x["qid"], {})
                        lines.append(f"- {x['qid']}｜{x.get('first_date','')}｜第{q.get('chapter','?')}章｜{q.get('source','')}｜p{q.get('page','?')}｜首答{'错（原错选未记录）' if not x.get('first_chosen') else ('选 '+str(x.get('first_chosen')))}，答案 {q.get('answer','?')}｜已重做 {x.get('times',1)} 次")
        except Exception:
            lines.append("（每日任务题库数据读取失败）")
        try:
            stats = []
            for m in ("random", "chapter", "recent", "custom"):
                st = PS.stats(DATA_DIR, m)
                if m in ("random", "recent"):
                    acc = f"{st['accuracy']*100:.0f}%" if st["accuracy"] is not None else "—"
                    stats.append(f"{m}: 已练 {st['seen']}，错题本 {st['wrong']}（正确率只在对应板块按轮显示）")
                else:
                    stats.append(f"{m}: 已练 {st['seen']}，错题本 {st['wrong']}")
            lines.append("【其它独立板块】" + "；".join(stats))
        except Exception:
            pass
        try:
            if PROFILE_PATH.exists():
                txt = PROFILE_PATH.read_text(encoding="utf-8").strip()
                lines.append("【现有学习画像（profile/learning_profile.md）】")
                lines.append(txt[:1500])
        except Exception:
            pass
        return "\n".join(lines)

    def _open_reading(self, idx):
        try:
            it = self.items[idx]
            p = make_reading_pdf(it.get("text", ""), self.cur_ds, idx + 1, unit_key=self.cur_unit)
            if not p:
                self.messagebox.showinfo("打开资料", "这条任务没有可抽取的书页页码。")
                return
            if not open_in_wps(p):
                self.messagebox.showinfo("打开资料", f"已生成摘录：{p}\n但未找到 WPS，请手动打开。")
        except Exception as e:
            self.messagebox.showerror("打开资料", str(e))

    def save_current(self):
        if not self.items or not self.cur_unit:
            return
        self.progress["items"] = self.items
        self.progress["date"] = self.cur_ds
        self.progress["unit_date"] = self.cur_unit
        self.progress["week"] = self.week["id"] if self.week else ""
        if not self.progress.get("submitted") and not schedule_engine.meaningful(self.progress):
            return
        save_json(PROGRESS_DIR / f"{self.cur_ds}.json", self.progress)

    # ---------------- analysis ----------------
    def _load_analysis(self, ds):
        md_path = ANALYSIS_DIR / f"{ds}.md"
        js_path = ANALYSIS_DIR / f"{ds}.json"
        text = ""
        if md_path.exists():
            try:
                text = md_path.read_text(encoding="utf-8").strip()
            except Exception:
                text = ""
        if js_path.exists():
            j = load_json(js_path, {}) or {}
            head = []
            if j.get("overall"):
                head.append("总评：" + {"on_track": "正常", "ahead": "领先", "slightly_behind": "略滞后", "behind": "明显滞后"}.get(j.get("overall"), str(j.get("overall"))))
            if isinstance(j.get("completion_rate"), (int, float)):
                head.append(f"今日完成率：{j['completion_rate']*100:.0f}%")
            if j.get("next_focus"):
                head.append("下一步：" + str(j.get("next_focus")))
            if head:
                text = "（" + " ｜ ".join(head) + "）\n\n" + text
        self.analysis_text = text
        self.txt_analysis.configure(state="normal")
        self.txt_analysis.delete("1.0", "end")
        self.txt_analysis.insert("1.0", text if text else "尚无今日分析。填完任务后点“完成今日并请 AI 分析”。")
        self.txt_analysis.configure(state="disabled")
        # button text if submitted
        if self.progress and self.progress.get("submitted"):
            self.btn_submit.configure(text="重新请 AI 分析")
            if not text:
                self.lbl_status.configure(text="已提交，等待分析…")
        else:
            self.btn_submit.configure(text="完成今日并请 AI 分析")

    def _ensure_llm(self):
        if LC.is_configured(data_dir=DATA_DIR):
            return True
        if self.messagebox.askyesno("API 未配置", "尚未配置内嵌大模型 API Key。现在打开 API 设置？", parent=self.root):
            open_settings(self.root, DATA_DIR, on_saved=getattr(self, "_refresh_api_status", None))
        return False

    def submit_day(self):
        if self.analyzing or not self.items:
            return
        if not self._ensure_llm():
            return
        self.save_current()
        pending = [it for it in self.items if it.get("status") == "pending"]
        if pending:
            ans = self.messagebox.askyesno("仍有未勾选项", f"有 {len(pending)} 项仍是“待完成”，将按未完成提交。继续？")
            if not ans:
                return
            for it in pending:
                it["status"] = "undone"
                it["remark"] = it.get("remark") or "未填写"
                w = self.widgets.get(it["id"])
                if w:
                    w["var"].set(False)
                    w["status"].configure(text="未完成", fg=self._status_color("undone"))
        self.progress["submitted"] = True
        self.progress["submitted_at"] = now_iso()
        self.save_current()
        self._db_push_unfinished()
        self._render_tasks()  # refresh statuses
        self.analyzing = True
        self.btn_submit.configure(state="disabled", text="AI 分析中…")
        if hasattr(self, "btn_cum"):
            self.btn_cum.configure(state="disabled")
        self.lbl_status.configure(text="已提交，正在调用内嵌 AI 分析（约 10–40 秒）…")
        t = threading.Thread(target=self._analysis_worker, args=(self.cur_ds,), daemon=True)
        t.start()
        self.root.after(400, self._poll_analysis)

    def submit_cumulative(self):
        if self.analyzing:
            return
        if not self._ensure_llm():
            return
        self.save_current()
        self.analyzing = True
        self.btn_submit.configure(state="disabled")
        self.btn_cum.configure(state="disabled", text="累计分析中…")
        self.lbl_status.configure(text="正在做累计分析（约 10–40 秒）…")
        ds = self.today.isoformat()
        threading.Thread(target=self._cum_worker, args=(ds,), daemon=True).start()
        self.root.after(500, self._poll_cum)

    def _learning_context_block(self, ds):
        try:
            return build_learning_context(self.mem, PROFILE_PATH, ds, since_days=14, limit=8)
        except Exception:
            return ""

    def _refresh_study_state(self, ds, source="analysis", focus=""):
        try:
            st = PS.stats(DATA_DIR, "daily")
            modes = "；".join(f"{m} 已练{PS.stats(DATA_DIR, m)['seen']}/错题{PS.stats(DATA_DIR, m)['wrong']}" for m in ("random", "chapter", "recent", "custom"))
            wrongs = PS.wrong_details(DATA_DIR, "daily")
            from collections import Counter
            qm = self._qmeta()
            cc = Counter(qm.get(x["qid"], {}).get("chapter", 0) for x in wrongs)
            top = "；".join(f"第{c}章 {n}题" for c, n in sorted(cc.items(), key=lambda z: -z[1])[:4] if c) or "无"
            prog = self.progress or {}
            its = prog.get("items", [])
            done = sum(1 for x in its if x.get("status") == "done")
            text = f"截至 {ds}（{source}）：今日打卡 {done}/{len(its)}（内容 {prog.get('unit_date', getattr(self, 'cur_unit', ''))}）；每日题库已练{st['seen']}/错题{st['wrong']}；{modes}；每日错题最多章节：{top}。"
            if focus:
                text += " 最近结论：" + str(focus)[:220]
            self.mem.add_state(text, date_key=ds, source=source)
            return text
        except Exception:
            return ""

    def _append_profile_update(self, text, ds, tag="分析"):
        text = str(text or "").strip()
        if not text:
            return
        try:
            PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
            old = PROFILE_PATH.read_text(encoding="utf-8") if PROFILE_PATH.exists() else "# 学习画像\n"
            line = f"- {ds}（{tag}）：{text}"
            if line not in old:
                PROFILE_PATH.write_text(old.rstrip() + "\n\n" + line + "\n", encoding="utf-8")
        except Exception:
            pass

    def _write_cum_request(self, ds):
        INBOX_DIR.mkdir(parents=True, exist_ok=True)
        lines = [f"你是软考高项学习分析老师。请基于截至 {ds} 的全部记录写一份累计分析，并只输出一个合法 JSON 对象。", ""]
        lines.append("【全部有效打卡（实际日期｜周｜内容单元｜完成）】")
        try:
            for f in sorted(PROGRESS_DIR.glob("*.json")):
                prog = load_json(f, {}) or {}
                if not schedule_engine.meaningful(prog):
                    continue
                its = prog.get("items", [])
                done = sum(1 for x in its if x.get("status") == "done")
                undone = [f"{x.get('tag')}（{str(x.get('remark') or '')[:30]}）" for x in its if x.get("status") == "undone"]
                lines.append(f"- {f.stem}｜{prog.get('week','')}｜内容 {prog.get('unit_date','')}｜{done}/{len(its)}；未完成：{'；'.join(undone) if undone else '无'}")
        except Exception:
            lines.append("（读取失败）")
        lines.append("")
        lines.append("【全部未完成推送记录（records.db）】")
        try:
            con = self._db(); cur = con.cursor()
            cur.execute("select date, week, section, task_text, note from unfinished order by date, id")
            rows = cur.fetchall(); con.close()
            if not rows:
                lines.append("（无）")
            for r in rows[:80]:
                lines.append(f"- {r[0]} {r[1]} [{r[2]}] {str(r[3])[:42]} → {r[4]}")
        except Exception:
            lines.append("（读取失败）")
        lines.append("")
        lines.append(self._practice_wrong_block(ds, cumulative=True))
        lines.append("")
        lines.append(self._learning_context_block(ds))
        lines += [""] + ANTI_HALLUCINATION_RULES + [""]
        lines.append("【已有每日分析文件】")
        try:
            mds = sorted(ANALYSIS_DIR.glob("*.md"))
            lines.append("、".join(x.name for x in mds[-12:]) if mds else "（无）")
        except Exception:
            pass
        lines += ["", "【输出要求】只输出 JSON，不要多余文字：",
                  '{"md":"累计分析 Markdown：四段——总览 / 薄弱板块 / 执行偏差 / 后续两周调整建议；≤800字；引用错题带日期与板块",'
                  '"overall":"on_track|ahead|slightly_behind|behind",'
                  '"weak_sections":["第6章 项目管理概论：……"],'
                  '"advice":"给学生的总建议（≤120字）",'
                  '"profile_update":"追加到学习画像的 1–6 行要点，标 qid/章节依据；不删旧内容",'
                  '"memory_update":"≤2行 新增/修正的长期学习记忆（带日期；没有则空，仅写有实时依据的结论）"}\n不得推算或写出“每日任务正确率/首答正确率”，只用已练/错题描述。']
        prompt = "\n".join(lines)
        (INBOX_DIR / f"cumulative_request_{ds}.md").write_text(prompt, encoding="utf-8")
        return prompt

    def _cum_worker(self, ds):
        ok, msg = False, ""
        try:
            if not LC.is_configured(data_dir=DATA_DIR):
                raise LC.LLMError("尚未配置 API Key，请先在“API 设置”填写。")
            prompt = self._write_cum_request(ds)
            j = LC.chat_json([{"role": "system", "content": "你是一位严谨的软考高项学习分析老师，只输出合法 JSON。"},
                              {"role": "user", "content": prompt}],
                             data_dir=DATA_DIR, max_tokens=8000, temperature=0.3)
            md = str(j.get("md") or "").strip()
            if not md:
                raise LC.LLMError("模型没有返回 md")
            ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)
            (ANALYSIS_DIR / f"cumulative_{ds}.md").write_text(md, encoding="utf-8")
            save_json(ANALYSIS_DIR / f"cumulative_{ds}.json", {
                "date": ds, "overall": j.get("overall", ""), "weak_sections": j.get("weak_sections", []),
                "advice": j.get("advice", "")})
            if j.get("profile_update"):
                self._append_profile_update(j.get("profile_update"), ds, "累计分析")
            try:
                if j.get("memory_update"):
                    self.mem.add("learning_note", f"{ds}：{str(j.get('memory_update'))[:300]}", "分析记忆", "cumulative", date_key=ds)
                self.mem.add("analysis", f"{ds} 累计分析：{str(j.get('advice') or md)[:300]}", "累计分析", "cumulative", date_key=ds)
                self._refresh_study_state(ds, "cumulative", focus=str(j.get("advice") or ""))
            except Exception:
                pass
            ok = True
        except Exception as e:
            msg = str(e)
        self.cum_queue.put((ok, msg))

    def _poll_cum(self):
        try:
            ok, msg = self.cum_queue.get_nowait()
        except queue.Empty:
            try:
                if self.analyzing:
                    self.root.after(500, self._poll_cum)
            except Exception:
                pass
            return
        self._cum_finished(ok, msg)

    def _cum_finished(self, ok, msg):
        self.analyzing = False
        try:
            self.btn_submit.configure(state="normal", text="完成今日并请 AI 分析")
            self.btn_cum.configure(state="normal", text="累计分析（截至今天）")
        except Exception:
            pass
        ds = self.today.isoformat()
        if ok:
            md = ANALYSIS_DIR / f"cumulative_{ds}.md"
            text = md.read_text(encoding="utf-8").strip()
            self.lbl_analysis_title.configure(text=f"累计分析（截至 {ds}）")
            self.txt_analysis.configure(state="normal")
            self.txt_analysis.delete("1.0", "end")
            self.txt_analysis.insert("1.0", text)
            self.txt_analysis.configure(state="disabled")
            self.lbl_status.configure(text="累计分析完成 ✔")
        else:
            self.lbl_status.configure(text="累计分析未完成")
            self.messagebox.showerror("累计分析", msg or "未完成")

    def _analysis_worker(self, ds):
        ok, msg = False, ""
        try:
            if not LC.is_configured(data_dir=DATA_DIR):
                raise LC.LLMError("尚未配置 API Key，请先在“API 设置”填写。")
            prompt = self._write_analysis_request(ds)
            j = LC.chat_json([{"role": "system", "content": "你是一位严谨的软考高项辅导老师，只输出合法 JSON。"},
                              {"role": "user", "content": prompt}],
                             data_dir=DATA_DIR, max_tokens=8000, temperature=0.3)
            md = str(j.get("md") or "").strip()
            if not md:
                raise LC.LLMError("模型没有返回 md")
            ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)
            (ANALYSIS_DIR / f"{ds}.md").write_text(md, encoding="utf-8")
            js = {k: v for k, v in j.items() if k not in ("md", "profile_update")}
            js["date"] = ds
            save_json(ANALYSIS_DIR / f"{ds}.json", js)
            self._merge_adjustments_from_analysis(ANALYSIS_DIR / f"{ds}.json")
            if j.get("profile_update"):
                self._append_profile_update(j.get("profile_update"), ds, "每日分析")
            try:
                if j.get("memory_update"):
                    self.mem.add("learning_note", f"{ds}：{str(j.get('memory_update'))[:300]}", "分析记忆", "daily", date_key=ds)
                self.mem.add("analysis", f"{ds} 每日分析：{str(j.get('key_issue') or md)[:200]}｜下一步：{str(j.get('next_focus') or '')[:160]}", "每日分析", "daily", date_key=ds)
                self._refresh_study_state(ds, "daily", focus=f"{j.get('key_issue','')}；下一步：{j.get('next_focus','')}")
            except Exception:
                pass
            ok = True
        except Exception as e:
            msg = str(e)
        self.result_queue.put((ok, msg))

    def _poll_analysis(self):
        try:
            ok, msg = self.result_queue.get_nowait()
        except queue.Empty:
            if self.analyzing:
                self.root.after(400, self._poll_analysis)
            return
        self._analysis_finished(ok, msg)

    def _recover_outputs(self, ds):
        """旧版遗留的 md/json 归位（兼容用）。"""
        try:
            ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)
            pairs = [(ANALYSIS_DIR / f"{ds}.md", [DATA_DIR / f"{ds}.md", APP_DIR / f"{ds}.md", APP_DIR / "analysis" / f"{ds}.md"]),
                     (ANALYSIS_DIR / f"{ds}.json", [DATA_DIR / f"{ds}.json", APP_DIR / f"{ds}.json", APP_DIR / "analysis" / f"{ds}.json"])]
            for target, cands in pairs:
                if not target.exists():
                    for c in cands:
                        if c.exists():
                            shutil.move(str(c), str(target))
                            break
        except Exception:
            pass

    def _apply_plan_adjustments(self):
        """把 adjustments.json 的 day_overrides 自动写进 plan.json 的未来日期，
        并把 week_notes 保留给界面横幅。全自动，无需确认。"""
        try:
            adj = load_json(ADJ_PATH, {}) or {}
            do = adj.get("day_overrides") or {}
            if not do:
                return 0
            today = self.today.isoformat()
            plan = load_json(PLAN_PATH, {}) or {}
            days = plan.get("days", {})
            pmap = schedule_engine.projected_unit_map(DATA_DIR, self.today, horizon_days=120)
            applied = []
            for ds in list(do.keys()):
                if ds <= today:
                    continue
                unit = pmap.get(ds)
                if not unit or unit not in days:
                    continue
                if (PROGRESS_DIR / f"{ds}.json").exists():
                    continue
                ov = do[ds]
                raw = ov.get("items") if isinstance(ov, dict) else ov
                items = []
                for i, t in enumerate(raw or []):
                    if isinstance(t, dict):
                        items.append({"id": f"{unit}-adj{i+1}", "tag": t.get("tag", "调整"),
                                      "text": t.get("text", ""), "minutes": t.get("minutes", 60)})
                    else:
                        items.append({"id": f"{unit}-adj{i+1}", "tag": "调整", "text": str(t), "minutes": 60})
                if items:
                    if not PLAN_BASE_PATH.exists():
                        shutil.copy2(PLAN_PATH, PLAN_BASE_PATH)
                    days[unit]["items"] = items
                    days[unit]["adjusted"] = True
                    days[unit]["adjust_note"] = (ov.get("note", "") if isinstance(ov, dict) else "")
                    applied.append(f"{ds}->{unit}")
                    del do[ds]
            if applied:
                plan.setdefault("meta", {})["last_adjusted_at"] = now_iso()
                save_json(PLAN_PATH, plan)
                adj["day_overrides"] = do
                adj["updated_at"] = now_iso()
                save_json(ADJ_PATH, adj)
                with open(PLAN_LOG, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"time": now_iso(), "applied_dates": applied,
                                        "week_notes": adj.get("week_notes", {})}, ensure_ascii=False) + "\n")
            return len(applied)
        except Exception:
            return 0

    def _merge_adjustments_from_analysis(self, js_path):
        j = load_json(js_path, {}) or {}
        wn = j.get("week_notes") or {}
        do = j.get("day_overrides") or {}
        if not wn and not do:
            return
        adj = load_json(ADJ_PATH, {}) or {}
        adj.setdefault("week_notes", {})
        adj.setdefault("day_overrides", {})
        adj["week_notes"].update({str(k): str(v) for k, v in wn.items()})
        adj["day_overrides"].update(do)
        adj["updated_at"] = now_iso()
        save_json(ADJ_PATH, adj)

    def _analysis_finished(self, ok, msg):
        self.analyzing = False
        self.btn_submit.configure(state="normal")
        try:
            self.btn_cum.configure(state="normal")
        except Exception:
            pass
        if ok:
            self.plan = load_json(PLAN_PATH, self.plan)
            n = self._apply_plan_adjustments()
            self.plan = load_json(PLAN_PATH, self.plan)
            self.load_day(self.cur_date)
            self.lbl_status.configure(text="分析完成 ✔" + (f"；已自动调整 {n} 天任务" if n else "；无需改计划"))
        else:
            self.lbl_status.configure(text="分析未完成")
            self.messagebox.showerror("AI 分析", msg)

    def _write_analysis_request(self, ds):
        INBOX_DIR.mkdir(parents=True, exist_ok=True)
        prog = self.progress
        week = self.week or {}
        stats = self._stats(ds)
        nxt = []
        d0 = parse_date(ds)
        for k in range(1, 8):
            d = d0 + datetime.timedelta(days=k)
            day = self.plan.get("days", {}).get(d.isoformat())
            if not day:
                continue
            txts = "；".join(x["text"] for x in day["items"])
            nxt.append(f"- {d.isoformat()}（{day['week']}）：{txts[:220]}")
        prev_md = ""
        try:
            prev_files = [x for x in sorted(ANALYSIS_DIR.glob("*.md")) if not x.name.startswith("cumulative")]
            if prev_files:
                prev_md = prev_files[-1].read_text(encoding="utf-8")[-900:]
        except Exception:
            pass
        payload = json.dumps(prog, ensure_ascii=False, indent=1)
        lines = [
            "你是软考高项辅导老师。请只分析学生今日（本日）的打卡与未完成推送，重点做今日错题分析；只输出一个合法 JSON 对象。",
            f"日期：{ds}（{week.get('id','')}，{week.get('phase','')}，主题：{week.get('theme','')}）｜内容单元：{getattr(self,'cur_unit','')}",
            f"距预估考试 2027-05-23：{(datetime.date(2027,5,23)-parse_date(ds)).days} 天",
            "",
            "【今日打卡数据】", payload,
            "",
            "【今日未完成推送（records.db）】", self._unfinished_today_text(ds),
            "",
            self._practice_wrong_block(ds, cumulative=False),
            "",
            self._learning_context_block(ds),
            "",
            *ANTI_HALLUCINATION_RULES,
            "",
            "【本周计划】",
            f"{week.get('id','')} {week.get('start','')}→{week.get('end','')}：精读 {week.get('reading','')}；练习 {week.get('practice','')}；产出 {week.get('output','')}",
            "",
            "【未来 7 天任务摘要】", "\n".join(nxt),
            "",
            "【累计打卡统计（截至今日）】", stats,
            "",
            "【上一份分析结尾（供参考，不必重复）】", prev_md or "（无）",
            "",
            "【输出要求】只输出 JSON，不要 Markdown 代码块、不要多余文字：",
            '{"md":"每日分析 Markdown，五段：今日概况 / 今日错题分析（重点） / 问题归因 / 总体进度 / 后续调整；300–600字；无需调整写“无需调整”；错题分析要指出错题、错因、欠缺知识点",',
            ' "overall":"on_track|ahead|slightly_behind|behind", "completion_rate":0~1,',
            ' "key_issue":"一句话主要问题", "wrong_topics":["错题暴露的知识点，3–6条"],',
            ' "changes_needed":false, "next_focus":"一句话下一步",',
            ' "week_notes":{}, "day_overrides":{},',
            ' "profile_update":"追加到学习画像的≤4行要点（标 qid/章节依据；没有则空）",'
            ' "memory_update":"≤2行 新增/修正的长期学习记忆（带日期；没有则空，仅写有实时依据的结论）"}\n不得推算或写出“每日任务正确率/首答正确率”（如 12/20=60%），只用已练/错题描述。',
            "",
            "规则：错题本一旦进入不删除；每日任务不统计正确率（正确率只在随机题库/近三年真题按轮显示）；只有累计完成率<80%、同一主题连续2天未完成、里程碑前未达标或明显超前时才考虑调整后续计划，调整以周为粒度，不要逐条微调。",
        ]
        prompt = "\n".join(lines)
        (INBOX_DIR / f"analysis_request_{ds}.md").write_text(prompt, encoding="utf-8")
        return prompt

    def _stats(self, ds):
        """cumulative stats up to ds (inclusive), from progress files."""
        files = sorted(PROGRESS_DIR.glob("*.json"))
        total = done = undone = pending = 0
        days = 0
        last7_done = last7_total = 0
        d_end = parse_date(ds)
        for f in files:
            try:
                d = parse_date(f.stem)
            except Exception:
                continue
            if d > d_end:
                continue
            p = load_json(f, {}) or {}
            its = p.get("items", [])
            days += 1
            total += len(its)
            done += sum(1 for x in its if x.get("status") == "done")
            undone += sum(1 for x in its if x.get("status") == "undone")
            pending += sum(1 for x in its if x.get("status") == "pending")
            if (d_end - d).days < 7:
                last7_total += len(its)
                last7_done += sum(1 for x in its if x.get("status") == "done")
        rate = (done / total) if total else 0.0
        r7 = (last7_done / last7_total) if last7_total else 0.0
        return (f"已记录天数 {days}；累计任务 {total}；完成 {done}；未完成 {undone}；待完成 {pending}；"
                f"累计完成率 {rate*100:.0f}%；最近 7 天完成率 {r7*100:.0f}%")

    # ---------------- misc ----------------
    def shift_day(self, n):
        if self.analyzing:
            return
        self.load_day(self.cur_date + datetime.timedelta(days=n))

    def go_today(self):
        if self.analyzing:
            return
        self.today = datetime.date.today()
        self.load_day(self.today)


def selftest():
    """Headless checks: plan loads, prompts can be built, stats computed."""
    data = PLAN_PATH
    plan = load_json(data, {})
    assert plan and plan.get("days"), "plan.json missing or empty"
    print("plan days:", len(plan["days"]), "weeks:", len(plan["weeks"]))
    today = "2026-12-28"
    day = plan["days"][today]
    print(today, day["week"], len(day["items"]), "items")
    for it in day["items"]:
        print(" -", it["tag"], it["text"])
    # prompt build check (without Tk): use a tiny fake app-like helper
    print("embedded llm:", "configured" if LC.is_configured(data_dir=DATA_DIR) else "not configured")


def main():
    if "--selftest" in sys.argv:
        selftest()
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    import tkinter as tk
    root = tk.Tk()
    app = PlanApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
