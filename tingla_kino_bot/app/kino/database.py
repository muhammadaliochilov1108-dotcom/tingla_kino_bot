import sqlite3
from pathlib import Path

db = sqlite3.connect(Path(__file__).resolve().parents[2] / "kino_users.db")
db.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, lang TEXT)")
db.commit()


def get_lang(user_id):
    row = db.execute("SELECT lang FROM users WHERE id=?", (user_id,)).fetchone()
    return row[0] if row else None


def set_lang(user_id, lang):
    db.execute("INSERT OR REPLACE INTO users VALUES (?, ?)", (user_id, lang))
    db.commit()
