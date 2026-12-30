# -*- coding: utf-8 -*-
"""在原书阅读 PDF 上以批注（高亮 + 便签）形式加 AI 批注与真题简介/解释。
不重做页面，仅 add_highlight_annot / add_text_annot。
"""
import os, re, json
from pathlib import Path
import pymupdf

APP_DATA = Path(__file__).resolve().parent / "data"
BOX_DIR = APP_DATA / "ocr_boxes"
_CHAPTER_META = None
_QBANK = None
_NOTES = None


def all_notes():
    global _NOTES
    if _NOTES is None:
        try:
            _NOTES = json.load(open(APP_DATA / "reading_notes.json", encoding="utf-8"))
        except Exception:
            _NOTES = {}
    return _NOTES


def notes_for(unit_key):
    return all_notes().get(unit_key, {}) or {}


def qbank():
    global _QBANK
    if _QBANK is None:
        try:
            _QBANK = json.load(open(APP_DATA / "question_bank.json", encoding="utf-8"))["records"]
        except Exception:
            _QBANK = []
    return _QBANK


def chapter_meta():
    global _CHAPTER_META
    if _CHAPTER_META is None:
        try:
            _CHAPTER_META = json.load(open(APP_DATA / "chapter_meta.json", encoding="utf-8"))
        except Exception:
            _CHAPTER_META = {}
    return _CHAPTER_META


def load_boxes(book, pg):
    for base in (BOX_DIR / book,):
        if base is None:
            continue
        p = base / f"p{pg:04d}.json"
        if p.exists():
            try:
                return json.load(open(p, encoding="utf-8"))
            except Exception:
                return None
    return None


def clean_label(label):
    s = (label or "").replace("精读：", "").strip()
    s = re.sub(r"[（(][^（）()]{0,70}?[pP]\s*\d+[^（）()]{0,70}?[）)]", "", s)
    s = re.sub(r"\s*[pP]\s*\d+(?:\s*[–\-—~]\s*[pP]?\s*\d+)?.*$", "", s).strip("；; 、")
    return s[:70]


def segment_note(book, label):
    lb = clean_label(label)
    if not lb:
        lb = "本段"
    if book == "01":
        m = re.search(r"第\s*(\d+)\s*章", lb)
        if m:
            meta = chapter_meta().get(m.group(1), {})
            if meta:
                base = (f"精读批注｜第{m.group(1)}章 {meta.get('title','')}：选择约 {meta.get('score','')} 分；"
                        f"{meta.get('case','')}。本段「{lb}」。")
                key = str(meta.get("key", "") or "")
                if key:
                    base += " 本章必背：" + key[:110] + ("…" if len(key) > 110 else "")
                return base
        if "附录" in lb:
            return f"AI 批注｜{lb}：附录为必背/速查内容，先过一遍，做题时随时回查。"
        return f"AI 批注｜{lb}：先看标题与图表，划 3 个考点，读完做当天 20 题。"
    if book == "02":
        return f"AI 批注｜计算与案例：本段「{lb}」。先记公式/画图步骤，再做当天 20 题；错题回看 01 书。"
    if book == "03":
        return f"AI 批注｜论文写作：本段「{lb}」。记结构、子题写法与过渡句，不背全文；写时套自己的项目。"
    if book == "04":
        return f"AI 批注｜04 书练习：本段「{lb}」。做完立即看答案与解析，错题进错题本。"
    return f"AI 批注｜{lb}"


def line_note(book, text, label, page=None):
    s = text.strip()
    if not s:
        return None
    m = re.match(r"^试题\s*(\d+)\s*[-—–－一]\s*(.*)$", s)
    if m and ("真题" in s or re.search(r"20\d{2}", s)):
        src = re.sub(r"[【】]", "", m.group(2)).strip(" -－—")
        src = src[:44]
        lb = clean_label(label)[:28]
        if book == "04" and page is not None:
            try:
                num = int(m.group(1))
                q = next((x for x in qbank() if x.get("page") == page and x.get("no") == num), None)
                if q:
                    sf = re.sub(r"^试题\s*\d+\s*[-—–－一]\s*【[^】]*】", "", q.get("text", "")).strip()
                    stem = re.split(r"(?=[A-D][\.．、])", sf)[0].strip()
                    stem = re.sub(r"[\s。；;]+$", "", stem)
                    if len(stem) > 40:
                        stem = stem[:40] + "…"
                    ans = q.get("answer") or ("多空题见解析" if q.get("multi") else "见解析")
                    return f"真题批注｜{q.get('source','')}｜第{q.get('chapter',0)}章 p{page} 第{num}题｜答案 {ans}。题干：{stem}。解析见本页下文。"
            except Exception:
                pass
        return f"真题批注｜试题{m.group(1)}（{src}）。本段「{lb}」；先独立做，再看下方答案/解析，错题回看 01 书对应页。"
    # 03 书/02 书的历年真题标题：只认「年…真题」标题、编号标题或“历年真题”小节标题
    if (re.match(r"^20\d{2}年.{0,8}真题", s) or re.match(r"^\d+[.．、]\s*20\d{2}年", s)
            or re.match(r"^[一二三四五六七八九十]+[、.]\s*.*真题", s) or s.startswith("历年真题")):
        return f"真题批注｜{s[:46]}。这是历年真题出现处：先按考试要求独立作答，再对照解析与子题清单。"
    return None


def _add(page, rect, note, color=(1.0, 0.86, 0.1), sticky=True, pt=None):
    if not note:
        return
    try:
        if rect is not None:
            try:
                hl = page.add_highlight_annot(rect)
                hl.set_colors(stroke=color)
                hl.set_info(title="AI 批注", content=note)
                hl.update()
            except Exception:
                pass
            if not sticky:
                return
            x = min(page.rect.width - 18, rect.x1 + 3)
            y = max(12, rect.y0 - 1)
        else:
            x, y = (pt if pt else (page.rect.width - 24, 22))
        an = page.add_text_annot(pymupdf.Point(x, y), note, icon="Comment")
        an.set_info(title="AI 批注")
        an.set_colors(stroke=color)
        an.update()
    except Exception:
        pass


def add_point_note(page, rect, note, label="考点"):
    """内容段级批注：高亮具体字段/句子 + 行尾便签（鼠标悬停显示、点击展开），不遮挡正文。"""
    if not note:
        return
    _add(page, rect, note, color=(1.0, 0.84, 0.12), sticky=True)


def annotate_page(page, book, pg, label, is_segment_start):
    """给一整页加批注。页码 pg 为原书页码；page 为生成 PDF 中的页对象。"""
    boxes = load_boxes(book, pg)
    if not boxes:
        return
    try:
        sx = page.rect.width / boxes["w"]; sy = page.rect.height / boxes["h"]
    except Exception:
        return
    lines = boxes.get("lines", [])
    kaoqing_page = book == "01" and any("考情分析" in (x.get("text", "")) for x in lines)
    seen_rows = set()
    for l in lines:
        txt = l.get("text", "").strip()
        if not txt:
            continue
        # 01 书章首考情表：按同一 y 行聚合「年份｜选择｜案例｜论文」并高亮整行
        if kaoqing_page and re.match(r"^20\d{2}年\d{1,2}月", txt):
            row_key = round(l["y0"] / 12)
            if row_key in seen_rows:
                continue
            seen_rows.add(row_key)
            same = [x for x in lines if abs(x["y0"] - l["y0"]) <= 10]
            row_txt = " ｜ ".join(x["text"].strip() for x in sorted(same, key=lambda z: z["x0"]))
            r = pymupdf.Rect(min(x["x0"] for x in same) * sx, min(x["y0"] for x in same) * sy,
                             max(x["x1"] for x in same) * sx, max(x["y1"] for x in same) * sy)
            _add(page, r, f"考情批注｜{row_txt[:80]}。该年本章考情行：按选择/案例/论文分值与题型投入时间。", sticky=False)
            continue
        nt = line_note(book, txt, label, pg)
        if not nt:
            continue
        r = pymupdf.Rect(l["x0"] * sx, l["y0"] * sy, l["x1"] * sx, l["y1"] * sy)
        _add(page, r, nt, sticky=not nt.startswith("考情批注"))
