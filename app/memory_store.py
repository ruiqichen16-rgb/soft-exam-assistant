# -*- coding: utf-8 -*-
"""内嵌记忆系统：SQLite 长期记忆 + 关键词检索 + 会话消息 + 画像文件。
参考 Mem0/Hindsight 的做法（结构化事实 + 检索召回 + 会话记忆），完全离线、零依赖。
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
            source TEXT, created_at TEXT)""")
        con.execute("""CREATE TABLE IF NOT EXISTS messages(
            id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT, ts TEXT, role TEXT, content TEXT)""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_mem_kind ON memories(kind)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_msg_session ON messages(session)")
        con.commit(); con.close()

    def add(self, kind, content, tags="", source=""):
        content = str(content or "").strip()
        if not content:
            return None
        con = sqlite3.connect(str(self.db))
        cur = con.execute("INSERT INTO memories(kind,content,tags,source,created_at) VALUES(?,?,?,?,?)",
                          (kind, content, tags, source, now_iso()))
        rid = cur.lastrowid
        con.commit(); con.close()
        return rid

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

    def recent(self, kind=None, limit=8):
        con = sqlite3.connect(str(self.db))
        if kind:
            rows = con.execute("SELECT id,kind,content,tags,created_at FROM memories WHERE kind=? ORDER BY id DESC LIMIT ?",
                               (kind, limit)).fetchall()
        else:
            rows = con.execute("SELECT id,kind,content,tags,created_at FROM memories ORDER BY id DESC LIMIT ?",
                               (limit,)).fetchall()
        con.close()
        return rows

    def search(self, query, limit=6, kinds=None):
        """中文友好的关键词检索：按二元组/词命中计分（不依赖分词与网络）。"""
        q = str(query or "").strip()
        con = sqlite3.connect(str(self.db))
        sql = "SELECT id,kind,content,tags,created_at FROM memories"
        args = []
        if kinds:
            sql += " WHERE kind IN (" + ",".join("?" * len(kinds)) + ")"
            args += list(kinds)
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
        return "\n".join(f"- [{r[1]}] {r[2][:240]}" for r in rows)

    def count(self):
        con = sqlite3.connect(str(self.db))
        n = con.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        con.close()
        return n
