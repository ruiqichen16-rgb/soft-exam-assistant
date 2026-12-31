# -*- coding: utf-8 -*-
"""分板块做题数据库：daily / random / chapter / recent 各自独立 SQLite。
统计口径：首答正确率 = first_correct / seen（重做不改变首答与错题本）；错题本 = ever_wrong。
"""
import json, sqlite3, datetime
from pathlib import Path

MODES = ["daily", "random", "chapter", "recent", "custom"]
DBFILES = {"daily": "practice_daily.db", "random": "practice_random.db",
           "chapter": "practice_chapter.db", "recent": "practice_recent.db",
           "custom": "practice_custom.db"}


def now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def connect(data_dir, mode):
    assert mode in DBFILES
    con = sqlite3.connect(str(Path(data_dir) / DBFILES[mode]))
    con.execute("""CREATE TABLE IF NOT EXISTS seen(
        qid TEXT PRIMARY KEY, first_date TEXT, first_chosen TEXT, first_correct INTEGER,
        ever_wrong INTEGER DEFAULT 0, times INTEGER DEFAULT 1, last_date TEXT,
        last_correct INTEGER, last_chosen TEXT)""")
    con.execute("""CREATE TABLE IF NOT EXISTS attempts(
        id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, qid TEXT, chosen TEXT,
        correct INTEGER, ts TEXT, set_id TEXT)""")
    if mode == "daily":
        con.execute("""CREATE TABLE IF NOT EXISTS daily_sets(
            date TEXT PRIMARY KEY, unit_date TEXT, qids_json TEXT, extra_json TEXT, updated_at TEXT)""")
        con.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
    con.commit()
    return con


def record(data_dir, mode, date, qid, chosen, correct, set_id="", redo=False):
    """redo=True 时只记录一次重做尝试：不动首答 first_correct / 错题本 ever_wrong /
    今日错题（attempt 用 REDO| 前缀标记，由 today_wrong_ids / wrong_details 排除）。"""
    con = connect(data_dir, mode)
    ts = now_iso()
    row = con.execute("SELECT times, ever_wrong FROM seen WHERE qid=?", (qid,)).fetchone()
    c = 1 if correct else 0
    if row is None:
        # 没有首答记录的极罕见情况：按普通首答处理
        con.execute("INSERT INTO seen(qid,first_date,first_chosen,first_correct,ever_wrong,times,last_date,last_correct,last_chosen) VALUES(?,?,?,?,?,?,?,?,?)",
                    (qid, date, chosen, c, 0 if c else 1, 1, date, c, chosen))
        redo = False
    elif redo:
        con.execute("UPDATE seen SET times=times+1, last_date=?, last_correct=?, last_chosen=? WHERE qid=?",
                    (date, c, chosen, qid))
    else:
        con.execute("UPDATE seen SET times=times+1, last_date=?, last_correct=?, last_chosen=?, ever_wrong=MAX(ever_wrong, ?) WHERE qid=?",
                    (date, c, chosen, 0 if c else 1, qid))
    if redo:
        set_id = "REDO|" + str(set_id or "")
    con.execute("INSERT INTO attempts(date,qid,chosen,correct,ts,set_id) VALUES(?,?,?,?,?,?)",
                (date, qid, chosen, c, ts, set_id))
    con.commit(); con.close()


def stats(data_dir, mode):
    con = connect(data_dir, mode)
    seen, fc, wrong = con.execute("SELECT COUNT(*), COALESCE(SUM(first_correct),0), COALESCE(SUM(ever_wrong),0) FROM seen").fetchone()
    att, attc = con.execute("SELECT COUNT(*), COALESCE(SUM(correct),0) FROM attempts").fetchone()
    con.close()
    return {"seen": seen, "first_correct": fc, "accuracy": (fc / seen if seen else None),
            "wrong": wrong, "attempts": att, "attempt_accuracy": (attc / att if att else None)}


def wrong_ids(data_dir, mode):
    con = connect(data_dir, mode)
    rows = con.execute("SELECT qid FROM seen WHERE ever_wrong=1 ORDER BY first_date, qid").fetchall()
    con.close()
    return [r[0] for r in rows]


def today_wrong_ids(data_dir, date, mode="daily"):
    con = connect(data_dir, mode)
    rows = con.execute("SELECT DISTINCT qid FROM attempts WHERE date=? AND correct=0 AND (set_id IS NULL OR set_id NOT LIKE 'REDO|%') ORDER BY id", (date,)).fetchall()
    con.close()
    return [r[0] for r in rows]


def wrong_details(data_dir, mode="daily", date=None):
    """返回错题列表：[{qid, first_date, first_chosen, first_correct, ever_wrong, times, last_correct}]"""
    con = connect(data_dir, mode)
    if date:
        rows = con.execute("""SELECT s.qid, s.first_date, s.first_chosen, s.first_correct, s.ever_wrong, s.times, s.last_correct
                              FROM seen s WHERE s.qid IN (SELECT DISTINCT qid FROM attempts WHERE date=? AND correct=0 AND (set_id IS NULL OR set_id NOT LIKE 'REDO|%'))
                              ORDER BY s.first_date, s.qid""", (date,)).fetchall()
    else:
        rows = con.execute("SELECT qid, first_date, first_chosen, first_correct, ever_wrong, times, last_correct FROM seen WHERE ever_wrong=1 ORDER BY first_date, qid").fetchall()
    con.close()
    keys = ["qid", "first_date", "first_chosen", "first_correct", "ever_wrong", "times", "last_correct"]
    return [dict(zip(keys, r)) for r in rows]


def attempts_on(data_dir, mode, date):
    con = connect(data_dir, mode)
    n, c = con.execute("SELECT COUNT(*), COALESCE(SUM(correct),0) FROM attempts WHERE date=?", (date,)).fetchone()
    con.close()
    return n, c


def _default_set(data_dir, date, unit_date, qids):
    con = connect(data_dir, "daily")
    row = con.execute("SELECT qids_json, extra_json FROM daily_sets WHERE date=?", (date,)).fetchone()
    if row is None:
        con.execute("INSERT INTO daily_sets(date,unit_date,qids_json,extra_json,updated_at) VALUES(?,?,?,?,?)",
                    (date, unit_date, json.dumps(list(qids), ensure_ascii=False), "[]", now_iso()))
        con.commit()
        row = (json.dumps(list(qids), ensure_ascii=False), "[]")
    con.close()
    base = json.loads(row[0] or "[]"); extra = json.loads(row[1] or "[]")
    return base, extra


def get_daily_set(data_dir, date, unit_date, base_default):
    base, extra = _default_set(data_dir, date, unit_date, base_default)
    return base, extra


def add_daily_extra(data_dir, date, unit_date, base_default, qids):
    base, extra = _default_set(data_dir, date, unit_date, base_default)
    for q in qids:
        if q not in base and q not in extra:
            extra.append(q)
    con = connect(data_dir, "daily")
    con.execute("UPDATE daily_sets SET extra_json=?, updated_at=? WHERE date=?",
                (json.dumps(extra, ensure_ascii=False), now_iso(), date))
    con.commit(); con.close()
    return base, extra


def migrate_legacy(data_dir, today_ds, unit_date, base_daily_qids):
    """把旧 practice_history.json 迁移进 daily/random 两个独立库（只执行一次）。
    旧数据无首答记录：以 tries==1 且 last_correct 推断首答正确；tries>1 视为首答错（错题保留）。
    """
    data_dir = Path(data_dir)
    con = connect(data_dir, "daily")
    try:
        done = con.execute("SELECT value FROM meta WHERE key='legacy_migrated'").fetchone()
    except Exception:
        done = None
    con.close()
    if done:
        return False
    hpath = data_dir / "practice_history.json"
    if not hpath.exists():
        con = connect(data_dir, "daily"); con.execute("INSERT OR REPLACE INTO meta VALUES('legacy_migrated','1')"); con.commit(); con.close()
        _default_set(data_dir, today_ds, unit_date, base_daily_qids)
        return False
    try:
        h = json.load(open(hpath, encoding="utf-8"))
    except Exception:
        h = {}
    ds = set(base_daily_qids)
    for qid, v in h.items():
        mode = "daily" if qid in ds else "random"
        tries = int(v.get("tries", 1) or 1)
        last_c = bool(v.get("last_correct"))
        first_c = bool(tries == 1 and last_c)
        d = str(v.get("last_date") or today_ds)[:10]
        chosen = str(v.get("chosen") or "")
        con = connect(data_dir, mode)
        con.execute("INSERT OR REPLACE INTO seen(qid,first_date,first_chosen,first_correct,ever_wrong,times,last_date,last_correct,last_chosen) VALUES(?,?,?,?,?,?,?,?,?)",
                    (qid, d, chosen, 1 if first_c else 0, 0 if first_c else 1, tries, d, 1 if last_c else 0, chosen))
        con.execute("INSERT INTO attempts(date,qid,chosen,correct,ts,set_id) VALUES(?,?,?,?,?,?)",
                    (d, qid, chosen, 1 if first_c else 0, v.get("last_date") or now_iso(), "legacy"))
        con.commit(); con.close()
    _default_set(data_dir, today_ds, unit_date, base_daily_qids)
    con = connect(data_dir, "daily")
    con.execute("INSERT OR REPLACE INTO meta VALUES('legacy_migrated','1')")
    con.commit(); con.close()
    return True
