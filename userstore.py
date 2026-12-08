"""SQLite user accounts and roles for the dashboard (stdlib only)."""
import os
import sqlite3
import threading
import time

ROLES = ("observer", "tester", "admin")
ROLE_LABELS = {"observer": "Observer", "tester": "Tester", "admin": "Admin"}
ROLE_PERMS = {
    "observer": {"testing": False, "logs": False, "users": False},
    "tester": {"testing": True, "logs": False, "users": False},
    "admin": {"testing": True, "logs": True, "users": True},
}


class UserStore:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        with self.lock:
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    uid TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL DEFAULT '',
                    role TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    last_login REAL NOT NULL DEFAULT 0
                )
                """
            )
            self.conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_users_role ON users(role, active)"
            )
            self.conn.commit()

    @staticmethod
    def _dict(row):
        if row is None:
            return None
        data = dict(row)
        data["active"] = bool(data["active"])
        return data

    def count(self):
        with self.lock:
            return self.conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def count_admins(self, active_only=True):
        query = "SELECT COUNT(*) FROM users WHERE role = 'admin'"
        if active_only:
            query += " AND active = 1"
        with self.lock:
            return self.conn.execute(query).fetchone()[0]

    def get_by_uid(self, uid):
        with self.lock:
            row = self.conn.execute("SELECT * FROM users WHERE uid = ?", (uid,)).fetchone()
        return self._dict(row)

    def get(self, user_id):
        with self.lock:
            row = self.conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return self._dict(row)

    def list(self):
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM users ORDER BY role = 'admin' DESC, name COLLATE NOCASE ASC"
            ).fetchall()
        return [self._dict(row) for row in rows]

    def create(self, uid, name, email, role, active=True):
        now = time.time()
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO users (uid, name, email, role, active, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (uid, name, email, role, 1 if active else 0, now, now),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
        return self._dict(row)

    def update(self, user_id, name, email, role, active):
        with self.lock:
            self.conn.execute(
                "UPDATE users SET name = ?, email = ?, role = ?, active = ?, updated_at = ? "
                "WHERE id = ?",
                (name, email, role, 1 if active else 0, time.time(), user_id),
            )
            self.conn.commit()
        return self.get(user_id)

    def touch_login(self, user_id):
        with self.lock:
            self.conn.execute(
                "UPDATE users SET last_login = ? WHERE id = ?", (time.time(), user_id)
            )
            self.conn.commit()

    def seed(self, uids):
        """Create the first admin accounts from legacy auth.json UIDs."""
        if not uids:
            return 0
        with self.lock:
            existing = self.conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            if existing:
                return 0
        created = 0
        for index, uid in enumerate(sorted(uids)):
            name = "Admin" if index == 0 else f"Admin {index + 1}"
            try:
                self.create(uid, name, "", "admin", True)
                created += 1
            except sqlite3.IntegrityError:
                pass
        return created

    def close(self):
        with self.lock:
            self.conn.close()
