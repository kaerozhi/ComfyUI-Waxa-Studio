"""Durable, best-effort operation journal for file/database coordination."""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from typing import Any


_LOG_LOCK = threading.Lock()


def new_operation_id(prefix: str) -> str:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    return f"{prefix}_{stamp}_{uuid.uuid4().hex[:8]}"


def operation_log_path(db_path: str) -> str:
    override = (os.environ.get("WAXA_OPERATION_LOG") or "").strip()
    if override:
        return os.path.abspath(override)
    return os.path.join(os.path.dirname(os.path.abspath(db_path)), "waxa_operations.jsonl")


def log_event(
    db_path: str,
    operation_id: str,
    action: str,
    phase: str,
    **details: Any,
) -> str:
    """Append one JSONL event and return the log path.

    Journal failures are deliberately swallowed by callers: an unwritable log
    file must not turn a valid media operation into data loss.  Values are
    paths/counters/error strings only; callers must not pass credentials.
    """

    path = operation_log_path(db_path)
    record = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "operation_id": operation_id,
        "action": action,
        "phase": phase,
        "pid": os.getpid(),
        **details,
    }
    line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    with _LOG_LOCK:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
    return path


def try_log_event(
    db_path: str,
    operation_id: str,
    action: str,
    phase: str,
    **details: Any,
) -> str:
    try:
        return log_event(db_path, operation_id, action, phase, **details)
    except Exception:  # noqa: BLE001 - logging must never mask the real error
        return operation_log_path(db_path)
