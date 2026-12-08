"""SQLite activity log for the dashboard (stdlib only)."""
import csv
import datetime as _dt
import io
import json
import os
import sqlite3
import threading
import time

LEVELS = ("info", "warn", "error")
CATEGORIES = ("auth", "server", "connection", "hardware", "user", "other")
MAX_EXPORT = 10000


class LogStore:
    def __init__(self, path, retention_days=180):
        self.path = path
        self.retention_days = max(1, int(retention_days))
        self.lock = threading.Lock()
        self.writes = 0
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        with self.lock:
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    level TEXT NOT NULL,
                    category TEXT NOT NULL,
                    message TEXT NOT NULL,
                    detail TEXT,
                    actor TEXT,
                    ip TEXT
                )
                """
            )
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_logs_ts ON logs(ts DESC)")
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_logs_cat ON logs(category, ts DESC)")
            self.conn.commit()
        self.prune()

    def write(self, level, category, message, detail=None, actor=None, ip=None):
        level = level if level in LEVELS else "info"
        category = category if category in CATEGORIES else "other"
        message = (message or "").strip()[:500]
        if detail is not None and not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False, separators=(",", ":"))
        if detail:
            detail = detail[:2000]
        actor = (actor or "").strip()[:80] or None
        ip = (ip or "").strip()[:64] or None
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO logs (ts, level, category, message, detail, actor, ip) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (time.time(), level, category, message, detail, actor, ip),
            )
            self.conn.commit()
            self.writes += 1
            if self.writes % 500 == 0:
                self._prune_locked()
            return cur.lastrowid

    def _prune_locked(self):
        cutoff = time.time() - self.retention_days * 86400
        self.conn.execute("DELETE FROM logs WHERE ts < ?", (cutoff,))
        self.conn.commit()

    def prune(self):
        with self.lock:
            self._prune_locked()

    def _where(self, category, level, query, hours):
        clauses = []
        params = []
        if category in CATEGORIES:
            clauses.append("category = ?")
            params.append(category)
        if level in LEVELS:
            clauses.append("level = ?")
            params.append(level)
        if query:
            like = "%" + query[:100] + "%"
            clauses.append("(message LIKE ? OR detail LIKE ? OR actor LIKE ? OR ip LIKE ?)")
            params.extend([like, like, like, like])
        if hours and hours > 0:
            clauses.append("ts >= ?")
            params.append(time.time() - hours * 3600)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        return where, params

    def query(self, limit=100, offset=0, category="", level="", query="", hours=0):
        limit = max(1, min(int(limit or 100), 500))
        offset = max(0, min(int(offset or 0), 1000000))
        hours = max(0.0, min(float(hours or 0), 24 * 365 * 5))
        where, params = self._where(category, level, query, hours)
        with self.lock:
            total = self.conn.execute("SELECT COUNT(*) FROM logs" + where, params).fetchone()[0]
            rows = self.conn.execute(
                "SELECT id, ts, level, category, message, detail, actor, ip FROM logs"
                + where
                + " ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
        return {
            "items": [dict(row) for row in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
            "categories": list(CATEGORIES),
            "levels": list(LEVELS),
        }

    def export_csv(self, category="", level="", query="", hours=0):
        where, params = self._where(category, level, query, hours)
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, ts, level, category, message, detail, actor, ip FROM logs"
                + where
                + " ORDER BY ts DESC, id DESC LIMIT ?",
                params + [MAX_EXPORT],
            ).fetchall()
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(["waktu", "level", "kategori", "pesan", "detail", "aktor", "ip"])
        for row in rows:
            stamp = _dt.datetime.fromtimestamp(row["ts"]).strftime("%Y-%m-%d %H:%M:%S")
            writer.writerow(
                [stamp, row["level"], row["category"], row["message"],
                 row["detail"] or "", row["actor"] or "", row["ip"] or ""]
            )
        return buf.getvalue(), len(rows)

    def close(self):
        with self.lock:
            self.conn.close()
