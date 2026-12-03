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


def init(con: sqlite3.Connection) -> None:
    sql = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
    con.executescript(sql)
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
