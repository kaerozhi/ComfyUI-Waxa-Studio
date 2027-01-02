"""Waxa Studio — SQLite Relational Data Layer (waxa_studio.db).

All media lives in ComfyUI's own asset library and is referenced solely by
``asset_id``. No standalone project folders are created on disk.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote

try:
    from .waxa_studio_schema import SCHEMA_SQL, revision_triggers_sql
except ImportError:  # standalone top-level import
    from waxa_studio_schema import SCHEMA_SQL, revision_triggers_sql  # type: ignore


def _revision_triggers_sql() -> list[str]:
    return revision_triggers_sql()

_INIT_LOCK = threading.Lock()
_INITIALIZED_PATH: str | None = None


def db_path() -> str:
    override = os.environ.get("WAXA_STUDIO_DB")
    if override:
        return os.path.abspath(override)
    base = _common().user_dir()
    return os.path.join(os.path.abspath(base), "default", "comfyui-waxa-tools", "waxa_studio.db")


def _ops_log(action: str, phase: str, **details: Any) -> None:
    """Best-effort append to the operation journal; must never mask the real error."""
    try:
        try:
            from . import waxa_ops
        except ImportError:
            import waxa_ops  # type: ignore
        waxa_ops.try_log_event(db_path(), waxa_ops.new_operation_id("waxa"), action, phase, **details)
    except Exception:  # noqa: BLE001 - audit must not block a write
        pass


def _apply_writable_pragmas(conn: sqlite3.Connection, *, set_wal: bool = False) -> None:
    """PRAGMAs for the plugin's own ``waxa_studio.db``.

    WAL lets the ComfyUI plugin process and the standalone process read/write
    the same file with far less lock contention; ``busy_timeout`` covers the
    remaining short waits; ``synchronous=NORMAL`` is safe under WAL and avoids
    an fsync on every commit.  Read-only connections and ComfyUI's own asset
    database are intentionally left untouched.
    """
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA synchronous=NORMAL")
    if set_wal:
        conn.execute("PRAGMA journal_mode=WAL")


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _version_sort_num(label: Any) -> int:
    """Numeric ordinal of a version label like ``v2`` / ``资产v3`` (0 when absent)."""
    match = re.search(r"(\d+)", str(label or ""))
    return int(match.group(1)) if match else 0


_STUDIO_TYPE_ALIASES = {"style": "style_ref"}


def _normalize_studio_asset_type(raw: Any, default: str = "character") -> str:
    """Normalize legacy asset type aliases (``style`` -> ``style_ref``)."""
    kind = str(raw or default).strip()[:20]
    return _STUDIO_TYPE_ALIASES.get(kind, kind)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", (text or "project").strip()).strip("_")
    return cleaned[:48] or _new_id("proj")


def _json_list(raw: str | None) -> list[Any]:
    try:
        val = json.loads(raw or "[]")
        return val if isinstance(val, list) else []
    except (TypeError, ValueError):
        return []


def _json_dict(raw: str | None) -> dict[str, Any]:
    try:
        val = json.loads(raw or "{}")
        return val if isinstance(val, dict) else {}
    except (TypeError, ValueError):
        return {}


def _readonly_uri(db_path: str) -> str:
    """Build a SQLite read-only URI that works with Windows drive letters."""

    try:
        from .waxa_sqlite import sqlite_readonly_uri
    except ImportError:  # standalone top-level import
        from waxa_sqlite import sqlite_readonly_uri  # type: ignore

    return sqlite_readonly_uri(db_path)


def _project_exists(conn: sqlite3.Connection, project_id: str) -> bool:
    row = conn.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone()
    return row is not None


def _episode_exists(conn: sqlite3.Connection, project_id: str, episode_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM episodes WHERE id = ? AND project_id = ?",
        (episode_id, project_id),
    ).fetchone()
    return row is not None


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    path = db_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    ensure_init(path)
    conn = sqlite3.connect(path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")
    _apply_writable_pragmas(conn)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_init(path: str | None = None) -> None:
    global _INITIALIZED_PATH
    target = path or db_path()
    if _INITIALIZED_PATH == target and os.path.exists(target):
        return
    with _INIT_LOCK:
        if _INITIALIZED_PATH == target and os.path.exists(target):
            return
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        conn = sqlite3.connect(target, timeout=30.0)
        _apply_writable_pragmas(conn, set_wal=True)
        try:
            conn.executescript(SCHEMA_SQL)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(shots)").fetchall()}
            if "scene" not in cols:
                conn.execute("ALTER TABLE shots ADD COLUMN scene TEXT NOT NULL DEFAULT 'SCN 1'")
            if "finalized" not in cols:
                conn.execute("ALTER TABLE shots ADD COLUMN finalized INTEGER NOT NULL DEFAULT 0")
            if "feedback" not in cols:
                conn.execute("ALTER TABLE shots ADD COLUMN feedback TEXT NOT NULL DEFAULT ''")
            pcols = {r[1] for r in conn.execute("PRAGMA table_info(projects)").fetchall()}
            if "aspect_ratio" not in pcols:
                conn.execute("ALTER TABLE projects ADD COLUMN aspect_ratio TEXT NOT NULL DEFAULT '16:9'")
            epcols = {r[1] for r in conn.execute("PRAGMA table_info(episodes)").fetchall()}
            for col_name, col_def in (
                ("publish_title", "TEXT NOT NULL DEFAULT ''"),
                ("publish_desc", "TEXT NOT NULL DEFAULT ''"),
                ("publish_tags", "TEXT NOT NULL DEFAULT ''"),
                ("covers_json", "TEXT NOT NULL DEFAULT '{}'"),
            ):
                if col_name not in epcols:
                    conn.execute(f"ALTER TABLE episodes ADD COLUMN {col_name} {col_def}")
            sacols = {r[1] for r in conn.execute("PRAGMA table_info(studio_assets)").fetchall()}
            if "parent_id" not in sacols:
                conn.execute("ALTER TABLE studio_assets ADD COLUMN parent_id TEXT NOT NULL DEFAULT ''")
            if "default_child_id" not in sacols:
                conn.execute(
                    "ALTER TABLE studio_assets ADD COLUMN default_child_id TEXT NOT NULL DEFAULT ''"
                )
            if "episode_id" not in sacols:
                conn.execute("ALTER TABLE studio_assets ADD COLUMN episode_id TEXT NOT NULL DEFAULT ''")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_studio_assets_ep ON studio_assets(project_id, episode_id)")
            cutcols = {r[1] for r in conn.execute("PRAGMA table_info(cuts)").fetchall()}
            if "versions_json" not in cutcols:
                conn.execute("ALTER TABLE cuts ADD COLUMN versions_json TEXT NOT NULL DEFAULT '[]'")
            twcols = {r[1] for r in conn.execute("PRAGMA table_info(tools_workflows)").fetchall()}
            if twcols and "cover_asset_id" not in twcols:
                conn.execute("ALTER TABLE tools_workflows ADD COLUMN cover_asset_id TEXT NOT NULL DEFAULT ''")
            shotcols = {r[1] for r in conn.execute("PRAGMA table_info(shots)").fetchall()}
            if shotcols and "long_take_group_id" not in shotcols:
                conn.execute("ALTER TABLE shots ADD COLUMN long_take_group_id TEXT NOT NULL DEFAULT ''")
            if shotcols and "splice_overlap_frames" not in shotcols:
                conn.execute("ALTER TABLE shots ADD COLUMN splice_overlap_frames INTEGER NOT NULL DEFAULT 1")
            tlcols = {r[1] for r in conn.execute("PRAGMA table_info(tools_loras)").fetchall()}
            if tlcols and "cover_path" not in tlcols:
                conn.execute("ALTER TABLE tools_loras ADD COLUMN cover_path TEXT NOT NULL DEFAULT ''")
            if tlcols and "meta_json" not in tlcols:
                conn.execute("ALTER TABLE tools_loras ADD COLUMN meta_json TEXT NOT NULL DEFAULT '{}'")
            conn.execute("UPDATE studio_assets SET type = 'style_ref' WHERE type = 'style'")
            conn.execute("UPDATE shots SET act = '第一幕' WHERE act IN ('起', 'ACT 1', '')")
            conn.execute(
                "INSERT OR IGNORE INTO project_revisions (project_id, revision, updated_at) "
                "SELECT id, 0, updated_at FROM projects"
            )
            for statement in _revision_triggers_sql():
                conn.execute(statement)
            conn.commit()
        finally:
            conn.close()
        _INITIALIZED_PATH = target


# ------------------------------------------------------------------ media lookup


def _common():
    try:
        from . import waxa_common
    except ImportError:
        import waxa_common  # type: ignore

    return waxa_common


def _projects_query():
    try:
        from . import waxa_projects_query
    except ImportError:
        import waxa_projects_query  # type: ignore

    return waxa_projects_query


def view_url(path: str) -> str | None:
    if not path:
        return None
    try:
        import folder_paths

        roots = {
            "output": folder_paths.get_output_directory(),
            "input": folder_paths.get_input_directory(),
            "temp": folder_paths.get_temp_directory(),
        }
    except Exception:  # noqa: BLE001
        roots = {"output": _common().output_dir()}
    target = os.path.normpath(os.path.abspath(path))
    for kind, root in roots.items():
        base = os.path.normpath(os.path.abspath(root))
        try:
            common = os.path.commonpath([os.path.normcase(base), os.path.normcase(target)])
        except ValueError:
            continue
        if common != os.path.normcase(base):
            continue
        relative = os.path.relpath(target, base)
        if relative == "." or relative.startswith(".."):
            continue
        subfolder, _, filename = relative.replace("\\", "/").rpartition("/")
        return (
            "/view?filename=" + quote(filename)
            + "&subfolder=" + quote(subfolder)
            + "&type=" + kind
        )
    try:
        from . import media_store
    except ImportError:
        try:
            import media_store  # type: ignore
        except Exception:  # noqa: BLE001
            return None
    return media_store.standalone_view_url(target)


def _record_asset_paths(mapping: dict[str, str]) -> None:
    """Persist changed ``asset_id -> path`` pairs so pruned rows stay linkable.

    Unchanged ids are filtered out before the UPSERT.  This function is for
    write paths and directory scans only; ordinary project/asset reads never
    call it.
    """
    items = [(str(k).strip(), os.path.abspath(str(v).strip())) for k, v in mapping.items() if k and v]
    if not items:
        return
    try:
        now_ts = time.time()
        with connect() as conn:
            current: dict[str, str] = {}
            for offset in range(0, len(items), 400):
                chunk = items[offset : offset + 400]
                ph = ",".join("?" * len(chunk))
                for row in conn.execute(
                    f"SELECT asset_id, path FROM asset_paths WHERE asset_id IN ({ph})",
                    [aid for aid, _path in chunk],
                ).fetchall():
                    current[str(row["asset_id"])] = str(row["path"] or "")
            changed = [
                (aid, path, now_ts)
                for aid, path in items
                if os.path.normcase(current.get(aid, "")) != os.path.normcase(path)
            ]
            if changed:
                conn.executemany(
                    "INSERT INTO asset_paths (asset_id, path, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(asset_id) DO UPDATE SET path=excluded.path, "
                    "updated_at=excluded.updated_at",
                    changed,
                )
    except Exception:  # noqa: BLE001
        pass


def resolve_media_map(
    asset_ids: list[str],
    *,
    persist: bool = False,
) -> dict[str, dict[str, Any]]:
    """Resolve media without mutating SQLite unless explicitly requested.

    Records are fetched through the shared short-lived cache (one connection,
    one pass); see the batch hydration section below.
    """

    ids = list(dict.fromkeys(str(i).strip() for i in asset_ids if str(i or "").strip()))
    if not ids:
        return {}
    records = _load_asset_records(ids)
    if persist:
        recorded = {
            aid: rec["path"]
            for aid, rec in records.items()
            if str(rec.get("path") or "").strip()
        }
        if recorded:
            _record_asset_paths(recorded)
    return _build_media_map(records, ids)


def _persist_asset_ids(asset_ids: list[str]) -> None:
    """Best-effort path snapshot for explicit write paths (never used by GET)."""

    ids = list(dict.fromkeys(str(aid or "").strip() for aid in asset_ids if str(aid or "").strip()))
    if not ids:
        return
    try:
        resolve_media_map(ids, persist=True)
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------ batch hydration
#
# Project detail previously opened ComfyUI's assets.db three times and scanned
# ``user_metadata`` twice (media rows, library version sets, unified attrs).
# The loader below opens a single read-only connection, reads rows + tags in
# one pass, and keeps a short-lived process cache keyed by the library marker
# (db path + main/WAL mtime) so a repeated open does not re-scan an unchanged
# asset library.  The cache is best-effort: a missing/unreadable library simply
# yields empty records, matching the old graceful fallback.

_ASSET_CACHE_LOCK = threading.Lock()
_ASSET_CACHE: dict[str, Any] = {"marker": "", "records": {}, "loaded_at": 0.0}
_ASSET_CACHE_TTL_SEC = 30.0


def _library_marker() -> str:
    try:
        return _projects_query().library_marker()
    except Exception:  # noqa: BLE001
        return ""


def _open_assets_ro() -> sqlite3.Connection | None:
    try:
        db_path_str = _common().assets_db_path()
        if not db_path_str or not os.path.exists(db_path_str):
            return None
        return _common().open_assets_ro(db_path_str)
    except Exception:  # noqa: BLE001
        return None


def _read_asset_rows(
    con: sqlite3.Connection, ids: list[str]
) -> dict[str, dict[str, Any]]:
    """Batch-read ``id -> {name, path, meta}`` rows in one pass."""
    rows: dict[str, dict[str, Any]] = {}
    for offset in range(0, len(ids), 500):
        chunk = ids[offset : offset + 500]
        ph = ",".join("?" * len(chunk))
        for row in con.execute(
            "select a.id, a.name, a.user_metadata, ac.path from assets a "
            f"join asset_contents ac on ac.id = a.content_id where a.id in ({ph})",
            chunk,
        ).fetchall():
            rows[str(row[0])] = {
                "name": str(row[1] or ""),
                "path": str(row[3] or ""),
                "meta": _json_dict(row[2]),
                "tags": [],
                "siblings": [],
                "members": [],
            }
    return rows


def _read_asset_tags(con: sqlite3.Connection, ids: list[str]) -> dict[str, list[str]]:
    tags_by_id: dict[str, list[str]] = {}
    try:
        for offset in range(0, len(ids), 400):
            chunk = ids[offset : offset + 400]
            ph = ",".join("?" * len(chunk))
            for row in con.execute(
                f"select asset_id, tag_name from asset_tags where asset_id in ({ph})", chunk
            ).fetchall():
                tname = str(row[1] or "").strip()
                if tname and tname != "missing" and not tname.startswith("waxa:"):
                    tags_by_id.setdefault(str(row[0]), []).append(tname)
    except sqlite3.OperationalError:
        # A legacy/synthetic library may not carry the asset_tags table.
        pass
    return tags_by_id


def _resolve_version_members(
    con: sqlite3.Connection,
    rows: dict[str, dict[str, Any]],
) -> None:
    """Populate ``members`` on every record that owns a library version set."""
    def _owner_sets() -> dict[str, str]:
        out: dict[str, str] = {}
        for aid, rec in rows.items():
            ver = rec["meta"].get("waxa_version")
            if isinstance(ver, dict) and ver.get("set"):
                out[aid] = str(ver["set"])
        return out

    set_by_asset = _owner_sets()
    set_ids = list(set(set_by_asset.values()))
    if not set_ids:
        return

    members_by_set: dict[str, list[dict[str, Any]]] = {}
    fcon = _open_flags_ro(con)
    if fcon is not None:
        try:
            for offset in range(0, len(set_ids), 200):
                chunk = set_ids[offset : offset + 200]
                ph = ",".join("?" * len(chunk))
                for row in fcon.execute(
                    "SELECT asset_id, name, version_index, version_main, created_at, version_set "
                    "FROM waxa_asset_mv "
                    f"WHERE is_missing = 0 AND version_set IN ({ph})",
                    chunk,
                ).fetchall():
                    sid = str(row[5] or "")
                    if not sid:
                        continue
                    members_by_set.setdefault(sid, []).append({
                        "asset_id": str(row[0]),
                        "name": str(row[1] or ""),
                        "index": int(row[2] or 0),
                        "main": bool(row[3]),
                        "created_at": str(row[4] or ""),
                    })
        except sqlite3.Error:
            members_by_set.clear()
        finally:
            fcon.close()

    remaining = [sid for sid in set_ids if sid not in members_by_set]
    for offset in range(0, len(remaining), 200):
        chunk = remaining[offset : offset + 200]
        ph = ",".join("?" * len(chunk))
        for row in con.execute(
            "select a.id, a.name, a.created_at, a.user_metadata, ac.path "
            "from assets a join asset_contents ac on ac.id = a.content_id "
            f"where ac.is_missing = 0 and json_valid(a.user_metadata) "
            f"and json_extract(a.user_metadata, '$.waxa_version.set') in ({ph})",
            chunk,
        ).fetchall():
            meta = _json_dict(row[3])
            ver = meta.get("waxa_version") or {}
            sid = str(ver.get("set") or "")
            if not sid:
                continue
            members_by_set.setdefault(sid, []).append({
                "asset_id": str(row[0]),
                "name": str(row[1] or ""),
                "index": int(ver.get("index") or 0),
                "main": bool(ver.get("main")),
                "created_at": str(row[2] or ""),
            })

    # Fetch member rows that were not part of the requested id set yet.
    member_ids = list(dict.fromkeys(
        m["asset_id"] for lst in members_by_set.values() for m in lst
    ))
    missing_member_ids = [mid for mid in member_ids if mid not in rows]
    if missing_member_ids:
        rows.update(_read_rows_and_tags(con, missing_member_ids))

    # Assign members to every row that carries a version set, including rows
    # that arrived only as another asset's sibling/version member.
    for aid, rec in rows.items():
        ver = rec["meta"].get("waxa_version")
        if isinstance(ver, dict) and ver.get("set"):
            rec["members"] = members_by_set.get(str(ver["set"]), [])


def _read_rows_and_tags(
    con: sqlite3.Connection, ids: list[str]
) -> dict[str, dict[str, Any]]:
    rows = _read_asset_rows(con, ids)
    tags_by_id = _read_asset_tags(con, ids)
    for aid, rec in rows.items():
        rec["tags"] = tags_by_id.get(aid, [])
    return rows


def _load_asset_records(asset_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Return cached merged records, fetching only the ids still missing."""
    clean = list(dict.fromkeys(str(aid).strip() for aid in asset_ids if str(aid or "").strip()))
    if not clean:
        return {}

    marker = _library_marker()
    now = time.time()
    with _ASSET_CACHE_LOCK:
        if (
            marker != _ASSET_CACHE["marker"]
            or now - _ASSET_CACHE["loaded_at"] > _ASSET_CACHE_TTL_SEC
        ):
            _ASSET_CACHE["marker"] = marker
            _ASSET_CACHE["records"] = {}
            _ASSET_CACHE["loaded_at"] = now
        records = _ASSET_CACHE["records"]
        needed = [aid for aid in clean if aid not in records]

        if needed and marker:
            con = _open_assets_ro()
            if con is not None:
                try:
                    rows = _read_rows_and_tags(con, needed)
                    sib_map = _sibling_asset_ids(con, needed)
                    for aid, rec in rows.items():
                        rec["siblings"] = sib_map.get(aid, [aid])
                    # Fetch sibling rows (same path) so attrs merge across them.
                    sibling_ids = list(dict.fromkeys(
                        s for sibs in sib_map.values() for s in sibs if s not in rows
                    ))
                    if sibling_ids:
                        rows.update(_read_rows_and_tags(con, sibling_ids))
                    _resolve_version_members(con, rows)
                    records.update(rows)
                except sqlite3.Error:
                    pass
                finally:
                    con.close()

        return dict(records)


def _media_from_record(
    rec: dict[str, Any], fallback_path: str, aid: str
) -> dict[str, Any]:
    row_path = str(rec.get("path") or "")
    fb_path = str(fallback_path or "")
    if row_path and os.path.isfile(row_path):
        path = row_path
    elif fb_path and os.path.isfile(fb_path):
        path = fb_path
    else:
        path = row_path or fb_path
    exists = bool(path) and os.path.isfile(path)
    ext = os.path.splitext(path)[1].lower()
    kind = "other"
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"):
        kind = "image"
    elif ext in (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"):
        kind = "video"
    elif ext in (".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"):
        kind = "audio"
    created_at = None
    if exists:
        try:
            created_at = os.path.getmtime(path)
        except OSError:
            created_at = None
    title = str(rec.get("meta", {}).get("waxa_title") or "")
    return {
        "id": aid,
        "name": title or rec.get("name") or os.path.basename(path) or aid,
        "path": path,
        "url": view_url(path) if exists else None,
        "thumb_url": f"/waxa/media/thumb?id={quote(aid)}&w=320" if exists else None,
        "kind": kind,
        "created_at": created_at,
        "missing": not exists,
    }


def _build_media_map(
    records: dict[str, dict[str, Any]], requested: list[str]
) -> dict[str, dict[str, Any]]:
    """Assemble the media map, replaying the local asset_paths fallback."""
    missing_ids = [
        aid
        for aid in requested
        if not os.path.isfile(str((records.get(aid) or {}).get("path") or ""))
    ]
    fallback_paths: dict[str, str] = {}
    if missing_ids:
        try:
            ph = ",".join("?" * len(missing_ids))
            with connect() as conn:
                for r in conn.execute(
                    f"SELECT asset_id, path FROM asset_paths WHERE asset_id IN ({ph})",
                    missing_ids,
                ).fetchall():
                    if r["path"]:
                        fallback_paths[str(r["asset_id"])] = str(r["path"])
        except Exception:  # noqa: BLE001
            pass

    out: dict[str, dict[str, Any]] = {}
    for aid in requested:
        rec = records.get(aid) or {"name": "", "path": "", "meta": {}, "tags": []}
        out[aid] = _media_from_record(rec, fallback_paths.get(aid, ""), aid)
    return out


def _build_attrs_map(
    records: dict[str, dict[str, Any]], requested: list[str]
) -> dict[str, dict[str, Any]]:
    """Merge unified title/description/tags across sibling rows (offline)."""
    result: dict[str, dict[str, Any]] = {}
    for aid in requested:
        rec = records.get(aid)
        if not rec:
            result[aid] = {"title": "", "description": "", "tags": []}
            continue
        title = ""
        desc = ""
        merged_tags: list[str] = []
        seen_tags: set[str] = set()
        for sid in rec.get("siblings") or [aid]:
            sib = records.get(sid) or {}
            meta = sib.get("meta") or {}
            if not title and meta.get("waxa_title"):
                title = str(meta["waxa_title"]).strip()
            if not desc and meta.get("waxa_description"):
                desc = str(meta["waxa_description"]).strip()
            for t in sib.get("tags") or []:
                if t not in seen_tags:
                    seen_tags.add(t)
                    merged_tags.append(t)
        result[aid] = {"title": title, "description": desc, "tags": merged_tags}
    return result


def _build_lib_versions(
    records: dict[str, dict[str, Any]], requested: list[str]
) -> dict[str, list[dict[str, Any]]]:
    """Assemble library version-set siblings with member media from records."""
    out: dict[str, list[dict[str, Any]]] = {}
    for aid in requested:
        rec = records.get(aid)
        if not rec:
            out[aid] = []
            continue
        members = sorted(
            rec.get("members") or [],
            key=lambda x: (x.get("index") or 999999, x.get("created_at") or ""),
        )
        out[aid] = []
        for m in members:
            mid = m["asset_id"]
            member_rec = records.get(mid)
            media = _media_from_record(
                member_rec or {"name": "", "path": "", "meta": {}, "tags": []},
                "",
                mid,
            ) if member_rec else None
            out[aid].append({**m, "media": media})
    return out


# ------------------------------------------------------------------ library version sets



def _open_flags_ro(con: sqlite3.Connection) -> sqlite3.Connection | None:
    """Open sibling waxa_asset_flags.db read-only if it exists beside con's main DB."""
    try:
        db_row = con.execute("PRAGMA database_list").fetchone()
        db_file = str(db_row[2] or "") if db_row and len(db_row) >= 3 else ""
    except sqlite3.Error:
        return None
    flags_path = os.path.join(os.path.dirname(db_file), "waxa_asset_flags.db") if db_file else ""
    if not flags_path or not os.path.exists(flags_path):
        return None
    try:
        return sqlite3.connect(f"file:{flags_path}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return None


def resolve_library_versions(asset_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Return ComfyUI library version-set siblings for each referenced asset_id."""
    clean = list(dict.fromkeys(str(i).strip() for i in asset_ids if str(i or "").strip()))
    if not clean:
        return {}
    records = _load_asset_records(clean)
    return _build_lib_versions(records, clean)


def _library_version_asset_ids(asset_id: str) -> list[str]:
    """Ordered asset ids in the same ComfyUI library version set (empty when ungrouped)."""
    aid = str(asset_id or "").strip()
    if not aid:
        return []
    try:
        members = resolve_library_versions([aid]).get(aid) or []
    except Exception:  # noqa: BLE001
        return []
    out: list[str] = []
    seen: set[str] = set()
    for member in members:
        mid = str((member or {}).get("asset_id") or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        out.append(mid)
    return out




# ------------------------------------------------------------------ studio assets (extracted to studio_assets_repo.py)

try:
    from .studio_assets_repo import (  # noqa: E402, F401
        _AUDIO_ASSET_TYPES,
        _STUDIO_TYPE_LABELS,
        add_studio_asset_version,
        asset_ids_referenced_outside_studio_asset,
        clear_studio_asset_default_child,
        copy_studio_asset,
        create_studio_asset,
        delete_studio_asset,
        extract_project_asset_refs_from_prompt,
        group_studio_assets,
        list_studio_asset_choices,
        list_studio_assets_structured,
        list_studio_audio_choices,
        merge_studio_assets,
        move_studio_asset,
        remove_studio_asset_version,
        resolve_studio_asset_media,
        set_studio_asset_default_child,
        studio_asset_media_ids,
        update_studio_asset,
    )
except ImportError:  # standalone top-level import
    from studio_assets_repo import (  # type: ignore  # noqa: E402, F401
        _AUDIO_ASSET_TYPES,
        _STUDIO_TYPE_LABELS,
        add_studio_asset_version,
        asset_ids_referenced_outside_studio_asset,
        clear_studio_asset_default_child,
        copy_studio_asset,
        create_studio_asset,
        delete_studio_asset,
        extract_project_asset_refs_from_prompt,
        group_studio_assets,
        list_studio_asset_choices,
        list_studio_assets_structured,
        list_studio_audio_choices,
        merge_studio_assets,
        move_studio_asset,
        remove_studio_asset_version,
        resolve_studio_asset_media,
        set_studio_asset_default_child,
        studio_asset_media_ids,
        update_studio_asset,
    )






# ------------------------------------------------------------------ directory sync & reconcile (extracted to studio_reconcile.py)

try:
    from .studio_reconcile import (  # noqa: E402, F401
        _CLIP_FILENAME_RE,
        _SYNC_MEDIA_EXTS,
        _SYNC_MIME_BY_EXT,
        _attach_reconciled_clip_in_tx,
        _candidate_episode_dirs,
        _comfy_path_is_indexed,
        _compensate_file_actions,
        _count_asset_references,
        _default_reconcile_move,
        _find_or_register_asset_id,
        _insert_reconciled_shot_in_tx,
        _log_operation,
        _operation_log_path,
        _ops_module,
        _retarget_asset_path_in_db,
        _rollback_normalized_files,
        _unique_dest_path,
        _update_studio_asset_path_in_tx,
        normalize_episode_filenames,
        parse_project_clip_filename,
        reconcile_episode,
        sync_episode_from_directory,
    )
except ImportError:  # standalone top-level import
    from studio_reconcile import (  # type: ignore  # noqa: E402, F401
        _CLIP_FILENAME_RE,
        _SYNC_MEDIA_EXTS,
        _SYNC_MIME_BY_EXT,
        _attach_reconciled_clip_in_tx,
        _candidate_episode_dirs,
        _comfy_path_is_indexed,
        _compensate_file_actions,
        _count_asset_references,
        _default_reconcile_move,
        _find_or_register_asset_id,
        _insert_reconciled_shot_in_tx,
        _log_operation,
        _operation_log_path,
        _ops_module,
        _retarget_asset_path_in_db,
        _rollback_normalized_files,
        _unique_dest_path,
        _update_studio_asset_path_in_tx,
        normalize_episode_filenames,
        parse_project_clip_filename,
        reconcile_episode,
        sync_episode_from_directory,
    )


# ------------------------------------------------------------------ documents, scripts & inspirations (extracted to studio_documents.py)

try:
    from .studio_documents import (  # noqa: E402, F401
        _inspiration_row_to_dict,
        _parse_script_items,
        _parse_seconds_value,
        _split_refs,
        create_document,
        create_document_slot,
        create_inspiration,
        delete_document,
        delete_document_slot,
        delete_inspiration,
        get_episode_production_plan,
        get_project_workspace_plan,
        import_storyboard_script,
        interpret_creation_intent,
        list_inspirations,
        promote_document_to_storyboard,
        promote_inspiration_to_project,
        update_document,
        update_document_slot,
    )
except ImportError:  # standalone top-level import
    from studio_documents import (  # type: ignore  # noqa: E402, F401
        _inspiration_row_to_dict,
        _parse_script_items,
        _parse_seconds_value,
        _split_refs,
        create_document,
        create_document_slot,
        create_inspiration,
        delete_document,
        delete_document_slot,
        delete_inspiration,
        get_episode_production_plan,
        get_project_workspace_plan,
        import_storyboard_script,
        interpret_creation_intent,
        list_inspirations,
        promote_document_to_storyboard,
        promote_inspiration_to_project,
        update_document,
        update_document_slot,
    )

# ------------------------------------------------------------------ projects domain (extracted to studio_db_projects.py)

try:
    from .studio_db_projects import (  # noqa: E402, F401
        AUTO_EPISODE_CHOICE,
        NEW_EPISODE_CHOICE,
        NEW_PROJECT_CHOICE,
        _create_project_in_tx,
        _resolve_or_create_episode_for_node,
        _resolve_or_create_project_for_node,
        create_episode,
        create_project,
        delete_episode,
        delete_episode_publication,
        delete_project,
        get_project_full,
        get_project_summary,
        list_episode_choices,
        list_episode_options,
        list_node_project_choices,
        list_project_choices,
        list_projects,
        parse_project_choice,
        resolve_node_save_target,
        save_episode_publication,
        update_episode,
        update_episode_publish,
        update_project,
    )
except ImportError:  # standalone top-level import
    from studio_db_projects import (  # type: ignore  # noqa: E402, F401
        AUTO_EPISODE_CHOICE,
        NEW_EPISODE_CHOICE,
        NEW_PROJECT_CHOICE,
        _create_project_in_tx,
        _resolve_or_create_episode_for_node,
        _resolve_or_create_project_for_node,
        create_episode,
        create_project,
        delete_episode,
        delete_episode_publication,
        delete_project,
        get_project_full,
        get_project_summary,
        list_episode_choices,
        list_episode_options,
        list_node_project_choices,
        list_project_choices,
        list_projects,
        parse_project_choice,
        resolve_node_save_target,
        save_episode_publication,
        update_episode,
        update_episode_publish,
        update_project,
    )


# ------------------------------------------------------------------ shots domain (extracted to studio_db_shots.py)

try:
    from .studio_db_shots import (  # noqa: E402, F401
        _CN_DIGITS,
        _CN_VALS,
        _add_shot_version_in_tx,
        _bump_act_label,
        _bump_label,
        _cleanup_singleton_long_takes,
        _group_match,
        _insert_shot_in_tx,
        _is_archive_act,
        _is_pristine_placeholder,
        _norm_act_label,
        _norm_scene_label,
        _parse_act_num,
        _parse_scene_num,
        _renumber_groups,
        _safe_path_segment,
        _shot_group_key,
        _split_at_shot_conn,
        _sync_library_version_group,
        _to_cn_num,
        add_shot_version,
        archive_group,
        archive_shots_batch,
        finalize_shots_batch,
        create_shot,
        delete_group,
        delete_shot,
        delete_shots_batch,
        dissolve_group,
        extract_long_take_tail,
        link_long_take,
        merge_shots_to_versions,
        place_shots,
        reorder_shots,
        replace_shot_asset,
        split_at_shot,
        unlink_long_take,
        update_shot,
    )
except ImportError:  # standalone top-level import
    from studio_db_shots import (  # type: ignore  # noqa: E402, F401
        _CN_DIGITS,
        _CN_VALS,
        _add_shot_version_in_tx,
        _bump_act_label,
        _bump_label,
        _cleanup_singleton_long_takes,
        _group_match,
        _insert_shot_in_tx,
        _is_archive_act,
        _is_pristine_placeholder,
        _norm_act_label,
        _norm_scene_label,
        _parse_act_num,
        _parse_scene_num,
        _renumber_groups,
        _safe_path_segment,
        _shot_group_key,
        _split_at_shot_conn,
        _sync_library_version_group,
        _to_cn_num,
        add_shot_version,
        archive_group,
        archive_shots_batch,
        finalize_shots_batch,
        create_shot,
        delete_group,
        delete_shot,
        delete_shots_batch,
        dissolve_group,
        extract_long_take_tail,
        link_long_take,
        merge_shots_to_versions,
        place_shots,
        reorder_shots,
        replace_shot_asset,
        split_at_shot,
        unlink_long_take,
        update_shot,
    )


# ------------------------------------------------------------------ assets domain (extracted to studio_db_assets.py)

try:
    from .studio_db_assets import (  # noqa: E402, F401
        _chunked,
        _expand_sibling_asset_ids,
        _sibling_asset_ids,
        _sibling_asset_ids_by_path,
        asset_ids_in_episode,
        asset_ids_in_other_episodes,
        asset_ids_in_other_projects,
        attach_asset_from_node,
        attach_node_saved_asset,
        get_asset_attrs_map,
        join_asset_versions,
        projects_for_asset,
        scoped_asset_ids,
        set_asset_title_description,
        sync_asset_attrs,
        sync_shot_attrs_from_asset,
    )
except ImportError:  # standalone top-level import
    from studio_db_assets import (  # type: ignore  # noqa: E402, F401
        _chunked,
        _expand_sibling_asset_ids,
        _sibling_asset_ids,
        _sibling_asset_ids_by_path,
        asset_ids_in_episode,
        asset_ids_in_other_episodes,
        asset_ids_in_other_projects,
        attach_asset_from_node,
        attach_node_saved_asset,
        get_asset_attrs_map,
        join_asset_versions,
        projects_for_asset,
        scoped_asset_ids,
        set_asset_title_description,
        sync_asset_attrs,
        sync_shot_attrs_from_asset,
    )


# ------------------------------------------------------------------ cuts domain (extracted to studio_db_cuts.py)

try:
    from .studio_db_cuts import (  # noqa: E402, F401
        _AUDIO_CUE_ROLES,
        _AUDIO_CUE_SCOPES,
        _CUT_AUDIO_EXTS,
        _CUT_FILENAME_RE,
        _CUT_PREFIX_VER_RE,
        _CUT_VIDEO_EXTS,
        _episode_cuts_dirs,
        _insert_cut_in_tx,
        add_episode_audio_cue,
        confirm_scanned_cuts,
        delete_cut,
        delete_episode_audio_cue,
        parse_cut_filename,
        parse_cut_version_group,
        record_cut,
        reserve_episode_cut_path,
        scan_episode_cuts_directory,
        set_cut_active_version,
        sync_project_cuts_from_directory,
    )
except ImportError:  # standalone top-level import
    from studio_db_cuts import (  # type: ignore  # noqa: E402, F401
        _AUDIO_CUE_ROLES,
        _AUDIO_CUE_SCOPES,
        _CUT_AUDIO_EXTS,
        _CUT_FILENAME_RE,
        _CUT_PREFIX_VER_RE,
        _CUT_VIDEO_EXTS,
        _episode_cuts_dirs,
        _insert_cut_in_tx,
        add_episode_audio_cue,
        confirm_scanned_cuts,
        delete_cut,
        delete_episode_audio_cue,
        parse_cut_filename,
        parse_cut_version_group,
        record_cut,
        reserve_episode_cut_path,
        scan_episode_cuts_directory,
        set_cut_active_version,
        sync_project_cuts_from_directory,
    )

