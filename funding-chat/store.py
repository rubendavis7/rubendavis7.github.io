"""Saved conversations (one SQLite file)."""
import sqlite3
import threading
import time
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations(
  id TEXT PRIMARY KEY, visitor TEXT NOT NULL, title TEXT NOT NULL,
  created REAL NOT NULL, updated REAL NOT NULL, hidden INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  conversation TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  role TEXT NOT NULL, text TEXT NOT NULL, source TEXT NOT NULL, created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS by_visitor ON conversations(visitor, updated);
CREATE INDEX IF NOT EXISTS by_conversation ON messages(conversation, id);
CREATE INDEX IF NOT EXISTS by_time ON messages(created);
CREATE TABLE IF NOT EXISTS ai_calls(created REAL NOT NULL);
"""


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    def _all(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def _write(self, sql, args=()):
        with self.lock, self.db:
            return self.db.execute(sql, args).rowcount

    # visitors
    def create(self, visitor, first_message):
        cid, now = uuid.uuid4().hex, time.time()
        title = " ".join(first_message.split())
        title = title if len(title) <= 48 else title[:47].rstrip() + "…"
        self._write("INSERT INTO conversations VALUES(?,?,?,?,?,0)", (cid, visitor, title, now, now))
        return cid

    def owned(self, cid, visitor):
        rows = self._all("SELECT * FROM conversations WHERE id=? AND visitor=? AND hidden=0", (cid, visitor))
        return rows[0] if rows else None

    def list_for(self, visitor):
        return self._all("SELECT id,title,updated FROM conversations WHERE visitor=? AND hidden=0 "
                         "ORDER BY updated DESC LIMIT 200", (visitor,))

    def hide(self, cid, visitor):
        return self._write("UPDATE conversations SET hidden=1 WHERE id=? AND visitor=?", (cid, visitor))

    # messages
    def add(self, cid, role, text, source):
        now = time.time()
        with self.lock, self.db:
            self.db.execute("INSERT INTO messages(conversation,role,text,source,created) VALUES(?,?,?,?,?)",
                            (cid, role, text, source, now))
            self.db.execute("UPDATE conversations SET updated=? WHERE id=?", (now, cid))

    def messages(self, cid):
        return self._all("SELECT role,text,source,created FROM messages WHERE conversation=? ORDER BY id", (cid,))

    # limits
    def asked_by(self, visitor, since):
        return self._all("SELECT COUNT(*) n FROM messages m JOIN conversations c ON c.id=m.conversation "
                         "WHERE c.visitor=? AND m.role='user' AND m.created>?", (visitor, since))[0]["n"]

    def count_ai_call(self):
        self._write("INSERT INTO ai_calls VALUES(?)", (time.time(),))

    def ai_calls(self, since):
        return self._all("SELECT COUNT(*) n FROM ai_calls WHERE created>?", (since,))[0]["n"]

    # owner
    def search(self, text="", limit=200, offset=0):
        like = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        return self._all(
            "SELECT c.id,c.title,c.created,c.updated,c.hidden,substr(c.visitor,1,8) visitor,"
            "(SELECT COUNT(*) FROM messages m WHERE m.conversation=c.id) count FROM conversations c "
            "WHERE EXISTS(SELECT 1 FROM messages m WHERE m.conversation=c.id AND m.text LIKE ? ESCAPE '\\') "
            "ORDER BY c.updated DESC LIMIT ? OFFSET ?", (like, limit, offset))

    def export(self):
        return self._all("SELECT c.id conversation,substr(c.visitor,1,8) visitor,m.created,m.role,m.source,m.text "
                         "FROM messages m JOIN conversations c ON c.id=m.conversation ORDER BY c.created,m.id")

    def erase(self, cid):
        return self._write("DELETE FROM conversations WHERE id=?", (cid,))
