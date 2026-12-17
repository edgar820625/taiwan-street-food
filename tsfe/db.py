"""SQLite 連線與基本存取。"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import config


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


# 後來加的欄位：GitHub Actions 快取裡的舊資料庫是用舊的 schema 建的，CREATE TABLE IF NOT EXISTS 不會補欄位，
# 所以在這裡用 ALTER TABLE 補上。寫入這些資料表時一律寫明欄位名稱，不要用 VALUES(?,?,…) 依位置寫入。
ADDED_COLUMNS = [
    ("recipe_ingredient", "basis", "TEXT"),
    ("nutri_tfda", "fiber", "REAL"), ("nutri_tfda", "sodium", "REAL"),
    ("nutri_usda", "fiber", "REAL"), ("nutri_usda", "sodium", "REAL"),
    ("recipe_nutrition", "fiber", "REAL"), ("recipe_nutrition", "sodium", "REAL"),
    ("dish_nutrition", "fiber", "REAL"), ("dish_nutrition", "sodium", "REAL"),
]


def migrate(con: sqlite3.Connection) -> None:
    for table, col, typ in ADDED_COLUMNS:
        cols = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        if cols and col not in cols:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")


def init(con: sqlite3.Connection) -> None:
    sql = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
    con.executescript(sql)
    migrate(con)
    con.commit()


@contextmanager
def session(path: Path | str | None = None):
    con = connect(path)
    try:
        init(con)
        yield con
        con.commit()
    finally:
        con.close()


def split(s: str | None) -> list[str]:
    return [x.strip() for x in (s or "").split("、") if x.strip()]
