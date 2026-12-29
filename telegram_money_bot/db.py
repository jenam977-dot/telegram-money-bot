from __future__ import annotations

import sqlite3
import time
from pathlib import Path


class DB:
    """SQLite store: users, saved links, reminders, daily AI usage."""

    def __init__(self, path: str = ":memory:"):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self._init()

    def _init(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users(
                user_id INTEGER PRIMARY KEY,
                username TEXT DEFAULT '',
                premium INTEGER DEFAULT 0,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS links(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                url TEXT NOT NULL,
                title TEXT DEFAULT '',
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS reminders(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL,
                text TEXT NOT NULL,
                due_at INTEGER NOT NULL,
                sent INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS feedback(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT DEFAULT '',
                text TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS payments(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                charge_id TEXT DEFAULT '',
                stars INTEGER DEFAULT 0,
                created_at INTEGER NOT NULL,
                premium_until INTEGER,
                refunded INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS ai_usage(
                user_id INTEGER NOT NULL,
                day TEXT NOT NULL,
                count INTEGER DEFAULT 0,
                PRIMARY KEY(user_id, day)
            );
            """
        )
        self.conn.commit()
        # Idempotency: one row per Telegram charge id (empty ids exempt).
        self.conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_payments_charge "
            "ON payments(charge_id) WHERE charge_id<>''")
        self.conn.commit()
        lcols = {r[1] for r in self.conn.execute("PRAGMA table_info(links)")}
        if "tags" not in lcols:
            self.conn.execute("ALTER TABLE links ADD COLUMN tags TEXT DEFAULT ''")
        rcols = {r[1] for r in self.conn.execute("PRAGMA table_info(reminders)")}
        if "created_at" not in rcols:
            self.conn.execute("ALTER TABLE reminders ADD COLUMN created_at INTEGER DEFAULT 0")
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(users)")}
        for col, ddl in (("premium_until", "INTEGER"),
                         ("last_seen_at", "INTEGER DEFAULT 0"),
                         ("interactions", "INTEGER DEFAULT 0"),
                         ("onboarded", "INTEGER DEFAULT 0")):
            if col not in cols:
                self.conn.execute(f"ALTER TABLE users ADD COLUMN {col} {ddl}")
        self.conn.commit()

    # --- users -----------------------------------------------------------
    def upsert_user(self, user_id: int, username: str = "",
                    touch: bool = False, now: int | None = None) -> sqlite3.Row:
        now = int(time.time()) if now is None else now
        self.conn.execute(
            "INSERT INTO users(user_id, username, created_at, last_seen_at, interactions) "
            "VALUES(?,?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "username=CASE WHEN excluded.username<>'' THEN excluded.username ELSE users.username END, "
            "last_seen_at=CASE WHEN ? THEN excluded.last_seen_at ELSE users.last_seen_at END, "
            "interactions=users.interactions + ?",
            (user_id, username or "", now, now if touch else 0,
             1 if touch else 0, 1 if touch else 0, 1 if touch else 0),
        )
        self.conn.commit()
        return self.get_user(user_id)

    def get_user(self, user_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM users WHERE user_id=?", (user_id,)
        ).fetchone()

    def premium_until(self, user_id: int) -> int | None:
        row = self.get_user(user_id)
        if not row or not row["premium"]:
            return None
        return row["premium_until"]  # None = no expiry recorded (legacy/admin)

    def is_premium(self, user_id: int, now: int | None = None) -> bool:
        row = self.get_user(user_id)
        if not row or not row["premium"]:
            return False
        until = row["premium_until"]
        if until is None:
            return True
        now = int(time.time()) if now is None else now
        return until > now  # expired premium falls back to free

    def set_premium(self, user_id: int, premium: bool,
                    days: int | None = None, now: int | None = None) -> int | None:
        now = int(time.time()) if now is None else now
        self.upsert_user(user_id)
        if not premium:
            self.conn.execute(
                "UPDATE users SET premium=0, premium_until=NULL WHERE user_id=?",
                (user_id,))
            self.conn.commit()
            return None
        until = None
        if days is not None:
            current = self.premium_until(user_id)
            base = max(now, current) if current else now
            until = base + days * 86400
        self.conn.execute(
            "UPDATE users SET premium=1, premium_until=? WHERE user_id=?",
            (until, user_id))
        self.conn.commit()
        return until

    def payment_by_charge(self, charge_id: str):
        if not charge_id:
            return None
        return self.conn.execute(
            "SELECT * FROM payments WHERE charge_id=?", (charge_id,)).fetchone()

    def record_payment(self, user_id: int, charge_id: str = "",
                       stars: int = 0, days: int = 30,
                       now: int | None = None) -> tuple[int, bool]:
        """Record a successful Stars payment; premium extends by `days`.

        Idempotent by charge_id: a duplicate successful_payment update
        returns (existing_premium_until, False) and does NOT extend again.
        Returns (premium_until, newly_recorded)."""
        now = int(time.time()) if now is None else now
        existing = self.payment_by_charge(charge_id)
        if existing is not None:
            return int(existing["premium_until"] or 0), False
        until = self.set_premium(user_id, True, days=days, now=now)
        try:
            self.conn.execute(
                "INSERT INTO payments(user_id, charge_id, stars, created_at, premium_until) "
                "VALUES(?,?,?,?,?)", (user_id, charge_id or "", stars, now, until))
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            existing = self.payment_by_charge(charge_id)
            if existing is not None:
                return int(existing["premium_until"] or 0), False
            raise
        return until, True

    def mark_refunded(self, user_id: int, charge_id: str = "") -> bool:
        if charge_id:
            cur = self.conn.execute(
                "UPDATE payments SET refunded=1 WHERE user_id=? AND charge_id=? AND refunded=0",
                (user_id, charge_id))
        else:
            cur = self.conn.execute(
                "UPDATE payments SET refunded=1 WHERE id=("
                "SELECT id FROM payments WHERE user_id=? AND refunded=0 "
                "ORDER BY id DESC LIMIT 1)", (user_id,))
        self.conn.commit()
        if cur.rowcount > 0:
            self.set_premium(user_id, False)
            return True
        return False

    def latest_charge_id(self, user_id: int) -> str:
        row = self.conn.execute(
            "SELECT charge_id FROM payments WHERE user_id=? AND refunded=0 "
            "AND charge_id<>'' ORDER BY id DESC LIMIT 1", (user_id,)).fetchone()
        return row["charge_id"] if row else ""

    # --- feedback / stats ------------------------------------------------
    def add_feedback(self, user_id: int, username: str, text: str,
                     now: int | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO feedback(user_id, username, text, created_at) VALUES(?,?,?,?)",
            (user_id, username or "", text,
             int(time.time()) if now is None else now))
        self.conn.commit()
        return int(cur.lastrowid)

    def stats(self) -> dict:
        q = lambda sql: self.conn.execute(sql).fetchone()["c"]
        return {
            "users": q("SELECT COUNT(*) c FROM users"),
            "repeat_users": q("SELECT COUNT(*) c FROM users WHERE interactions>1"),
            "premium_users": q("SELECT COUNT(*) c FROM users WHERE premium=1"),
            "links": q("SELECT COUNT(*) c FROM links"),
            "reminders_pending": q("SELECT COUNT(*) c FROM reminders WHERE sent=0"),
            "reminders_total": q("SELECT COUNT(*) c FROM reminders"),
            "ai_calls": q("SELECT COALESCE(SUM(count),0) c FROM ai_usage"),
            "feedback": q("SELECT COUNT(*) c FROM feedback"),
            "payments": q("SELECT COUNT(*) c FROM payments WHERE refunded=0"),
            "stars_total": q("SELECT COALESCE(SUM(stars),0) c FROM payments WHERE refunded=0"),
            "payments_refunded": q("SELECT COUNT(*) c FROM payments WHERE refunded=1"),
        }

    def user_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]

    # --- links -----------------------------------------------------------
    def add_link(self, user_id: int, url: str, title: str = "",
                 now: int | None = None, tags: str = "") -> int:
        cur = self.conn.execute(
            "INSERT INTO links(user_id, url, title, created_at, tags) VALUES(?,?,?,?,?)",
            (user_id, url, title, int(time.time()) if now is None else now, tags),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def get_link(self, user_id: int, link_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM links WHERE id=? AND user_id=?",
            (link_id, user_id),
        ).fetchone()

    def list_links(self, user_id: int, limit: int = 50) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM links WHERE user_id=? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()

    def search_links(self, user_id: int, word: str, limit: int = 20):
        esc = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return self.conn.execute(
            "SELECT * FROM links WHERE user_id=? AND "
            "(title LIKE ? ESCAPE '\\' OR url LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\') "
            "ORDER BY id DESC LIMIT ?",
            (user_id, f"%{esc}%", f"%{esc}%", f"%{esc}%", limit)).fetchall()

    def count_links(self, user_id: int) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) c FROM links WHERE user_id=?", (user_id,)
        ).fetchone()["c"]

    def delete_link(self, user_id: int, link_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM links WHERE id=? AND user_id=?", (link_id, user_id)
        )
        self.conn.commit()
        return cur.rowcount > 0

    def links_by_tag(self, user_id: int, tag: str, limit: int = 50):
        esc = tag.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return self.conn.execute(
            "SELECT * FROM links WHERE user_id=? AND "
            "(',' || tags || ',') LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT ?",
            (user_id, f"%,{esc},%", limit)).fetchall()

    def tag_counts(self, user_id: int) -> list[tuple[str, int]]:
        counts: dict[str, int] = {}
        for r in self.conn.execute(
                "SELECT tags FROM links WHERE user_id=? AND tags<>''", (user_id,)):
            for t in r["tags"].split(","):
                if t:
                    counts[t] = counts.get(t, 0) + 1
        return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))

    def random_link(self, user_id: int):
        return self.conn.execute(
            "SELECT * FROM links WHERE user_id=? ORDER BY RANDOM() LIMIT 1",
            (user_id,)).fetchone()

    def links_since(self, user_id: int, since: int) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) c FROM links WHERE user_id=? AND created_at>=?",
            (user_id, since)).fetchone()["c"]

    def set_onboarded(self, user_id: int) -> None:
        self.upsert_user(user_id)
        self.conn.execute("UPDATE users SET onboarded=1 WHERE user_id=?", (user_id,))
        self.conn.commit()

    # --- reminders -------------------------------------------------------
    def add_reminder(self, user_id: int, chat_id: int, text: str, due_at: int,
                     now: int | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO reminders(user_id, chat_id, text, due_at, created_at) "
            "VALUES(?,?,?,?,?)",
            (user_id, chat_id, text, due_at,
             int(time.time()) if now is None else now),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def get_reminder(self, user_id: int, reminder_id: int):
        return self.conn.execute(
            "SELECT * FROM reminders WHERE id=? AND user_id=?",
            (reminder_id, user_id)).fetchone()

    def list_reminders(self, user_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM reminders WHERE user_id=? AND sent=0 ORDER BY due_at",
            (user_id,),
        ).fetchall()

    def count_pending_reminders(self, user_id: int) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) c FROM reminders WHERE user_id=? AND sent=0",
            (user_id,),
        ).fetchone()["c"]

    def due_reminders(self, now: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM reminders WHERE sent=0 AND due_at<=? ORDER BY due_at",
            (now,),
        ).fetchall()

    def mark_reminder_sent(self, reminder_id: int) -> None:
        self.conn.execute("UPDATE reminders SET sent=1 WHERE id=?", (reminder_id,))
        self.conn.commit()

    def reminders_created_since(self, user_id: int, since: int) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) c FROM reminders WHERE user_id=? AND created_at>=?",
            (user_id, since)).fetchone()["c"]

    def reminders_due_between(self, user_id: int, lo: int, hi: int) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) c FROM reminders WHERE user_id=? AND sent=0 "
            "AND due_at>=? AND due_at<?", (user_id, lo, hi)).fetchone()["c"]

    # --- AI usage --------------------------------------------------------
    def ai_count_today(self, user_id: int, day: str) -> int:
        row = self.conn.execute(
            "SELECT count FROM ai_usage WHERE user_id=? AND day=?", (user_id, day)
        ).fetchone()
        return int(row["count"]) if row else 0

    def bump_ai(self, user_id: int, day: str) -> int:
        self.conn.execute(
            "INSERT INTO ai_usage(user_id, day, count) VALUES(?,?,1) "
            "ON CONFLICT(user_id, day) DO UPDATE SET count=count+1",
            (user_id, day),
        )
        self.conn.commit()
        return self.ai_count_today(user_id, day)

    def ai_count_since(self, user_id: int, day: str) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(count),0) c FROM ai_usage "
            "WHERE user_id=? AND day>=?", (user_id, day)).fetchone()
        return int(row["c"])

    def close(self) -> None:
        self.conn.close()
