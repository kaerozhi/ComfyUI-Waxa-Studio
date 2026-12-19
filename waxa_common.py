"""Shared backend helpers for Waxa Tools modules."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any

from aiohttp import web

logger = logging.getLogger("waxa-tools")

# Local Waxa Studio resource ids look like ``proj_c58b1ef4`` / ``ep_ed041ab9`` /
# ``shot_xxxxxxxx``.  ComfyUI asset ids are UUIDs and are intentionally NOT matched here.
_LOCAL_ID_RE = re.compile(r"^[a-z]+_[0-9a-f]{8}$")

# Hard cap for a single uploaded media file.  The standalone app's framework
# limit and the project asset upload handler both reuse this value so the
# threshold lives in one place.  In embedded mode ComfyUI's own
# ``--max-upload-size`` (default 100 MB) governs the pre-handler framework cap;
# this handler still rejects anything above ``MAX_UPLOAD_BYTES`` with 413.
UPLOAD_LIMIT_MB = 64
MAX_UPLOAD_BYTES = UPLOAD_LIMIT_MB * 1024 * 1024


def clean_id(value: Any) -> str:
    """Strip a raw id value down to a plain string (empty when missing)."""
    return str(value or "").strip()


def is_local_id(value: Any) -> bool:
    """Return True when ``value`` matches the local resource id format."""
    return bool(_LOCAL_ID_RE.fullmatch(clean_id(value)))


def assets_db_path() -> str:
    override = os.environ.get("WAXA_ASSETS_DB")
    if override:
        return os.path.abspath(override)
    try:
        from .assets_query import _assets_db_path
    except ImportError:
        try:
            from assets_query import _assets_db_path  # type: ignore
        except Exception:  # noqa: BLE001
            return ""
    try:
        return _assets_db_path()
    except Exception:  # noqa: BLE001
        return ""


def open_assets_ro(db_path: str | None = None, *, timeout: float = 15.0) -> sqlite3.Connection:
    """Open ComfyUI's assets database in read-only mode safely."""
    target = db_path or assets_db_path()
    try:
        from .waxa_sqlite import connect_readonly
    except ImportError:  # standalone top-level import
        from waxa_sqlite import connect_readonly  # type: ignore

    return connect_readonly(
        target,
        timeout=timeout,
        check_same_thread=False,
    )


def asset_rows(ids: list[str]) -> dict[str, dict[str, Any]]:
    """Map asset ids to {name, path, title} from the assets database."""
    db_path = assets_db_path()
    if not ids or not os.path.exists(db_path):
        return {}
    con = open_assets_ro(db_path)
    try:
        rows: dict[str, dict[str, Any]] = {}
        unique_ids = list(dict.fromkeys(str(i) for i in ids if i))
        for offset in range(0, len(unique_ids), 500):
            chunk = unique_ids[offset : offset + 500]
            placeholders = ",".join("?" * len(chunk))
            for row in con.execute(
                "select a.id, a.name, a.user_metadata, ac.path from assets a "
                f"join asset_contents ac on ac.id = a.content_id where a.id in ({placeholders})",
                chunk,
            ).fetchall():
                metadata: dict[str, Any] = {}
                try:
                    metadata = json.loads(row[2] or "{}") or {}
                except (TypeError, ValueError):
                    metadata = {}
                title = str(metadata.get("waxa_title") or "").strip()
                rows[str(row[0])] = {
                    "name": str(row[1] or ""),
                    "path": str(row[3] or ""),
                    "title": title,
                }
        return rows
    finally:
        con.close()


def output_dir() -> str:
    override = os.environ.get("WAXA_OUTPUT_DIR")
    if override:
        out = os.path.abspath(override)
        os.makedirs(out, exist_ok=True)
        return out
    try:
        import folder_paths

        return os.path.abspath(folder_paths.get_output_directory())
    except Exception:  # noqa: BLE001
        out = os.path.abspath(os.path.join(os.path.expanduser("~"), "WaxaStudio", "output"))
        os.makedirs(out, exist_ok=True)
        return out


def user_dir() -> str:
    override = os.environ.get("WAXA_USER_DIR")
    if override:
        path = os.path.abspath(override)
        os.makedirs(path, exist_ok=True)
        return path
    try:
        import folder_paths

        return os.path.abspath(folder_paths.get_user_directory())
    except Exception:  # noqa: BLE001
        path = os.path.abspath(os.path.join(os.path.expanduser("~"), "WaxaStudio", "user"))
        os.makedirs(path, exist_ok=True)
        return path


def input_dir() -> str:
    override = os.environ.get("WAXA_INPUT_DIR")
    if override:
        in_path = os.path.abspath(override)
        os.makedirs(in_path, exist_ok=True)
        return in_path
    try:
        import folder_paths

        return os.path.abspath(folder_paths.get_input_directory())
    except Exception:  # noqa: BLE001
        in_path = os.path.abspath(os.path.join(os.path.expanduser("~"), "WaxaStudio", "input"))
        os.makedirs(in_path, exist_ok=True)
        return in_path


def temp_dir() -> str:
    override = os.environ.get("WAXA_TEMP_DIR")
    if override:
        return os.path.abspath(override)
    try:
        import folder_paths

        return os.path.abspath(folder_paths.get_temp_directory())
    except Exception:  # noqa: BLE001
        return tempfile.gettempdir()


def unique_output_path(subdir: str, prefix: str, ext: str) -> tuple[str, str]:
    """Reserve a unique output file atomically via O_CREAT | O_EXCL."""
    out_dir = os.path.join(output_dir(), subdir)
    os.makedirs(out_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    suffix = 1
    while True:
        filename = (
            f"{prefix}_{stamp}.{ext}"
            if suffix == 1
            else f"{prefix}_{stamp}_{suffix}.{ext}"
        )
        path = os.path.join(out_dir, filename)
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
        except FileExistsError:
            suffix += 1
            continue
        os.close(fd)
        return path, filename


def strip_upload_tag(asset_id: str) -> None:
    """``register_file_in_place`` marks files as uploaded; generated outputs are not."""
    try:
        from sqlalchemy import text

        from app.database.db import create_session
    except Exception:  # noqa: BLE001
        return
    try:
        with create_session() as session:
            session.execute(
                text(
                    "delete from asset_tags where tag_name = 'uploaded' "
                    "and asset_id = :id"
                ),
                {"id": asset_id},
            )
            session.commit()
    except Exception as error:  # noqa: BLE001
        print(f"[waxa-tools] tag cleanup skipped: {error}")


def register_output_asset(path: str, filename: str, mime: str, *, label: str = "output") -> None:
    """Register a generated output file in ComfyUI's asset database immediately."""
    try:
        from app.assets.services.ingest import register_file_in_place
    except Exception:  # noqa: BLE001 - older ComfyUI; the next scan picks it up
        return
    try:
        result = register_file_in_place(path, filename, ["output"], mime)
    except Exception as error:  # noqa: BLE001 - never fail the request over indexing
        print(f"[waxa-tools] {label} indexing skipped: {error}")
        return
    asset_id = getattr(getattr(result, "ref", None), "id", None) or getattr(
        getattr(result, "asset", None), "id", None
    )
    if asset_id:
        strip_upload_tag(str(asset_id))


def register_output_file_id(path: str, mime: str, tags: list[str] | None = None) -> str:
    """Return the ComfyUI asset id for an already-saved output file, ingesting it if missing.

    Falls back to ``""`` when ComfyUI core is unavailable or the file cannot be
    indexed; callers keep their own local id fallback.  Re-registration reuses the
    existing live row at the same path instead of writing a duplicate record.
    """
    abs_path = os.path.abspath(path)
    db_path = assets_db_path()
    if db_path and os.path.exists(db_path):
        try:
            con = open_assets_ro(db_path, timeout=10)
            try:
                row = con.execute(
                    "SELECT a.id FROM assets a "
                    "JOIN asset_contents ac ON ac.id = a.content_id "
                    "WHERE ac.path = ? OR LOWER(ac.path) = LOWER(?) LIMIT 1",
                    (abs_path, abs_path),
                ).fetchone()
                if row and row[0]:
                    return str(row[0])
            finally:
                con.close()
        except Exception:  # noqa: BLE001 - fall through to ingest
            pass
    try:
        from app.assets.services.ingest import register_file_in_place
    except Exception:  # noqa: BLE001 - standalone without ComfyUI core
        return ""
    try:
        result = register_file_in_place(
            abs_path,
            os.path.basename(abs_path),
            ["output", *(tags or [])],
            mime,
        )
    except Exception as error:  # noqa: BLE001 - never fail the write over indexing
        print(f"[waxa-tools] output indexing skipped: {error}")
        return ""
    raw_id = getattr(getattr(result, "ref", None), "id", None) or getattr(
        getattr(result, "asset", None), "id", None
    )
    if raw_id:
        asset_id = str(raw_id)
        strip_upload_tag(asset_id)
        return asset_id
    return ""


async def read_json_dict(request: web.Request) -> dict[str, Any] | None:
    """Safely parse a JSON request body as a dict, returning None on invalid input."""
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        return None
    return payload if isinstance(payload, dict) else None


def log_exception(scope: str, error: BaseException) -> None:
    """Record exception detail server-side; the detail must never be echoed to a LAN client."""
    logger.exception("[waxa-tools] %s failed: %s", scope, error)


def internal_error_response(
    error: BaseException,
    *,
    code: str = "internal_error",
    public: str = "内部错误，请稍后重试。",
    status: int = 500,
) -> web.Response:
    """Log the real exception locally and return a sanitized 5xx response without internal detail."""
    log_exception(code, error)
    return web.json_response({"error": code, "message": public}, status=status)


def public_validation_message(error: BaseException, *, public: str = "请求参数无效。") -> str:
    """Keep our own curated ValueError/TypeError messages; collapse unknown exceptions to a generic message."""
    if isinstance(error, (ValueError, TypeError, AttributeError)):
        msg = str(error).strip()
        if msg:
            return msg
    return public
