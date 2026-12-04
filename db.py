"""SQLite connection helpers. Standard library only, no ORM."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA = (Path(__file__).parent / "schema.sql").read_text()

MAX_ID = 2**63 - 1  # largest SQLite INTEGER; bigger numbers crash the driver


def valid_id(value: object) -> bool:
    return isinstance(value, int) and 0 < value <= MAX_ID


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def session(path: str | Path) -> Iterator[sqlite3.Connection]:
    conn = connect(path)
    try:
        yield conn
    finally:
        conn.close()


def init(conn: sqlite3.Connection) -> None:
    # Databases created before form_token existed get the column added.
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(writeup)")}
    if columns and "form_token" not in columns:
        conn.execute("ALTER TABLE writeup ADD COLUMN form_token TEXT")
    conn.executescript(SCHEMA)
