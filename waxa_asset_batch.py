"""Server-side batch mutations for the asset library.

The browser used to send one request (and one SQLite session) per selected
asset.  On a 100k-row library, selecting 100 images meant 100 HTTP round
trips and 300 transactions.  These helpers apply rating/tag changes in one
``BEGIN IMMEDIATE`` transaction (matching ComfyUI's own schema and semantics)
while keeping destructive file deletes behind the existing per-asset service.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Callable

RATING_META = "waxa_rating"
RATING_PREFIX = "waxa:rating:"
CATEGORY_META = "waxa_category"
CONTENT_RATING_META = "waxa_content_rating"
VALID_CONTENT_RATINGS = frozenset({"", "pg", "r", "x", "xxx"})
VALID_CATEGORIES = frozenset({
    "",
    "character",
    "prop",
    "scene",
    "storyboard_ref",
    "style_ref",
    "poster",
    "voice_ref",
    "dialogue",
    "bgm",
    "sfx",
})
SYSTEM_TAGS = frozenset({"missing", "preview"})


def _common():
    try:
        from . import waxa_common
    except ImportError:  # standalone top-level import
        import waxa_common  # type: ignore
    return waxa_common


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).strftime(
        "%Y-%m-%d %H:%M:%S.%f"
    )


def _clean_ids(values: Any) -> list[str]:
    if not isinstance(values, (list, tuple)):
        return []
    return list(
        dict.fromkeys(
            str(value).strip() for value in values if str(value or "").strip()
        )
    )


def _clean_tags(values: Any) -> list[str]:
    if not isinstance(values, (list, tuple)):
        return []
    out: list[str] = []
    for value in values:
        tag = str(value or "").strip()
        if not tag or len(tag) > 512:
            continue
        if tag not in out:
            out.append(tag)
    return out[:100]


def _parse_meta(raw: Any) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def _open_write(db_path: str) -> sqlite3.Connection:
    con = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
    con.execute("PRAGMA busy_timeout=30000")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def _missing_ids(con: sqlite3.Connection, ids: list[str]) -> set[str]:
    found: set[str] = set()
    for offset in range(0, len(ids), 400):
        chunk = ids[offset : offset + 400]
        ph = ",".join("?" * len(chunk))
        for row in con.execute(f"SELECT id FROM assets WHERE id IN ({ph})", chunk):
            found.add(str(row[0]))
    return set(ids) - found


def batch_rate(db_path: str, ids: list[str], rating: int) -> dict[str, Any]:
    ids = _clean_ids(ids)
    if not ids:
        return {"ok": False, "error": "ids_required"}
    try:
        rating_value = int(rating)
    except (TypeError, ValueError):
        return {"ok": False, "error": "invalid_rating"}
    if rating_value < 0 or rating_value > 5:
        return {"ok": False, "error": "invalid_rating"}
    con = _open_write(db_path)
    try:
        con.execute("BEGIN IMMEDIATE")
        missing = _missing_ids(con, ids)
        now = _utc_now()
        updated: list[str] = []
        for asset_id in ids:
            if asset_id in missing:
                continue
            row = con.execute(
                "SELECT user_metadata FROM assets WHERE id = ?", (asset_id,)
            ).fetchone()
            if row is None:
                missing.add(asset_id)
                continue
            metadata = _parse_meta(row[0])
            if rating_value > 0:
                metadata[RATING_META] = rating_value
            else:
                metadata.pop(RATING_META, None)
            con.execute(
                "UPDATE assets SET user_metadata = ?, updated_at = ? WHERE id = ?",
                (json.dumps(metadata, ensure_ascii=False), now, asset_id),
            )
            con.execute(
                "DELETE FROM asset_tags WHERE asset_id = ? "
                "AND tag_name LIKE 'waxa:rating:%' AND origin != 'automatic'",
                (asset_id,),
            )
            if rating_value > 0:
                tag = f"{RATING_PREFIX}{rating_value}"
                con.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (tag,))
                con.execute(
                    "INSERT OR IGNORE INTO asset_tags "
                    "(asset_id, tag_name, origin, added_at) VALUES (?, ?, 'manual', ?)",
                    (asset_id, tag, now),
                )
            updated.append(asset_id)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()
    return {
        "ok": True,
        "updated": updated,
        "updated_count": len(updated),
        "missing": sorted(missing),
    }


def batch_tags(
    db_path: str,
    ids: list[str],
    tags: list[str],
    *,
    remove: bool = False,
) -> dict[str, Any]:
    ids = _clean_ids(ids)
    clean_tags = _clean_tags(tags)
    if not ids:
        return {"ok": False, "error": "ids_required"}
    if not clean_tags:
        return {"ok": False, "error": "tags_required"}
    if not remove:
        forbidden = [tag for tag in clean_tags if tag in SYSTEM_TAGS]
        if forbidden:
            return {"ok": False, "error": "system_tag_forbidden", "tags": forbidden}
    con = _open_write(db_path)
    try:
        con.execute("BEGIN IMMEDIATE")
        missing = _missing_ids(con, ids)
        now = _utc_now()
        updated: list[str] = []
        protected: dict[str, list[str]] = {}
        if not remove:
            for tag in clean_tags:
                con.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (tag,))
            for asset_id in ids:
                if asset_id in missing:
                    continue
                added_any = False
                for tag in clean_tags:
                    cur = con.execute(
                        "INSERT OR IGNORE INTO asset_tags "
                        "(asset_id, tag_name, origin, added_at) "
                        "VALUES (?, ?, 'manual', ?)",
                        (asset_id, tag, now),
                    )
                    if cur.rowcount:
                        added_any = True
                if added_any:
                    con.execute(
                        "UPDATE assets SET updated_at = ? WHERE id = ?",
                        (now, asset_id),
                    )
                    updated.append(asset_id)
        else:
            ph = ",".join("?" * len(clean_tags))
            for asset_id in ids:
                if asset_id in missing:
                    continue
                guarded = [
                    str(row[0])
                    for row in con.execute(
                        f"SELECT tag_name FROM asset_tags WHERE asset_id = ? "
                        f"AND tag_name IN ({ph}) AND origin = 'automatic'",
                        [asset_id, *clean_tags],
                    ).fetchall()
                ]
                cur = con.execute(
                    f"DELETE FROM asset_tags WHERE asset_id = ? "
                    f"AND tag_name IN ({ph}) AND origin != 'automatic'",
                    [asset_id, *clean_tags],
                )
                if guarded:
                    protected[asset_id] = guarded
                if cur.rowcount:
                    con.execute(
                        "UPDATE assets SET updated_at = ? WHERE id = ?",
                        (now, asset_id),
                    )
                    updated.append(asset_id)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()
    return {
        "ok": True,
        "updated": updated,
        "updated_count": len(updated),
        "missing": sorted(missing),
        "protected": protected,
    }


def batch_delete(
    ids: list[str],
    delete_file: bool,
    delete_one: Callable[[str, bool], dict[str, Any]],
) -> dict[str, Any]:
    """Delete records one by one; a locked file must not abort the rest.

    Each item goes through ComfyUI's asset-management service so previews and
    shared content keep the exact semantics of the single-delete button.  The
    HTTP loop is collapsed into one server-side worker thread.
    """

    ids = _clean_ids(ids)
    if not ids:
        return {"ok": False, "error": "ids_required"}
    deleted: list[str] = []
    failed: list[dict[str, Any]] = []
    shared = 0
    files_removed = 0
    for asset_id in ids[:500]:
        try:
            result = delete_one(asset_id, bool(delete_file))
        except Exception as error:  # noqa: BLE001 - isolate item failures
            _common().log_exception("batch_item", error)
            failed.append({"id": asset_id, "error": "item_failed", "reason": "操作失败，请稍后重试。"})
            continue
        if result.get("error"):
            failed.append({"id": asset_id, **result})
            continue
        deleted.append(asset_id)
        if delete_file:
            if result.get("file_removed"):
                files_removed += 1
            else:
                shared += 1
    return {
        "ok": True,
        "deleted": deleted,
        "deleted_count": len(deleted),
        "failed": failed,
        "failed_count": len(failed),
        "shared_count": shared,
        "files_removed": files_removed,
    }


def batch_category(db_path: str, ids: list[str], category: str) -> dict[str, Any]:
    ids = _clean_ids(ids)
    if not ids:
        return {"ok": False, "error": "ids_required"}
    norm = str(category or "").strip().lower()
    if norm == "style":
        norm = "style_ref"
    if norm not in VALID_CATEGORIES:
        return {"ok": False, "error": "invalid_category"}
    con = _open_write(db_path)
    try:
        con.execute("BEGIN IMMEDIATE")
        missing = _missing_ids(con, ids)
        now = _utc_now()
        updated: list[str] = []
        for offset in range(0, len(ids), 400):
            chunk = [aid for aid in ids[offset : offset + 400] if aid not in missing]
            if not chunk:
                continue
            ph = ",".join("?" * len(chunk))
            rows = con.execute(
                f"SELECT id, user_metadata FROM assets WHERE id IN ({ph})", chunk
            ).fetchall()
            for row in rows:
                aid = str(row[0])
                meta = _parse_meta(row[1])
                if norm:
                    meta[CATEGORY_META] = norm
                else:
                    meta.pop(CATEGORY_META, None)
                con.execute(
                    "UPDATE assets SET user_metadata = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(meta, ensure_ascii=False), now, aid),
                )
                updated.append(aid)
        con.execute("COMMIT")
        return {
            "ok": True,
            "category": norm,
            "updated": updated,
            "updated_count": len(updated),
            "missing": sorted(missing),
        }
    except Exception as error:  # noqa: BLE001
        con.execute("ROLLBACK")
        _common().log_exception("batch_category", error)
        return {"ok": False, "error": "db_write_failed"}
    finally:
        con.close()


def batch_content_rating(db_path: str, ids: list[str], level: str) -> dict[str, Any]:
    ids = _clean_ids(ids)
    if not ids:
        return {"ok": False, "error": "ids_required"}
    norm = str(level or "").strip().lower()
    if norm not in VALID_CONTENT_RATINGS:
        return {"ok": False, "error": "invalid_content_rating"}
    con = _open_write(db_path)
    try:
        con.execute("BEGIN IMMEDIATE")
        missing = _missing_ids(con, ids)
        now = _utc_now()
        updated: list[str] = []
        for offset in range(0, len(ids), 400):
            chunk = [aid for aid in ids[offset : offset + 400] if aid not in missing]
            if not chunk:
                continue
            ph = ",".join("?" * len(chunk))
            rows = con.execute(
                f"SELECT id, user_metadata FROM assets WHERE id IN ({ph})", chunk
            ).fetchall()
            for row in rows:
                aid = str(row[0])
                meta = _parse_meta(row[1])
                if norm:
                    meta[CONTENT_RATING_META] = norm
                else:
                    meta.pop(CONTENT_RATING_META, None)
                con.execute(
                    "UPDATE assets SET user_metadata = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(meta, ensure_ascii=False), now, aid),
                )
                updated.append(aid)
        con.execute("COMMIT")
        return {
            "ok": True,
            "content_rating": norm,
            "updated": updated,
            "updated_count": len(updated),
            "missing": sorted(missing),
        }
    except Exception as error:  # noqa: BLE001
        con.execute("ROLLBACK")
        _common().log_exception("batch_content_rating", error)
        return {"ok": False, "error": "db_write_failed"}
    finally:
        con.close()


def asset_db_exists(path: str) -> bool:
    return bool(path) and os.path.isfile(path)
