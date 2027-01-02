# -*- coding: utf-8 -*-
"""内嵌记忆系统：SQLite 长期记忆 + 关键词检索 + 会话消息 + 学习状态 + 画像文件。
设计要点（防过时/防幻觉）：
- memories 有 status（active/superseded）与 date_key；检索默认只用 active。
- study_state 为单例当前状态：每次新分析/复盘调用 add_state 会把旧的 study_state 标记 superseded。
- 历史事件（qa/review/analysis）保留日期，供检索时显式带日期引用。
"""
import sqlite3, re, datetime, json
from pathlib import Path


def now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


class MemoryStore:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db = self.data_dir / "memory.db"
        self._init()

    def _init(self):
        con = sqlite3.connect(str(self.db))
        con.execute("""CREATE TABLE IF NOT EXISTS memories(
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, content TEXT, tags TEXT,
            source TEXT, created_at TEXT, updated_at TEXT,
            status TEXT DEFAULT 'active', date_key TEXT)""")
        # 兼容旧库：补列
        cols = {r[1] for r in con.execute("PRAGMA table_info(memories)").fetchall()}
        for col, decl in [("updated_at", "TEXT"), ("status", "TEXT DEFAULT 'active'"), ("date_key", "TEXT")]:
            if col not in cols:
                try:
                    con.execute(f"ALTER TABLE memories ADD COLUMN {col} {decl}")
                except Exception:
                    pass
        try:
            con.execute("UPDATE memories SET status='active' WHERE status IS NULL OR status=''")
            con.execute("UPDATE memories SET date_key=substr(created_at,1,10) WHERE (date_key IS NULL OR date_key='') AND created_at LIKE '20__-__-__%'")
        except Exception:
            pass
        con.execute("""CREATE TABLE IF NOT EXISTS messages(
            id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT, ts TEXT, role TEXT, content TEXT)""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_mem_kind ON memories(kind)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_msg_session ON messages(session)")
        con.commit(); con.close()

    def add(self, kind, content, tags="", source="", date_key=None):
        content = str(content or "").strip()
        if not content:
            return None
        con = sqlite3.connect(str(self.db))
        try:
            row = con.execute(
                "SELECT id FROM memories WHERE status='active' AND kind=? AND content=? AND source=? AND COALESCE(date_key,'')=COALESCE(?,'') LIMIT 1",
                (kind, content, source, date_key)).fetchone()
            if row:
                return row[0]
            now = now_iso()
            cur = con.execute(
                "INSERT INTO memories(kind,content,tags,source,created_at,updated_at,status,date_key) VALUES(?,?,?,?,?,?,?,?)",
                (kind, content, tags, source, now, now, "active", date_key))
            rid = cur.lastrowid
            con.commit()
            return rid
        finally:
            con.close()

    def add_state(self, content, date_key, source="analysis", tags="study_state"):
        """写入当前学习状态（唯一 active 的 study_state，旧状态自动 superseded）。"""
        content = str(content or "").strip()
        if not content:
            return None
        con = sqlite3.connect(str(self.db))
        try:
            now = now_iso()
            con.execute("UPDATE memories SET status='superseded', updated_at=? WHERE kind='study_state' AND status='active'", (now,))
            cur = con.execute(
                "INSERT INTO memories(kind,content,tags,source,created_at,updated_at,status,date_key) VALUES(?,?,?,?,?,?,?,?)",
                ("study_state", content, tags, source, now, now, "active", date_key))
            rid = cur.lastrowid
            con.commit()
            return rid
        finally:
            con.close()

    def current_state(self):
        """返回最新 active 学习状态文本（没有返回空串）。"""
        con = sqlite3.connect(str(self.db))
        try:
            row = con.execute(
                "SELECT content,date_key,created_at,id FROM memories WHERE kind='study_state' AND status='active' ORDER BY id DESC LIMIT 1").fetchone()
            return row[0] if row else ""
        finally:
            con.close()

    def supersede(self, rid):
        con = sqlite3.connect(str(self.db))
        try:
            con.execute("UPDATE memories SET status='superseded', updated_at=? WHERE id=?", (now_iso(), int(rid)))
            con.commit()
        finally:
            con.close()

    def add_message(self, session, role, content):
        con = sqlite3.connect(str(self.db))
        con.execute("INSERT INTO messages(session,ts,role,content) VALUES(?,?,?,?)",
                    (session, now_iso(), role, str(content)))
        con.commit(); con.close()

    def recent_messages(self, session, limit=8):
        con = sqlite3.connect(str(self.db))
        rows = con.execute("SELECT role,content,ts FROM messages WHERE session=? ORDER BY id DESC LIMIT ?",
                           (session, limit)).fetchall()[::-1]
        con.close()
        return rows

    def recent(self, kind=None, limit=8, active_only=True):
        con = sqlite3.connect(str(self.db))
        where = []
        args = []
        if kind:
            where.append("kind=?"); args.append(kind)
        if active_only:
            where.append("status='active'")
        sql = "SELECT id,kind,content,tags,created_at,date_key FROM memories"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ?"; args.append(limit)
        rows = con.execute(sql, args).fetchall()
        con.close()
        return rows

    def recent_active(self, since_date=None, limit=10, exclude_kinds=("study_state",)):
        """取最近 active 记忆（按日期/创建时间倒序），用于分析上下文。"""
        con = sqlite3.connect(str(self.db))
        try:
            sql = "SELECT id,kind,content,tags,source,created_at,date_key FROM memories WHERE status='active'"
            args = []
            if exclude_kinds:
                sql += " AND kind NOT IN (" + ",".join("?" * len(exclude_kinds)) + ")"
                args += list(exclude_kinds)
            if since_date:
                sql += " AND (COALESCE(date_key,'')>=? OR COALESCE(date_key,'')='')"
                args.append(since_date)
            sql += " ORDER BY COALESCE(date_key, substr(created_at,1,10)) DESC, id DESC LIMIT ?"
            args.append(limit)
            rows = con.execute(sql, args).fetchall()
            return rows
        finally:
            con.close()

    def search(self, query, limit=6, kinds=None, include_superseded=False):
        """中文友好的关键词检索：按二元组/词命中计分（不依赖分词与网络）。默认只召回 active。"""
        q = str(query or "").strip()
        con = sqlite3.connect(str(self.db))
        sql = "SELECT id,kind,content,tags,created_at,date_key FROM memories"
        where = []
        args = []
        if not include_superseded:
            where.append("status='active'")
        if kinds:
            where.append("kind IN (" + ",".join("?" * len(kinds)) + ")")
            args += list(kinds)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT 1000"
        rows = con.execute(sql, args).fetchall()
        con.close()
        if not q:
            return rows[:limit]
        terms = set()
        for m in re.findall(r"[\u4e00-\u9fff]{2,}", q):
            for i in range(len(m) - 1):
                terms.add(m[i:i + 2])
        for m in re.findall(r"[A-Za-z0-9]{2,}", q):
            terms.add(m.lower())
        if not terms:
            return rows[:limit]
        scored = []
        for r in rows:
            text = (str(r[2]) + " " + str(r[3])).lower()
            sc = sum(1 for t in terms if t in text)
            if sc:
                scored.append((sc, r[0], r))
        scored.sort(key=lambda x: (-x[0], -x[1]))
        return [x[2] for x in scored[:limit]]

    def context(self, query, kinds=None, limit=5):
        rows = self.search(query, limit=limit, kinds=kinds)
        out = []
        for r in rows:
            dt = r[5] if len(r) > 5 and r[5] else str(r[4])[:10]
            out.append(f"- [{r[1]}｜{dt}] {r[2][:240]}")
        return "\n".join(out)

    def count(self):
        con = sqlite3.connect(str(self.db))
        n = con.execute("SELECT COUNT(*) FROM memories WHERE status='active'").fetchone()[0]
        con.close()
        return n


def profile_recent(profile_path, today_str, days=14, max_chars=1400):
    """只保留学习画像里最近 days 天带日期的条目 + 短标题；旧日期条目过滤掉，避免过时画像影响判断。"""
    try:
        from pathlib import Path as _P
        import datetime as _dt
        lines = _P(profile_path).read_text(encoding="utf-8").splitlines()
        cutoff = _dt.date.fromisoformat(str(today_str)[:10]) - _dt.timedelta(days=days)
        keep = []
        dated = 0
        for ln in lines:
            m = re.search(r"(20\d{2}-\d{2}-\d{2})", ln)
            if m:
                try:
                    d = _dt.date.fromisoformat(m.group(1))
                    if d >= cutoff:
                        keep.append(ln); dated += 1
                except Exception:
                    pass
            elif ln.strip().startswith("#") and len(ln) <= 80:
                keep.append(ln)
        if dated == 0:
            return "\n".join(lines)[-max_chars:]
        return "\n".join(keep)[-max_chars:]
    except Exception:
        return ""


def build_learning_context(mem, profile_path, today_str, since_days=14, limit=8):
    """拼出分析/复盘用的学习记忆+画像上下文；带当前状态与日期边界，提示调用方以实时快照为准。"""
    try:
        import datetime as _dt
        cutoff = (_dt.date.fromisoformat(str(today_str)[:10]) - _dt.timedelta(days=since_days)).isoformat()
    except Exception:
        cutoff = None
    out = ["【学习记忆与画像（程序注入，带日期边界；只作历史线索，若与实时事实冲突以实时事实/实时打卡统计为准）】"]
    try:
        st = mem.current_state() if mem else ""
        out.append("■ 当前学习状态（study_state，程序维护的唯一当前状态，覆盖旧状态）：")
        out.append(st if st else "（暂无 study_state，首次分析后建立）")
    except Exception:
        out.append("（当前状态读取失败）")
    try:
        rows = mem.recent_active(since_date=cutoff, limit=limit) if mem else []
        out.append("■ 最近有效学习记忆（active，日期标注；带日期的旧记录只作历史参考）：")
        if rows:
            for r in rows:
                kind, content, tags, source, created, dk = r[1], r[2], r[3], r[4], r[5], r[6]
                dt = dk or str(created)[:10]
                out.append(f"- [{kind}｜{dt}] {str(content)[:260]}")
        else:
            out.append("（暂无）")
    except Exception:
        out.append("（记忆读取失败）")
    try:
        ptxt = profile_recent(profile_path, today_str, days=since_days)
        out.append(f"■ 学习画像近期动态（只取最近 {since_days} 天带日期条目）：")
        out.append(ptxt.strip() if ptxt.strip() else "（暂无近期画像动态）")
    except Exception:
        out.append("（画像读取失败）")
    try:
        from pathlib import Path as _P2
        _dd = _P2(profile_path).resolve().parent.parent
        out.append(today_qa_context(_dd, today_str))
    except Exception:
        out.append("【今日问答记录（问答模块）】\n（读取失败）")
    return "\n".join(out)


ANTI_HALLUCINATION_RULES = [
    "【防幻觉与防过时记忆规则（必须遵守）】",
    "1) 事实依据只取本请求中的实时打卡/实时统计/实时做题记录；禁止编造进度、分数、题号、日期或已完成事项。",
    "2) 记忆与画像只是历史线索且可能过时；与实时事实冲突时一律以实时事实为准，并在 profile_update 中纠正旧认识。",
    "3) 区分“事实（有日期/数字依据）”“推断（标明推断）”“待确认（没有依据就写待确认）”，不要用旧印象硬推现状。",
    "4) 不重复旧报告套话；只写本次数据能支持的结论；引用旧记忆必须带日期。",
]


def today_qa_context(data_dir, date_str, max_items=8, max_chars=3200):
    """取今日问答模块记录（qalog.jsonl；缺失时回退 memory.db 的 qa），用于分析/复盘必须结合今日问答。"""
    import json, sqlite3
    from pathlib import Path as _P
    data_dir = _P(data_dir)
    date_str = str(date_str)[:10]
    items = []
    try:
        qp = data_dir / "tutor" / "qalog.jsonl"
        if qp.exists():
            for ln in qp.read_text(encoding="utf-8", errors="ignore").splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    j = json.loads(ln)
                except Exception:
                    continue
                if str(j.get("ts") or "")[:10] != date_str:
                    continue
                q = str(j.get("question") or "").strip()
                a = str(j.get("answer") or "").strip()
                if q or a:
                    items.append((q, a))
    except Exception:
        pass
    if not items:
        try:
            db = data_dir / "memory.db"
            if db.exists():
                con = sqlite3.connect(str(db))
                rows = con.execute(
                    "SELECT content,created_at FROM memories WHERE kind='qa' AND (date_key=? OR substr(created_at,1,10)=?) ORDER BY id DESC LIMIT ?",
                    (date_str, date_str, max_items)).fetchall()
                con.close()
                for content, ts in rows[::-1]:
                    items.append(("", str(content)))
        except Exception:
            pass
    out = ["【今日问答记录（问答模块，实时事实；分析和复盘必须结合：把今天问过但还没懂的疑点与错题/打卡一起分析）】"]
    if not items:
        out.append("（今日暂无问答记录）")
        return "\n".join(out)
    items = items[-max_items:]
    total = 0
    for idx, (q, a) in enumerate(items, 1):
        q = q[:300].replace("\n", " ")
        a = a[:500].replace("\n", " ")
        line = f"{idx}. 问：{q or '（图片提问/未记录文字）'}\n   答：{a or '（无记录）'}"
        if total + len(line) > max_chars:
            out.append(f"{idx}. （后续问答过长已省略，完整见 data/tutor/qalog.jsonl）")
            break
        out.append(line); total += len(line)
    out.append("（处理要求：今日问答暴露的疑问/薄弱点是分析重点；不要编造未出现的问题，但问答里已讲清的内容不要重复啰嗦。）")
    return "\n".join(out)
