# -*- coding: utf-8 -*-
"""从内容单元日期的任务生成今日题目 id 列表；加题与每日题共用同一范围解析。"""
import json, re
from pathlib import Path


def load_qb(data_dir):
    try:
        return json.load(open(Path(data_dir) / "question_bank.json", encoding="utf-8"))["records"]
    except Exception:
        return []


def plan_scope(day):
    """返回 (实质章节列表, 具体小节行, 04书页码范围)。
    规则：精读中只有 "第N章 X.Y 标题" 的章节算新学章节；仅 "章首/考情/概要" 不算。
    无精读实质章节时，章节可取自刷题/专项里的“第N章”；04 页码从刷题类任务解析。"""
    items = day.get("items", [])
    read_txt = "；".join(it.get("text", "") for it in items if it.get("tag") == "精读")
    chapters = set()
    scope_lines = []
    for part in re.split(r"[；;]", read_txt):
        mm = re.search(r"第\s*(\d+)\s*章", part)
        if not mm:
            continue
        ch = int(mm.group(1))
        has_sec = bool(re.search(r"(?<!\d)\d+\.\d+", part))
        if not has_sec:
            continue
        chapters.add(ch)
        scope_lines.append(part.strip())
    page_ranges = []
    for it in items:
        if it.get("tag") not in ("刷题", "练习", "专项", "摸底"):
            continue
        cur_book = None
        for clause in re.split(r"[；;]", it.get("text", "")):
            books = re.findall(r"0[1-5]\s*书", clause)
            if books:
                cur_book = books[-1].replace(" ", "")
            if cur_book != "04书":
                continue
            for ma, mb in re.findall(r"p\s*(\d+)(?:\s*[–\-—~]\s*p?\s*(\d+))?", clause):
                a0 = int(ma); b0 = int(mb) if mb else a0
                page_ranges.append((a0, b0))
    if not chapters:
        for it in items:
            if it.get("tag") in ("刷题", "练习", "专项", "摸底"):
                for mm in re.findall(r"第\s*(\d+)\s*章", it.get("text", "")):
                    chapters.add(int(mm))
    return sorted(chapters), scope_lines, page_ranges


def _gradable(q):
    return (not q.get("multi")) and bool(q.get("answer"))


def today_qids(data_dir, unit_date):
    data_dir = Path(data_dir)
    qb = load_qb(data_dir)
    plan = json.load(open(data_dir / "plan.json", encoding="utf-8"))
    day = plan.get("days", {}).get(unit_date)
    if not day:
        return []
    chapters_s, _scope, page_ranges = plan_scope(day)
    # 刷题文本中列出的章节
    raw_texts = [it.get("text", "") for it in day.get("items", []) if it.get("tag") in ("刷题", "练习", "专项", "摸底")]
    clauses = []
    for tx in raw_texts:
        cur_book = None
        for part in re.split(r"[；;]", tx):
            books = re.findall(r"0[1-5]\s*书", part)
            if books:
                cur_book = books[-1].replace(" ", "")
            if cur_book == "04书":
                clauses.append(part)
    texts = "；".join(clauses)
    chapters_b = set()
    for a, b in re.findall(r"第\s*(\d+)\s*[–\-—~]\s*(\d+)\s*章", texts):
        chapters_b.update(range(int(a), int(b) + 1))
    chapters_b.update(int(m) for m in re.findall(r"第\s*(\d+)\s*章", texts))
    chapters_b = {c for c in chapters_b if 1 <= c <= 26}
    if chapters_s:
        chapters = sorted(set(chapters_s) & chapters_b) or sorted(chapters_s)
    else:
        chapters = sorted(chapters_b)
    if not chapters and not page_ranges:
        return []
    sel, seen = [], set()

    def add(q):
        if q["id"] not in seen:
            seen.add(q["id"]); sel.append(q["id"])

    def in_pages(q):
        return (not page_ranges) or any(a <= int(q.get("page") or 0) <= b for a, b in page_ranges)

    def year_of(q):
        m = re.search(r"(20\d{2})年", q.get("source", ""))
        return int(m.group(1)) if m else 0

    if chapters:
        per = max(1, 20 // max(1, len(chapters)))
        for ch in chapters:
            c = [q for q in qb if q.get("chapter") == ch and _gradable(q) and in_pages(q)]
            if not c:
                continue
            zt = [q for q in c if year_of(q) > 0 and "自编" not in q.get("source", "")]
            zt.sort(key=lambda q: (-year_of(q), q["page"]))
            chosen = zt[:per]
            if len(chosen) < per:
                rest = [q for q in c if q not in chosen]
                rest.sort(key=lambda q: (q["page"], q["id"]))
                chosen += rest[:per - len(chosen)]
            for q in chosen:
                add(q)
        return sel[:20]
    if page_ranges:
        for q in qb:
            if _gradable(q) and in_pages(q):
                add(q)
                if len(sel) >= 20:
                    break
    return sel


def recent_qids(qb):
    return [q["id"] for q in qb if any(y in q.get("source", "") for y in ("2024年", "2025年", "2026年"))]
