import sqlite3
import os
from datetime import datetime, date
import pytz

MOSCOW_TZ = pytz.timezone("Europe/Moscow")
DB_PATH = os.environ.get("DB_PATH", "tabex.db")


class Database:
    def __init__(self):
        self.conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init()

    def _init(self):
        self.conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            user_id     INTEGER PRIMARY KEY,
            name        TEXT,
            created_at  TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS courses (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id     INTEGER,
            start_date  TEXT,
            finished    INTEGER DEFAULT 0,
            created_at  TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS doses (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id     INTEGER,
            course_id   INTEGER,
            day         INTEGER,
            dose_num    INTEGER,
            taken_at    TEXT
        );

        CREATE TABLE IF NOT EXISTS day_starts (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id     INTEGER,
            course_id   INTEGER,
            day         INTEGER,
            first_dose_at TEXT,
            UNIQUE(user_id, course_id, day)
        );
        """)
        self.conn.commit()

    def ensure_user(self, user_id: int, name: str):
        self.conn.execute(
            "INSERT OR IGNORE INTO users (user_id, name) VALUES (?, ?)",
            (user_id, name)
        )
        self.conn.commit()

    def start_course(self, user_id: int, now: datetime):
        # Завершаем предыдущий активный курс если есть
        self.conn.execute(
            "UPDATE courses SET finished=1 WHERE user_id=? AND finished=0",
            (user_id,)
        )
        start_date = now.astimezone(MOSCOW_TZ).strftime("%Y-%m-%d")
        self.conn.execute(
            "INSERT INTO courses (user_id, start_date) VALUES (?, ?)",
            (user_id, start_date)
        )
        self.conn.commit()

    def get_active_course(self, user_id: int):
        row = self.conn.execute(
            "SELECT * FROM courses WHERE user_id=? AND finished=0 ORDER BY id DESC LIMIT 1",
            (user_id,)
        ).fetchone()
        return dict(row) if row else None

    def finish_course(self, user_id: int, course_id: int):
        self.conn.execute(
            "UPDATE courses SET finished=1 WHERE id=? AND user_id=?",
            (course_id, user_id)
        )
        self.conn.commit()

    def reset_course(self, user_id: int):
        self.conn.execute(
            "UPDATE courses SET finished=1 WHERE user_id=? AND finished=0",
            (user_id,)
        )
        self.conn.commit()

    def record_dose(self, user_id: int, course_id: int, day: int, dose_num: int, taken_at: datetime):
        taken_str = taken_at.astimezone(MOSCOW_TZ).strftime("%Y-%m-%d %H:%M:%S")
        self.conn.execute(
            "INSERT INTO doses (user_id, course_id, day, dose_num, taken_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, course_id, day, dose_num, taken_str)
        )
        self.conn.commit()

    def get_taken_today(self, user_id: int, course_id: int, day: int):
        rows = self.conn.execute(
            "SELECT * FROM doses WHERE user_id=? AND course_id=? AND day=? ORDER BY dose_num",
            (user_id, course_id, day)
        ).fetchall()
        return [dict(r) for r in rows]

    def set_day_first_dose(self, user_id: int, course_id: int, day: int, first_dose_at: datetime):
        taken_str = first_dose_at.astimezone(MOSCOW_TZ).strftime("%Y-%m-%d %H:%M:%S")
        self.conn.execute(
            """INSERT INTO day_starts (user_id, course_id, day, first_dose_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(user_id, course_id, day) DO NOTHING""",
            (user_id, course_id, day, taken_str)
        )
        self.conn.commit()

    def get_day_first_dose(self, user_id: int, course_id: int, day: int):
        row = self.conn.execute(
            "SELECT first_dose_at FROM day_starts WHERE user_id=? AND course_id=? AND day=?",
            (user_id, course_id, day)
        ).fetchone()
        if not row:
            return None
        dt = datetime.strptime(row["first_dose_at"], "%Y-%m-%d %H:%M:%S")
        return MOSCOW_TZ.localize(dt)

    def get_course_history(self, user_id: int, course_id: int):
        rows = self.conn.execute(
            """SELECT day, COUNT(*) as count FROM doses
               WHERE user_id=? AND course_id=?
               GROUP BY day ORDER BY day""",
            (user_id, course_id)
        ).fetchall()
        return [dict(r) for r in rows]
