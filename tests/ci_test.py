# -*- coding: utf-8 -*-
"""CI 核心测试：不依赖 Tk / PyMuPDF / 网络；在 GitHub Actions 里跑。"""
import os, sys, json, tempfile, shutil, py_compile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
APP = BASE / "app"
sys.path.insert(0, str(APP))
passed = []
def ck(name, cond, detail=""):
    if not cond:
        raise AssertionError(f"FAIL {name}: {detail}")
    passed.append(name)
    print("PASS", name, detail)

# 1 compile all app files
for f in sorted(APP.glob("*.py")):
    py_compile.compile(str(f), doraise=True)
ck("compile app", True, f"{len(list(APP.glob('*.py')))} files")

import ota, practice_logic as PL, practice_store as PS

# 2 version compare
ck("version_key", ota.version_key("2026.12.30.6") < ota.version_key("2026.12.30.7") < ota.version_key("2026.12.31.1"))
ck("version_key append", ota.version_key("2026.12.30.6") < ota.version_key("2026.12.30.6.2"))

# 3 scope: only substantive section chapters count; chapter-intro only excluded; page ranges parsed
day = {"items": [
    {"tag": "精读", "text": "精读：01 书 第6章 6.4 价值驱动 p114；01 书 第7章 7.1 立项 p127；01 书 第8章 章首：学习建议 p130"},
    {"tag": "刷题", "text": "刷题：04 书 第6章 p161–188 做 6 题；第7章 p189–202 做 6 题；第8章 p203–227 做 6 题"},
]}
ch, sc, pr = PL.plan_scope(day)
ck("scope chapters", ch == [6, 7], str(ch))
ck("scope pages", pr == [(161, 188), (189, 202), (203, 227)], str(pr))
day2 = {"items": [{"tag": "精读", "text": "精读：01 书 第6章 章首：学习建议 p104"}, {"tag": "刷题", "text": "刷题：04 书 第8章 p203–227 做 6 题"}]}
ck("intro-only excluded", PL.plan_scope(day2)[0] == [8], str(PL.plan_scope(day2)))

# 4 practice_store: redo must not change first_correct / ever_wrong / today wrong
tmp = Path(tempfile.mkdtemp(prefix="ota_ci_"))
try:
    for m in PS.MODES: PS.connect(tmp, m).close()
    ck("custom mode", "custom" in PS.MODES and (tmp / "practice_custom.db").exists(), str(PS.MODES))
    PS.record(tmp, "daily", "2026-12-30", "Q1", "B", False, "set")
    st1 = PS.stats(tmp, "daily")
    w1 = PS.today_wrong_ids(tmp, "2026-12-30")
    PS.record(tmp, "daily", "2026-12-30", "Q1", "A", True, "redo", redo=True)
    st2 = PS.stats(tmp, "daily")
    ck("redo no first-correct change", st2["first_correct"] == st1["first_correct"] == 0, str(st2))
    ck("redo keeps wrongbook", st2["wrong"] == st1["wrong"] == 1, str(st2))
    ck("redo attempt counted", st2["attempts"] == 2, str(st2))
    # redo wrong does not add today wrong again
    PS.record(tmp, "daily", "2026-12-30", "Q2", "A", True, "set")
    PS.record(tmp, "daily", "2026-12-30", "Q2", "A", False, "redo", redo=True)
    ck("redo wrong not in today wrong", "Q2" not in PS.today_wrong_ids(tmp, "2026-12-30"), str(PS.today_wrong_ids(tmp, "2026-12-30")))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# 5 memory freshness: state supersede + recent active + profile recent
try:
    from memory_store import MemoryStore, profile_recent, build_learning_context
    mt = Path(tempfile.mkdtemp(prefix="ota_ci_mem_"))
    ms = MemoryStore(mt)
    ms.add("analysis", "old Q0603 weak", "x", "daily", date_key="2026-11-01")
    ms.add_state("state-old", "2026-12-30", "daily")
    ms.add_state("state-new", "2026-12-31", "daily")
    ck("state supersede", ms.current_state() == "state-new", ms.current_state())
    ck("old memory not active", all("old Q0603" not in str(r) for r in ms.recent_active(since_date="2026-12-17")))
    prof = mt / "profile.md"; prof.write_text("# 学习画像\n- 2026-11-01（旧）：旧结论\n- 2026-12-30（新）：新结论\n", encoding="utf-8")
    ptxt = profile_recent(prof, "2026-12-31", days=14)
    ck("profile recent filter", "新结论" in ptxt and "旧结论" not in ptxt, ptxt.replace("\n", "|"))
    ctx = build_learning_context(ms, prof, "2026-12-31")
    ck("learning context state", "state-new" in ctx and "旧结论" not in ctx)
finally:
    try: shutil.rmtree(mt, ignore_errors=True)
    except Exception: pass

# 6 manifest sanity from repo files
ver = (APP / "VERSION").read_text(encoding="utf-8").strip()
cver = (BASE / "CONTENT_VERSION").read_text(encoding="utf-8").strip() if (BASE / "CONTENT_VERSION").exists() else ""
ck("app/content versions", bool(ver) and bool(cver), f"app={ver} content={cver}")
# today's QA must be included in learning context
try:
    from memory_store import today_qa_context
    qt = Path(tempfile.mkdtemp(prefix="ota_ci_qa_"))
    (qt / "tutor").mkdir(); (qt / "profile").mkdir()
    (qt / "profile" / "learning_profile.md").write_text("- 2027-01-02（分析）：x\n", encoding="utf-8")
    with open(qt / "tutor" / "qalog.jsonl", "w", encoding="utf-8") as f:
        f.write('{"ts":"2027-01-01T10:00:00+08:00","question":"oldq","answer":"olda"}\n')
        f.write('{"ts":"2027-01-02T09:00:00+08:00","question":"todayq","answer":"todaya"}\n')
    qctx = today_qa_context(qt, "2027-01-02")
    ms2 = MemoryStore(qt)
    cctx = build_learning_context(ms2, qt / "profile" / "learning_profile.md", "2027-01-02")
    ck("today qa context", "todayq" in qctx and "oldq" not in qctx and "todayq" in cctx, qctx[:40])
    shutil.rmtree(qt, ignore_errors=True)
except Exception as e:
    raise

cl = BASE / "CHANGELOG.md"
ck("changelog exists & current version", cl.exists() and ver in cl.read_text(encoding="utf-8", errors="ignore"), str(cl))
print("ALL", len(passed), "PASS")
