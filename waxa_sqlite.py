"""Small SQLite helpers shared by the ComfyUI and standalone entry points."""

from __future__ import annotations

import sqlite3
from pathlib import Path


def sqlite_file_uri(db_path: str) -> str:
    """Return an RFC-8089 ``file:`` URI for *db_path*.

    ``Path.as_uri`` percent-encodes spaces, ``#``, ``?``, ``%`` and non-ASCII
    characters.  Those characters otherwise terminate or alter SQLite URI
    filename/query parsing (for example a directory named ``take #1?``).
    Resolving first also makes relative paths independent of the current
    working directory.
    """

    return Path(db_path).expanduser().resolve().as_uri()


def sqlite_readonly_uri(db_path: str) -> str:
    """Build a read-only SQLite URI for a local database file."""

    return sqlite_file_uri(db_path) + "?mode=ro"


def connect_readonly(
    db_path: str,
    *,
    timeout: float = 15.0,
    check_same_thread: bool = False,
) -> sqlite3.Connection:
    """Open *db_path* with SQLite URI parsing enabled and ``mode=ro``."""

    return sqlite3.connect(
        sqlite_readonly_uri(db_path),
        uri=True,
        timeout=timeout,
        check_same_thread=check_same_thread,
    )
