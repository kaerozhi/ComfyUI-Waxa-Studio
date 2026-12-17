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
    try:
        import folder_paths

        base = folder_paths.get_user_directory()
    except Exception:  # noqa: BLE001
        base = os.path.expanduser("~")
    return os.path.join(os.path.abspath(base), "default", "comfyui-waxa-tools", "waxa_studio.db")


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


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    path = db_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    ensure_init(path)
    conn = sqlite3.connect(path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")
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
        try:
            conn.executescript(SCHEMA_SQL)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(shots)").fetchall()}
            if "scene" not in cols:
                conn.execute("ALTER TABLE shots ADD COLUMN scene TEXT NOT NULL DEFAULT 'SCN 1'")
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
    """Resolve media without mutating SQLite unless explicitly requested."""

    ids = list(dict.fromkeys(str(i).strip() for i in asset_ids if str(i or "").strip()))
    if not ids:
        return {}
    try:
        rows = _common().asset_rows(ids)
    except Exception:  # noqa: BLE001
        rows = {}
    recorded: dict[str, str] = {}
    for aid in ids:
        p = str((rows.get(aid) or {}).get("path") or "").strip()
        if p:
            recorded[aid] = p
    if persist and recorded:
        _record_asset_paths(recorded)

    missing_ids = [aid for aid in ids if not (rows.get(aid) or {}).get("path")]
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
    for aid in ids:
        row = rows.get(aid) or {}
        path = str(row.get("path") or fallback_paths.get(aid) or "")
        exists = bool(path) and os.path.isfile(path)
        ext = os.path.splitext(path)[1].lower()
        kind = "other"
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"):
            kind = "image"
        elif ext in (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"):
            kind = "video"
        elif ext in (".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"):
            kind = "audio"
        created_at = row.get("created_at")
        if created_at is None and exists:
            try:
                created_at = os.path.getmtime(path)
            except OSError:
                created_at = None
        out[aid] = {
            "id": aid,
            "name": row.get("title") or row.get("name") or os.path.basename(path) or aid,
            "path": path,
            "url": view_url(path) if exists else None,
            "thumb_url": f"/waxa/media/thumb?id={quote(aid)}&w=320" if exists else None,
            "kind": kind,
            "created_at": created_at,
            "missing": not exists,
        }
    return out


def _persist_asset_ids(asset_ids: list[str]) -> None:
    """Best-effort path snapshot for explicit write paths (never used by GET)."""

    ids = list(dict.fromkeys(str(aid or "").strip() for aid in asset_ids if str(aid or "").strip()))
    if not ids:
        return
    try:
        resolve_media_map(ids, persist=True)
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------ projects


def list_projects(include_archived: bool = False) -> list[dict[str, Any]]:
    lifecycle_clause = "" if include_archived else "WHERE p.lifecycle != 'archived'"
    ep_active = "" if include_archived else " AND e.lifecycle != 'archived'"
    shot_active = "" if include_archived else " AND s.lifecycle != 'archived'"
    asset_active = "" if include_archived else " AND a.lifecycle != 'archived'"
    with connect() as conn:
        rows = conn.execute(
            f"""
            SELECT p.*,
                   (SELECT COUNT(*) FROM episodes e WHERE e.project_id = p.id{ep_active}) AS ep_count,
                   (SELECT COUNT(*) FROM shots s WHERE s.project_id = p.id{shot_active}) AS shot_count,
                   (SELECT COUNT(*) FROM studio_assets a WHERE a.project_id = p.id{asset_active}) AS asset_count
              FROM projects p
             {lifecycle_clause}
             ORDER BY p.updated_at DESC, p.created_at DESC
            """
        ).fetchall()
        fallback_covers: dict[str, str] = {}
        for r in rows:
            if r["cover_asset_id"]:
                continue
            cover_active = "" if include_archived else " AND s.lifecycle != 'archived' AND e.lifecycle != 'archived'"
            shot_row = conn.execute(
                f"""
                SELECT s.asset_id
                  FROM shots s
                  JOIN episodes e ON e.id = s.episode_id
                 WHERE s.project_id = ?
                   {cover_active}
                   AND s.asset_id != ''
                 ORDER BY e.updated_at DESC, e.sort_order ASC, s.timeline_order ASC, s.created_at ASC
                 LIMIT 1
                """,
                (r["id"],),
            ).fetchone()
            if shot_row and shot_row["asset_id"]:
                fallback_covers[r["id"]] = str(shot_row["asset_id"])
    cover_ids = list({
        *[r["cover_asset_id"] for r in rows if r["cover_asset_id"]],
        *fallback_covers.values(),
    })
    media = resolve_media_map(cover_ids)
    result: list[dict[str, Any]] = []
    for r in rows:
        cid = r["cover_asset_id"] or fallback_covers.get(r["id"], "")
        result.append({
            "id": r["id"],
            "title": r["title"],
            "slug": r["slug"],
            "category": r["category"],
            "genre": r["genre"],
            "style": r["style"],
            "description": r["description"],
            "tags": _json_list(r["tags_json"]),
            "cover_asset_id": cid,
            "cover": media.get(cid),
            "aspect_ratio": (r["aspect_ratio"] if "aspect_ratio" in r.keys() else "16:9") or "16:9",
            "lifecycle": (r["lifecycle"] if "lifecycle" in r.keys() else "active") or "active",
            "episode_count": int(r["ep_count"] or 0),
            "shot_count": int(r["shot_count"] or 0),
            "asset_count": int(r["asset_count"] or 0),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        })
    return result


def get_project_summary(project_id: str) -> dict[str, Any] | None:
    """Cheap project overview used by live-sync polling and pickers."""

    pq = _projects_query()
    with connect() as conn:
        return pq.get_project_summary(conn, project_id)


def create_project(payload: dict[str, Any]) -> dict[str, Any]:
    now = _now()
    pid = _new_id("proj")
    title = str(payload.get("title") or "").strip()[:120] or "未命名项目"
    category = str(payload.get("category") or "系列短片").strip()[:40]
    genre = str(payload.get("genre") or "剧情").strip()[:40]
    style = str(payload.get("style") or "电影写实").strip()[:60]
    description = str(payload.get("description") or "").strip()[:1000]
    tags = [str(t).strip() for t in (payload.get("tags") or []) if str(t).strip()][:20]
    cover_id = str(payload.get("cover_asset_id") or "").strip()
    aspect = str(payload.get("aspect_ratio") or "16:9").strip()
    first_episode_title = str(payload.get("first_episode_title") or "").strip()[:120] or "第一集"
    if aspect not in {"16:9", "9:16", "4:3", "3:4", "1:1"}:
        aspect = "16:9"

    with connect() as conn:
        conn.execute(
            """INSERT INTO projects
               (id, title, slug, category, genre, style, description, tags_json, cover_asset_id, aspect_ratio, lifecycle, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)""",
            (pid, title, _slugify(title), category, genre, style, description, json.dumps(tags, ensure_ascii=False), cover_id, aspect, now, now),
        )
        ep_id = _new_id("ep")
        conn.execute(
            """INSERT INTO episodes
               (id, project_id, code, kind, sort_order, title, synopsis, lifecycle, created_at, updated_at)
               VALUES (?, ?, 'EP01', 'episode', 1, ?, '', 'active', ?, ?)""",
            (ep_id, pid, first_episode_title, now, now),
        )
    if cover_id:
        _persist_asset_ids([cover_id])
    return get_project_full(pid) or {"id": pid, "title": title}


def update_project(project_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    now = _now()
    with connect() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            return None
        title = str(payload["title"]).strip()[:120] if "title" in payload else row["title"]
        category = str(payload["category"]).strip()[:40] if "category" in payload else row["category"]
        genre = str(payload["genre"]).strip()[:40] if "genre" in payload else row["genre"]
        style = str(payload["style"]).strip()[:60] if "style" in payload else row["style"]
        description = str(payload["description"]).strip()[:1000] if "description" in payload else row["description"]
        cover_id = str(payload["cover_asset_id"]).strip() if "cover_asset_id" in payload else row["cover_asset_id"]
        cur_aspect = row["aspect_ratio"] if "aspect_ratio" in row.keys() else "16:9"
        aspect = str(payload["aspect_ratio"]).strip() if "aspect_ratio" in payload else cur_aspect
        if aspect not in {"16:9", "9:16", "4:3", "3:4", "1:1"}:
            aspect = cur_aspect or "16:9"
        cur_lifecycle = (row["lifecycle"] if "lifecycle" in row.keys() else "active") or "active"
        lifecycle = cur_lifecycle
        if "lifecycle" in payload:
            candidate = str(payload["lifecycle"] or "").strip().lower()
            if candidate in {"active", "archived"}:
                lifecycle = candidate
        tags_json = (
            json.dumps([str(t).strip() for t in (payload.get("tags") or []) if str(t).strip()][:20], ensure_ascii=False)
            if "tags" in payload
            else row["tags_json"]
        )
        conn.execute(
            """UPDATE projects
                  SET title=?, slug=?, category=?, genre=?, style=?, description=?, tags_json=?, cover_asset_id=?, aspect_ratio=?, lifecycle=?, updated_at=?
                WHERE id=?""",
            (title or "未命名项目", _slugify(title or "未命名项目"), category, genre, style, description, tags_json, cover_id, aspect, lifecycle, now, project_id),
        )
    if cover_id:
        _persist_asset_ids([cover_id])
    return get_project_full(project_id)


def delete_project(project_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        return cur.rowcount > 0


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
    try:
        db_path_str = _common().assets_db_path()
        if not os.path.exists(db_path_str):
            return {}
        con = _common().open_assets_ro(db_path_str)
    except Exception:  # noqa: BLE001
        return {}

    try:
        set_by_asset: dict[str, str] = {}
        for offset in range(0, len(clean), 500):
            chunk = clean[offset : offset + 500]
            ph = ",".join("?" * len(chunk))
            for row in con.execute(
                f"select id, user_metadata from assets where id in ({ph})",
                chunk,
            ).fetchall():
                meta = _json_dict(row[1])
                ver = meta.get("waxa_version")
                if isinstance(ver, dict) and ver.get("set"):
                    set_by_asset[str(row[0])] = str(ver["set"])

        set_ids = list(set(set_by_asset.values()))
        if not set_ids:
            return {}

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
                pass
            finally:
                fcon.close()
        remaining_set_ids = [sid for sid in set_ids if sid not in members_by_set]
        for offset in range(0, len(remaining_set_ids), 200):
            chunk = remaining_set_ids[offset : offset + 200]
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
    except Exception:  # noqa: BLE001
        return {}
    finally:
        con.close()

    all_member_ids = [
        m["asset_id"]
        for lst in members_by_set.values()
        for m in lst
    ]
    media_map = resolve_media_map(all_member_ids)
    out: dict[str, list[dict[str, Any]]] = {}
    for aid, sid in set_by_asset.items():
        lst = sorted(
            members_by_set.get(sid, []),
            key=lambda x: (x["index"] or 999999, x["created_at"]),
        )
        out[aid] = [
            {**m, "media": media_map.get(m["asset_id"])}
            for m in lst
        ]
    return out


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


def get_project_full(
    project_id: str, include_archived: bool = False, episode_id: str = ""
) -> dict[str, Any] | None:
    with connect() as conn:
        proj = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            return None
        revision = _projects_query().project_revision(conn, project_id)
        signature = _projects_query().project_signature(
            conn, project_id, revision=revision
        )
        episodes = conn.execute(
            "SELECT * FROM episodes WHERE project_id = ? ORDER BY sort_order ASC, created_at ASC",
            (project_id,),
        ).fetchall()
        ep_stats: dict[str, dict[str, Any]] = {}
        for er in conn.execute(
            "SELECT episode_id, COUNT(*) AS cnt, COALESCE(SUM(seconds), 0) AS total_sec "
            "FROM shots WHERE project_id = ? AND lifecycle != 'archived' GROUP BY episode_id",
            (project_id,),
        ).fetchall():
            ep_stats[str(er["episode_id"])] = {
                "shot_count": int(er["cnt"] or 0),
                "total_seconds": float(er["total_sec"] or 0.0),
            }
        target_ep_id = str(episode_id or "").strip()
        if target_ep_id == "__auto__":
            active_eps = [e for e in episodes if (e["lifecycle"] if "lifecycle" in e.keys() else "active") != "archived"]
            pick = active_eps[0] if active_eps else (episodes[0] if episodes else None)
            target_ep_id = str(pick["id"]) if pick else ""
        if target_ep_id:
            shots = conn.execute(
                "SELECT * FROM shots WHERE project_id = ? AND episode_id = ? ORDER BY timeline_order ASC, created_at ASC",
                (project_id, target_ep_id),
            ).fetchall()
        else:
            shots = conn.execute(
                "SELECT * FROM shots WHERE project_id = ? ORDER BY episode_id ASC, timeline_order ASC, created_at ASC",
                (project_id,),
            ).fetchall()
        shot_ids = [s["id"] for s in shots]
        versions_by_shot: dict[str, list[dict[str, Any]]] = {}
        refs_by_shot: dict[str, list[str]] = {}
        if shot_ids:
            ph = ",".join("?" * len(shot_ids))
            for v in conn.execute(
                f"SELECT * FROM shot_versions WHERE shot_id IN ({ph}) ORDER BY created_at DESC",
                shot_ids,
            ).fetchall():
                versions_by_shot.setdefault(v["shot_id"], []).append({
                    "id": v["id"],
                    "version": v["version"],
                    "asset_id": v["asset_id"],
                    "feedback": v["feedback"],
                    "workflow_name": v["workflow_name"],
                    "created_at": v["created_at"],
                })
            for ref in conn.execute(
                f"SELECT * FROM shot_asset_refs WHERE shot_id IN ({ph}) ORDER BY sort_order ASC",
                shot_ids,
            ).fetchall():
                refs_by_shot.setdefault(ref["shot_id"], []).append(ref["studio_asset_id"])

        asset_lifecycle = "" if include_archived else " AND lifecycle != 'archived'"
        assets = conn.execute(
            "SELECT * FROM studio_assets WHERE project_id = ?"
            f"{asset_lifecycle} ORDER BY type ASC, created_at ASC",
            (project_id,),
        ).fetchall()
        asset_ids = [a["id"] for a in assets]
        av_by_asset: dict[str, list[dict[str, Any]]] = {}
        if asset_ids:
            ph = ",".join("?" * len(asset_ids))
            for av in conn.execute(
                f"SELECT * FROM studio_asset_versions WHERE studio_asset_id IN ({ph}) ORDER BY created_at DESC",
                asset_ids,
            ).fetchall():
                av_by_asset.setdefault(av["studio_asset_id"], []).append({
                    "id": av["id"],
                    "state_label": av["state_label"],
                    "version": av["version"],
                    "asset_id": av["asset_id"],
                    "notes": av["notes"],
                    "created_at": av["created_at"],
                })
            # created_at has one-second resolution; keep batches created in one
            # transaction (e.g. imported library version sets) in vN..v1 order.
            for av_list in av_by_asset.values():
                av_list.sort(
                    key=lambda row: (
                        str(row.get("created_at") or ""),
                        _version_sort_num(row.get("version")),
                    ),
                    reverse=True,
                )

        cuts = conn.execute(
            "SELECT * FROM cuts WHERE project_id = ? ORDER BY updated_at DESC",
            (project_id,),
        ).fetchall()
        pubs_by_ep: dict[str, list[dict[str, Any]]] = {}
        for pub in conn.execute(
            "SELECT * FROM episode_publications WHERE project_id = ? ORDER BY updated_at DESC, created_at DESC",
            (project_id,),
        ).fetchall():
            pubs_by_ep.setdefault(str(pub["episode_id"]), []).append(dict(pub))

        audio_cues = conn.execute(
            "SELECT * FROM episode_audio_cues WHERE project_id = ? ORDER BY created_at ASC",
            (project_id,),
        ).fetchall()

        document_lifecycle = "" if include_archived else " AND lifecycle != 'archived'"
        documents = conn.execute(
            "SELECT * FROM studio_documents WHERE project_id = ?"
            f"{document_lifecycle} ORDER BY sort_order ASC, created_at ASC",
            (project_id,),
        ).fetchall()
        doc_slots_by_doc: dict[str, list[dict[str, Any]]] = {}
        for sl in conn.execute(
            "SELECT * FROM document_slots WHERE project_id = ? ORDER BY sort_order ASC, created_at ASC",
            (project_id,),
        ).fetchall():
            doc_slots_by_doc.setdefault(str(sl["document_id"]), []).append(dict(sl))

    # Batch resolve all ComfyUI asset_ids
    sa_active_by_id = {str(a["id"]): str(a["active_asset_id"] or "") for a in assets}
    all_media_ids: list[str] = []
    if proj["cover_asset_id"]:
        all_media_ids.append(proj["cover_asset_id"])
    ep_covers_raw: dict[str, dict[str, Any]] = {}
    for e in episodes:
        cdict = _json_dict(e["covers_json"] if "covers_json" in e.keys() else "{}")
        ep_covers_raw[str(e["id"])] = cdict
        for ratio_val in cdict.values():
            aid = str(ratio_val.get("asset_id") if isinstance(ratio_val, dict) else (ratio_val or "")).strip()
            if aid:
                all_media_ids.append(aid)
    for s in shots:
        if s["asset_id"]:
            all_media_ids.append(s["asset_id"])
        for v in versions_by_shot.get(s["id"], []):
            if v["asset_id"]:
                all_media_ids.append(v["asset_id"])
    for a in assets:
        if a["active_asset_id"]:
            all_media_ids.append(a["active_asset_id"])
        for av in av_by_asset.get(a["id"], []):
            if av["asset_id"]:
                all_media_ids.append(av["asset_id"])
    for c in cuts:
        if c["output_asset_id"]:
            all_media_ids.append(c["output_asset_id"])
    for cue in audio_cues:
        aid = str(cue["asset_id"] or "") or sa_active_by_id.get(str(cue["studio_asset_id"] or ""), "")
        if aid:
            all_media_ids.append(aid)
    for sl_list in doc_slots_by_doc.values():
        for sl in sl_list:
            if sl.get("asset_id"):
                all_media_ids.append(str(sl["asset_id"]))

    media = resolve_media_map(all_media_ids)
    studio_lib_ids: list[str] = []
    for a in assets:
        if a["active_asset_id"]:
            studio_lib_ids.append(str(a["active_asset_id"]))
        for av in av_by_asset.get(a["id"], []):
            if av.get("asset_id"):
                studio_lib_ids.append(str(av["asset_id"]))
    lib_versions = resolve_library_versions(
        [s["asset_id"] for s in shots if s["asset_id"]] + studio_lib_ids
    )
    shot_attrs = get_asset_attrs_map([s["asset_id"] for s in shots if s["asset_id"]])

    return {
        "id": proj["id"],
        "title": proj["title"],
        "slug": proj["slug"],
        "category": proj["category"],
        "genre": proj["genre"],
        "style": proj["style"],
        "description": proj["description"],
        "tags": _json_list(proj["tags_json"]),
        "cover_asset_id": proj["cover_asset_id"],
        "cover": media.get(proj["cover_asset_id"] or ""),
        "aspect_ratio": (proj["aspect_ratio"] if "aspect_ratio" in proj.keys() else "16:9") or "16:9",
        "lifecycle": (proj["lifecycle"] if "lifecycle" in proj.keys() else "active") or "active",
        "created_at": proj["created_at"],
        "updated_at": proj["updated_at"],
        "revision": revision,
        "signature": signature,
        "loaded_episode_id": target_ep_id,
        "episodes": [
            {
                "id": e["id"],
                "code": e["code"],
                "kind": e["kind"],
                "sort_order": e["sort_order"],
                "title": e["title"],
                "synopsis": e["synopsis"],
                "lifecycle": (e["lifecycle"] if "lifecycle" in e.keys() else "active") or "active",
                "shot_count": ep_stats.get(str(e["id"]), {}).get("shot_count", 0),
                "total_seconds": ep_stats.get(str(e["id"]), {}).get("total_seconds", 0.0),
                "acts": _json_dict(e["acts_json"]),
                "timeline": _json_dict(e["timeline_json"]),
                "publish_title": (e["publish_title"] if "publish_title" in e.keys() else "") or "",
                "publish_desc": (e["publish_desc"] if "publish_desc" in e.keys() else "") or "",
                "publish_tags": (e["publish_tags"] if "publish_tags" in e.keys() else "") or "",
                "covers": {
                    ratio: {
                        "asset_id": str(val.get("asset_id") if isinstance(val, dict) else (val or "")).strip(),
                        "media": media.get(str(val.get("asset_id") if isinstance(val, dict) else (val or "")).strip()),
                    }
                    for ratio, val in ep_covers_raw.get(str(e["id"]), {}).items()
                    if str(val.get("asset_id") if isinstance(val, dict) else (val or "")).strip()
                },
                "publications": pubs_by_ep.get(str(e["id"]), []),
            }
            for e in episodes
        ],
        "shots": [
            {
                "id": s["id"],
                "episode_id": s["episode_id"],
                "timeline_order": s["timeline_order"],
                "code": s["code"],
                "act": s["act"] or "第一幕",
                "scene": (s["scene"] if "scene" in s.keys() and s["scene"] else "SCN 1"),
                "title": (
                    (shot_attrs.get(s["asset_id"] or "", {}).get("title") or s["title"])
                    if (not s["title"] or str(s["title"]).startswith(("Clip ", "镜头 ", "空镜")))
                    else s["title"]
                ),
                "shot_size": s["shot_size"],
                "camera_move": s["camera_move"],
                "seconds": float(s["seconds"] or 5.0),
                "trim_in_sec": float(s["trim_in_sec"] or 0.0),
                "trim_out_sec": float(s["trim_out_sec"] or 0.0),
                "prompt": s["prompt"] or shot_attrs.get(s["asset_id"] or "", {}).get("description", ""),
                "description": shot_attrs.get(s["asset_id"] or "", {}).get("description", "") or s["prompt"] or "",
                "tags": shot_attrs.get(s["asset_id"] or "", {}).get("tags", []),
                "dialogue_sfx": s["dialogue_sfx"],
                "active_version_id": s["active_version_id"],
                "asset_id": s["asset_id"],
                "lifecycle": s["lifecycle"] or "active",
                "media": media.get(s["asset_id"] or ""),
                "versions": [
                    {**v, "media": media.get(v["asset_id"] or "")}
                    for v in versions_by_shot.get(s["id"], [])
                ],
                "library_versions": lib_versions.get(s["asset_id"] or "", []),
                "asset_refs": refs_by_shot.get(s["id"], []),
            }
            for s in shots
        ],
        "assets": [
            {
                "id": a["id"],
                "type": a["type"],
                "name": a["name"],
                "summary": a["summary"],
                "appearance_prompt": a["appearance_prompt"],
                "active_asset_id": a["active_asset_id"],
                "parent_id": (a["parent_id"] if "parent_id" in a.keys() else "") or "",
                "default_child_id": (
                    a["default_child_id"] if "default_child_id" in a.keys() else ""
                ) or "",
                "lifecycle": (a["lifecycle"] if "lifecycle" in a.keys() else "active") or "active",
                "media": media.get(a["active_asset_id"] or ""),
                "versions": [
                    {**av, "media": media.get(av["asset_id"] or "")}
                    for av in av_by_asset.get(a["id"], [])
                ],
                "library_versions": lib_versions.get(str(a["active_asset_id"] or ""), []),
            }
            for a in assets
        ],
        "cuts": [
            {
                "id": c["id"],
                "episode_id": c["episode_id"],
                "title": c["title"],
                "stage": c["stage"],
                "output_asset_id": c["output_asset_id"],
                "media": media.get(c["output_asset_id"] or ""),
                "duration_sec": float(c["duration_sec"] or 0.0),
                "notes": c["notes"],
                "created_at": c["created_at"],
            }
            for c in cuts
        ],
        "audio_cues": [
            {
                "id": cue["id"],
                "episode_id": cue["episode_id"],
                "scope_type": cue["scope_type"],
                "scope_key": cue["scope_key"],
                "role": cue["role"],
                "studio_asset_id": cue["studio_asset_id"],
                "asset_id": str(cue["asset_id"] or "") or sa_active_by_id.get(str(cue["studio_asset_id"] or ""), ""),
                "title": cue["title"],
                "volume": float(cue["volume"] if cue["volume"] is not None else 1.0),
                "notes": cue["notes"],
                "created_at": cue["created_at"],
                "media": media.get(
                    str(cue["asset_id"] or "") or sa_active_by_id.get(str(cue["studio_asset_id"] or ""), "")
                ),
            }
            for cue in audio_cues
        ],
        "documents": [
            {
                "id": d["id"],
                "episode_id": d["episode_id"],
                "kind": d["kind"],
                "sort_order": d["sort_order"],
                "title": d["title"],
                "content": d["content"],
                "tags": _json_list(d["tags_json"]),
                "created_at": d["created_at"],
                "updated_at": d["updated_at"],
                "slots": [
                    {
                        "id": sl["id"],
                        "document_id": sl["document_id"],
                        "sort_order": sl["sort_order"],
                        "title": sl["title"],
                        "kind": sl["kind"],
                        "prompt": sl["prompt"],
                        "ref_asset_ids": _json_list(sl["ref_asset_ids_json"]),
                        "asset_id": sl["asset_id"],
                        "notes": sl["notes"],
                        "media": media.get(sl["asset_id"] or ""),
                    }
                    for sl in doc_slots_by_doc.get(str(d["id"]), [])
                ],
            }
            for d in documents
        ],
    }


# ------------------------------------------------------------------ episodes


def create_episode(project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    now = _now()
    eid = _new_id("ep")
    with connect() as conn:
        row = conn.execute("SELECT MAX(sort_order) AS m FROM episodes WHERE project_id = ?", (project_id,)).fetchone()
        next_order = int((row["m"] if row and row["m"] is not None else 0)) + 1
        code = str(payload.get("code") or f"EP{next_order:02d}").strip()[:20]
        title = str(payload.get("title") or f"第{next_order}集").strip()[:120]
        kind = str(payload.get("kind") or "episode").strip()[:20]
        synopsis = str(payload.get("synopsis") or "").strip()[:1000]
        conn.execute(
            """INSERT INTO episodes
               (id, project_id, code, kind, sort_order, title, synopsis, lifecycle, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)""",
            (eid, project_id, code, kind, next_order, title, synopsis, now, now),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return {"id": eid, "code": code, "kind": kind, "sort_order": next_order, "title": title, "synopsis": synopsis}


def update_episode(project_id: str, episode_id: str, payload: dict[str, Any]) -> bool:
    now = _now()
    with connect() as conn:
        row = conn.execute("SELECT * FROM episodes WHERE id = ? AND project_id = ?", (episode_id, project_id)).fetchone()
        if not row:
            return False
        code = str(payload["code"]).strip()[:20] if "code" in payload else row["code"]
        title = str(payload["title"]).strip()[:120] if "title" in payload else row["title"]
        kind = str(payload["kind"]).strip()[:20] if "kind" in payload else row["kind"]
        synopsis = str(payload["synopsis"]).strip()[:1000] if "synopsis" in payload else row["synopsis"]
        lifecycle = row["lifecycle"] or "active"
        if "lifecycle" in payload:
            lc = str(payload["lifecycle"] or "").strip().lower()
            if lc in ("active", "archived"):
                lifecycle = lc
        sort_order = row["sort_order"]
        if "sort_order" in payload and payload["sort_order"] is not None:
            try:
                sort_order = max(1, int(payload["sort_order"]))
            except (TypeError, ValueError):
                pass
        conn.execute(
            "UPDATE episodes SET code=?, title=?, kind=?, sort_order=?, synopsis=?, lifecycle=?, updated_at=? WHERE id=?",
            (code, title, kind, sort_order, synopsis, lifecycle, now, episode_id),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return True


def update_episode_publish(project_id: str, episode_id: str, payload: dict[str, Any]) -> bool:
    """Update an episode's publishing metadata (title, desc, tags) and multi-aspect covers."""
    now = _now()
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM episodes WHERE id = ? AND project_id = ?",
            (episode_id, project_id),
        ).fetchone()
        if not row:
            return False
        pub_title = str(payload["publish_title"]).strip()[:200] if "publish_title" in payload else (row["publish_title"] if "publish_title" in row.keys() else "")
        pub_desc = str(payload["publish_desc"]).strip()[:4000] if "publish_desc" in payload else (row["publish_desc"] if "publish_desc" in row.keys() else "")
        pub_tags = str(payload["publish_tags"]).strip()[:500] if "publish_tags" in payload else (row["publish_tags"] if "publish_tags" in row.keys() else "")
        covers = _json_dict(row["covers_json"] if "covers_json" in row.keys() else "{}")
        if "covers" in payload and isinstance(payload["covers"], dict):
            for ratio, val in payload["covers"].items():
                rkey = str(ratio).strip()
                if rkey not in ("3:4", "16:9", "4:3", "9:16"):
                    continue
                aid = str(val.get("asset_id") if isinstance(val, dict) else (val or "")).strip()
                if aid:
                    covers[rkey] = {"asset_id": aid}
                else:
                    covers.pop(rkey, None)
        conn.execute(
            "UPDATE episodes SET publish_title=?, publish_desc=?, publish_tags=?, covers_json=?, updated_at=? WHERE id=?",
            (pub_title, pub_desc, pub_tags, json.dumps(covers, ensure_ascii=False), now, episode_id),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return True


def save_episode_publication(project_id: str, episode_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Create or update a platform publication & analytics record for an episode."""
    now = _now()
    pub_id = str(payload.get("publication_id") or "").strip()
    platform = str(payload.get("platform") or "其他").strip()[:60]
    url = str(payload.get("url") or "").strip()[:500]
    notes = str(payload.get("notes") or "").strip()[:500]

    def _to_int(v: Any) -> int:
        try:
            return max(0, int(v or 0))
        except (TypeError, ValueError):
            return 0

    views = _to_int(payload.get("views"))
    likes = _to_int(payload.get("likes"))
    favorites = _to_int(payload.get("favorites"))
    comments = _to_int(payload.get("comments"))

    with connect() as conn:
        if pub_id:
            cur = conn.execute(
                """UPDATE episode_publications
                      SET platform=?, url=?, views=?, likes=?, favorites=?, comments=?, notes=?, updated_at=?
                    WHERE id=? AND project_id=? AND episode_id=?""",
                (platform, url, views, likes, favorites, comments, notes, now, pub_id, project_id, episode_id),
            )
            if cur.rowcount > 0:
                conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
                return {"id": pub_id, "platform": platform, "updated_at": now}
        pub_id = _new_id("pub")
        conn.execute(
            """INSERT INTO episode_publications
               (id, project_id, episode_id, platform, url, views, likes, favorites, comments, notes, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (pub_id, project_id, episode_id, platform, url, views, likes, favorites, comments, notes, now, now),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return {"id": pub_id, "platform": platform, "updated_at": now}


def delete_episode_publication(project_id: str, episode_id: str, publication_id: str) -> bool:
    now = _now()
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM episode_publications WHERE id = ? AND project_id = ? AND episode_id = ?",
            (publication_id, project_id, episode_id),
        )
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
            return True
    return False


def delete_episode(project_id: str, episode_id: str) -> bool:
    now = _now()
    with connect() as conn:
        cur = conn.execute("DELETE FROM episodes WHERE id = ? AND project_id = ?", (episode_id, project_id))
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
            return True
    return False


# ------------------------------------------------------------------ shots & versions


def create_shot(project_id: str, episode_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    now = _now()
    sid = _new_id("shot")
    with connect() as conn:
        row = conn.execute(
            "SELECT MAX(timeline_order) AS m FROM shots WHERE episode_id = ? AND lifecycle != 'archived'",
            (episode_id,),
        ).fetchone()
        order = int((row["m"] if row and row["m"] is not None else 0)) + 1
        code = str(payload.get("code") or f"S{order:02d}").strip()[:20]
        act = str(payload.get("act") or "第一幕").strip()[:20]
        scene = str(payload.get("scene") or "SCN 1").strip()[:20]
        title = str(payload.get("title") or f"镜头 {order}").strip()[:120]
        shot_size = str(payload.get("shot_size") or "中景").strip()[:30]
        camera_move = str(payload.get("camera_move") or "").strip()[:40]
        seconds = max(0.5, float(payload.get("seconds") or 5.0))
        trim_in = max(0.0, float(payload.get("trim_in_sec") or 0.0))
        trim_out = max(0.0, float(payload.get("trim_out_sec") or 0.0))
        prompt = str(payload.get("prompt") if "prompt" in payload else payload.get("description") or "").strip()[:4000]
        dialogue_sfx = str(payload.get("dialogue_sfx") or "").strip()[:1000]
        asset_id = str(payload.get("asset_id") or "").strip()
        active_vid = ""
        conn.execute(
            """INSERT INTO shots
               (id, project_id, episode_id, timeline_order, code, act, scene, title, shot_size, camera_move,
                seconds, trim_in_sec, trim_out_sec, prompt, dialogue_sfx, active_version_id, asset_id, lifecycle, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)""",
            (sid, project_id, episode_id, order, code, act, scene, title, shot_size, camera_move, seconds, trim_in, trim_out, prompt, dialogue_sfx, active_vid, asset_id, now, now),
        )
        if asset_id:
            vid = _new_id("sv")
            conn.execute(
                "INSERT INTO shot_versions (id, shot_id, version, asset_id, feedback, workflow_name, created_at) VALUES (?, ?, 'v1', ?, '', '', ?)",
                (vid, sid, asset_id, now),
            )
            conn.execute("UPDATE shots SET active_version_id = ? WHERE id = ?", (vid, sid))
            active_vid = vid
        for idx, ref_id in enumerate(payload.get("asset_refs") or []):
            if ref_id:
                conn.execute(
                    "INSERT OR IGNORE INTO shot_asset_refs (shot_id, studio_asset_id, sort_order) VALUES (?, ?, ?)",
                    (sid, str(ref_id), idx),
                )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    if asset_id and ("title" in payload or "prompt" in payload or "description" in payload or "tags" in payload):
        raw_tags = payload.get("tags")
        parsed_tags: list[str] | None = None
        if isinstance(raw_tags, list):
            parsed_tags = [str(t).strip() for t in raw_tags if str(t).strip()]
        elif isinstance(raw_tags, str):
            parsed_tags = [t.strip() for t in re.split(r"[,，]+", raw_tags) if t.strip()]
        is_generic_title = not title or title.startswith(("Clip ", "镜头 ", "空镜"))
        sync_asset_attrs(
            asset_id,
            title=title if ("title" in payload and not is_generic_title) else None,
            description=prompt if (("prompt" in payload or "description" in payload) and prompt) else None,
            tags=parsed_tags,
        )
    _persist_asset_ids([asset_id])
    return {"id": sid, "code": code, "title": title, "active_version_id": active_vid, "asset_id": asset_id}


def update_shot(project_id: str, shot_id: str, payload: dict[str, Any]) -> bool:
    now = _now()
    with connect() as conn:
        row = conn.execute("SELECT * FROM shots WHERE id = ? AND project_id = ?", (shot_id, project_id)).fetchone()
        if not row:
            return False
        fields = {
            "code": str(payload["code"]).strip()[:20] if "code" in payload else row["code"],
            "act": str(payload["act"]).strip()[:20] if "act" in payload else row["act"],
            "scene": str(payload["scene"]).strip()[:20] if "scene" in payload else (row["scene"] if "scene" in row.keys() else "SCN 1"),
            "title": str(payload["title"]).strip()[:120] if "title" in payload else row["title"],
            "shot_size": str(payload["shot_size"]).strip()[:30] if "shot_size" in payload else row["shot_size"],
            "camera_move": str(payload["camera_move"]).strip()[:40] if "camera_move" in payload else row["camera_move"],
            "seconds": max(0.5, float(payload["seconds"])) if "seconds" in payload else row["seconds"],
            "trim_in_sec": max(0.0, float(payload["trim_in_sec"])) if "trim_in_sec" in payload else row["trim_in_sec"],
            "trim_out_sec": max(0.0, float(payload["trim_out_sec"])) if "trim_out_sec" in payload else row["trim_out_sec"],
            "prompt": (
                str(payload["prompt"]).strip()[:4000]
                if "prompt" in payload
                else (str(payload["description"]).strip()[:4000] if "description" in payload else row["prompt"])
            ),
            "dialogue_sfx": str(payload["dialogue_sfx"]).strip()[:1000] if "dialogue_sfx" in payload else row["dialogue_sfx"],
            "asset_id": str(payload["asset_id"]).strip() if "asset_id" in payload else row["asset_id"],
            "active_version_id": str(payload["active_version_id"]).strip() if "active_version_id" in payload else row["active_version_id"],
        }
        if "active_version_id" in payload and "asset_id" not in payload:
            vrow = conn.execute(
                "SELECT asset_id FROM shot_versions WHERE id = ? AND shot_id = ?",
                (fields["active_version_id"], shot_id),
            ).fetchone()
            if vrow:
                fields["asset_id"] = vrow["asset_id"]

        conn.execute(
            """UPDATE shots SET code=?, act=?, scene=?, title=?, shot_size=?, camera_move=?, seconds=?,
                      trim_in_sec=?, trim_out_sec=?, prompt=?, dialogue_sfx=?, active_version_id=?, asset_id=?, updated_at=?
                WHERE id=?""",
            (
                fields["code"], fields["act"], fields["scene"], fields["title"], fields["shot_size"], fields["camera_move"],
                fields["seconds"], fields["trim_in_sec"], fields["trim_out_sec"], fields["prompt"],
                fields["dialogue_sfx"], fields["active_version_id"], fields["asset_id"], now, shot_id,
            ),
        )
        if "asset_refs" in payload and isinstance(payload["asset_refs"], list):
            conn.execute("DELETE FROM shot_asset_refs WHERE shot_id = ?", (shot_id,))
            for idx, ref_id in enumerate(payload["asset_refs"]):
                if ref_id:
                    conn.execute(
                        "INSERT OR IGNORE INTO shot_asset_refs (shot_id, studio_asset_id, sort_order) VALUES (?, ?, ?)",
                        (shot_id, str(ref_id), idx),
                    )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    target_aid = fields["asset_id"]
    if target_aid and ("title" in payload or "prompt" in payload or "description" in payload or "tags" in payload):
        raw_tags = payload.get("tags")
        parsed_tags: list[str] | None = None
        if isinstance(raw_tags, list):
            parsed_tags = [str(t).strip() for t in raw_tags if str(t).strip()]
        elif isinstance(raw_tags, str):
            parsed_tags = [t.strip() for t in re.split(r"[,，]+", raw_tags) if t.strip()]
        sync_asset_attrs(
            target_aid,
            title=fields["title"] if "title" in payload else None,
            description=fields["prompt"] if ("prompt" in payload or "description" in payload) else None,
            tags=parsed_tags,
        )
    ver_aids: list[str] = []
    if "active_version_id" in payload or "asset_id" in payload:
        with connect() as conn:
            ver_aids = [
                str(vr["asset_id"])
                for vr in conn.execute(
                    "SELECT asset_id FROM shot_versions WHERE shot_id = ? ORDER BY created_at ASC",
                    (shot_id,),
                ).fetchall()
                if vr["asset_id"]
            ]
        if target_aid and target_aid not in ver_aids:
            ver_aids.append(target_aid)
    if len(ver_aids) >= 2:
        _sync_library_version_group(ver_aids, main_asset_id=target_aid)
    _persist_asset_ids([target_aid, *ver_aids])
    return True


def add_shot_version(shot_id: str, asset_id: str, *, feedback: str = "", workflow_name: str = "") -> dict[str, Any]:
    now = _now()
    vid = _new_id("sv")
    ver_aids: list[str] = []
    with connect() as conn:
        srow = conn.execute("SELECT project_id, asset_id FROM shots WHERE id = ?", (shot_id,)).fetchone()
        if not srow:
            raise KeyError("shot_not_found")
        cnt = conn.execute("SELECT COUNT(*) AS c FROM shot_versions WHERE shot_id = ?", (shot_id,)).fetchone()["c"]
        ver = f"v{int(cnt) + 1}"
        conn.execute(
            "INSERT INTO shot_versions (id, shot_id, version, asset_id, feedback, workflow_name, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (vid, shot_id, ver, asset_id, feedback[:500], workflow_name[:120], now),
        )
        conn.execute(
            "UPDATE shots SET asset_id = ?, active_version_id = ?, updated_at = ? WHERE id = ?",
            (asset_id, vid, now, shot_id),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, srow["project_id"]))
        ver_aids = [
            str(vr["asset_id"])
            for vr in conn.execute(
                "SELECT asset_id FROM shot_versions WHERE shot_id = ? ORDER BY created_at ASC",
                (shot_id,),
            ).fetchall()
            if vr["asset_id"]
        ]
        if srow["asset_id"] and str(srow["asset_id"]) not in ver_aids:
            ver_aids.insert(0, str(srow["asset_id"]))
        if asset_id and asset_id not in ver_aids:
            ver_aids.append(asset_id)
    if len(ver_aids) >= 2:
        _sync_library_version_group(ver_aids, main_asset_id=asset_id)
    _persist_asset_ids([asset_id, *ver_aids])
    return {"id": vid, "version": ver, "asset_id": asset_id}


def reorder_shots(project_id: str, episode_id: str, shot_ids: list[str]) -> None:
    now = _now()
    with connect() as conn:
        for order, sid in enumerate(shot_ids, start=1):
            conn.execute(
                "UPDATE shots SET timeline_order = ?, updated_at = ? WHERE id = ? AND project_id = ? AND episode_id = ?",
                (order, now, str(sid), project_id, episode_id),
            )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))


def delete_shot(project_id: str, shot_id: str) -> bool:
    now = _now()
    with connect() as conn:
        cur = conn.execute("DELETE FROM shots WHERE id = ? AND project_id = ?", (shot_id, project_id))
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
            return True
    return False


def delete_shots_batch(project_id: str, shot_ids: list[str]) -> int:
    clean = list(dict.fromkeys(str(i).strip() for i in shot_ids if str(i or "").strip()))
    if not clean:
        return 0
    now = _now()
    removed = 0
    with connect() as conn:
        for offset in range(0, len(clean), 500):
            chunk = clean[offset : offset + 500]
            ph = ",".join("?" * len(chunk))
            cur = conn.execute(
                f"DELETE FROM shots WHERE project_id = ? AND id IN ({ph})",
                [project_id, *chunk],
            )
            removed += cur.rowcount
        if removed > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return removed


_CN_DIGITS = "零一二三四五六七八九"
_CN_VALS = {ch: idx for idx, ch in enumerate(_CN_DIGITS)}


def _to_cn_num(n: int) -> str:
    if n <= 0:
        return "一"
    if n < 10:
        return _CN_DIGITS[n]
    if n == 10:
        return "十"
    if n < 20:
        return f"十{_CN_DIGITS[n - 10]}"
    if n < 100:
        tens, ones = divmod(n, 10)
        return f"{_CN_DIGITS[tens]}十{_CN_DIGITS[ones] if ones else ''}"
    return str(n)


def _parse_act_num(label: str) -> int | None:
    text = str(label or "").strip()
    m_cn = re.match(r"^第([零一二三四五六七八九十\d]+)幕$", text)
    if m_cn:
        tok = m_cn.group(1)
        if tok.isdigit():
            return int(tok)
        if tok == "十":
            return 10
        if "十" in tok:
            left, _, right = tok.partition("十")
            tens = _CN_VALS.get(left, 1) if left else 1
            ones = _CN_VALS.get(right, 0) if right else 0
            return tens * 10 + ones
        if len(tok) == 1 and tok in _CN_VALS:
            return _CN_VALS[tok]
    m_en = re.search(r"(\d+)$", text)
    if m_en:
        return int(m_en.group(1))
    return None


def _parse_scene_num(label: str) -> int | None:
    m = re.search(r"(\d+)", str(label or ""))
    return int(m.group(1)) if m else None


def _safe_path_segment(text: Any, fallback: str = "untitled") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(text or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned[:80] or fallback


def _norm_act_label(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return "第一幕"
    if text.isdigit():
        return f"第{_to_cn_num(int(text))}幕"
    return text[:20]


def _is_archive_act(raw: Any) -> bool:
    """ACT 0 is the archive slot; the persisted lifecycle remains the source of truth."""
    text = str(raw if raw is not None else "").strip()
    if not text:
        return False
    num = _parse_act_num(text)
    if num is not None:
        return num == 0
    return text in {"已归档", "归档"}


def _norm_scene_label(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return "SCN 1"
    if text.isdigit():
        return f"SCN {int(text)}"
    return text[:20]


def _bump_act_label(label: str) -> str:
    num = _parse_act_num(label)
    return f"第{_to_cn_num((num or 1) + 1)}幕"


def _bump_label(label: str, prefix: str) -> str:
    m = re.search(r"(\d+)$", label or "")
    if m:
        return f"{prefix} {int(m.group(1)) + 1}"
    return f"{prefix} 2"


def split_at_shot(
    project_id: str, episode_id: str, after_shot_id: str, level: str = "scene"
) -> None:
    """Split into a new ACT or SCN immediately after ``after_shot_id``."""
    now = _now()
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, act, scene FROM shots WHERE project_id = ? AND episode_id = ? AND lifecycle != 'archived' "
            "ORDER BY timeline_order ASC, created_at ASC",
            (project_id, episode_id),
        ).fetchall()
        idx = next((i for i, r in enumerate(rows) if r["id"] == after_shot_id), -1)
        if idx < 0 or idx >= len(rows) - 1:
            return
        cur_act = rows[idx]["act"] or "第一幕"
        cur_scene = rows[idx]["scene"] or "SCN 1"
        if level == "act":
            new_act = _bump_act_label(cur_act)
            for r in rows[idx + 1 :]:
                if (r["act"] or "第一幕") == cur_act:
                    next_scene = "SCN 1" if (r["scene"] or "SCN 1") == cur_scene else (r["scene"] or "SCN 1")
                    conn.execute(
                        "UPDATE shots SET act = ?, scene = ?, lifecycle = 'active', updated_at = ? WHERE id = ?",
                        (new_act, next_scene, now, r["id"]),
                    )
        else:
            new_scene = _bump_label(cur_scene, "SCN")
            for r in rows[idx + 1 :]:
                if (r["act"] or "第一幕") == cur_act and (r["scene"] or "SCN 1") == cur_scene:
                    conn.execute(
                        "UPDATE shots SET scene = ?, updated_at = ? WHERE id = ?",
                        (new_scene, now, r["id"]),
                    )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))


def archive_shots_batch(project_id: str, shot_ids: list[str], archived: bool = True) -> int:
    clean = list(dict.fromkeys(str(i).strip() for i in shot_ids if str(i or "").strip()))
    if not clean:
        return 0
    now = _now()
    state_val = "archived" if archived else "active"
    changed = 0
    with connect() as conn:
        for offset in range(0, len(clean), 500):
            chunk = clean[offset : offset + 500]
            ph = ",".join("?" * len(chunk))
            cur = conn.execute(
                f"UPDATE shots SET lifecycle = ?, updated_at = ? WHERE project_id = ? AND id IN ({ph})",
                [state_val, now, project_id, *chunk],
            )
            changed += cur.rowcount
        if changed > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return changed


def merge_shots_to_versions(project_id: str, shot_ids: list[str]) -> dict[str, Any] | None:
    """Merge >= 2 shots into one multi-version shot, keeping the earliest shot's slot."""
    clean = list(dict.fromkeys(str(i).strip() for i in shot_ids if str(i or "").strip()))
    if len(clean) < 2:
        return None
    now = _now()
    with connect() as conn:
        ph = ",".join("?" * len(clean))
        rows = conn.execute(
            f"SELECT * FROM shots WHERE project_id = ? AND id IN ({ph}) "
            "ORDER BY timeline_order ASC, created_at ASC",
            [project_id, *clean],
        ).fetchall()
        if len(rows) < 2:
            return None
        primary = rows[0]
        primary_id = primary["id"]
        others = rows[1:]
        other_ids = [r["id"] for r in others]

        existing_vers = conn.execute(
            "SELECT id, asset_id, version FROM shot_versions WHERE shot_id = ? ORDER BY created_at ASC",
            (primary_id,),
        ).fetchall()
        seen_assets = {r["asset_id"] for r in existing_vers if r["asset_id"]}
        next_num = len(existing_vers) + 1
        active_vid = primary["active_version_id"] or (existing_vers[0]["id"] if existing_vers else "")
        primary_asset = primary["asset_id"] or ""

        if primary_asset and primary_asset not in seen_assets:
            vid = _new_id("sv")
            conn.execute(
                "INSERT INTO shot_versions (id, shot_id, version, asset_id, feedback, workflow_name, created_at) "
                "VALUES (?, ?, ?, ?, '', '', ?)",
                (vid, primary_id, f"v{next_num}", primary_asset, now),
            )
            seen_assets.add(primary_asset)
            if not active_vid:
                active_vid = vid
            next_num += 1

        for r in others:
            ver_rows = conn.execute(
                "SELECT asset_id, feedback, workflow_name FROM shot_versions WHERE shot_id = ? ORDER BY created_at ASC",
                (r["id"],),
            ).fetchall()
            candidates: list[tuple[str, str, str]] = [
                (vr["asset_id"] or "", vr["feedback"] or "", vr["workflow_name"] or "")
                for vr in ver_rows
                if vr["asset_id"]
            ]
            if r["asset_id"] and not any(c[0] == r["asset_id"] for c in candidates):
                candidates.insert(0, (r["asset_id"], "", ""))
            for aid, fb, wf in candidates:
                if not aid or aid in seen_assets:
                    continue
                vid = _new_id("sv")
                conn.execute(
                    "INSERT INTO shot_versions (id, shot_id, version, asset_id, feedback, workflow_name, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (vid, primary_id, f"v{next_num}", aid, fb, wf, now),
                )
                seen_assets.add(aid)
                if not primary_asset:
                    primary_asset = aid
                    active_vid = vid
                next_num += 1

        conn.execute(
            "UPDATE shots SET asset_id = ?, active_version_id = ?, updated_at = ? WHERE id = ?",
            (primary_asset, active_vid, now, primary_id),
        )
        ph_del = ",".join("?" * len(other_ids))
        conn.execute(f"DELETE FROM shots WHERE project_id = ? AND id IN ({ph_del})", [project_id, *other_ids])
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))

    _sync_library_version_group(sorted(seen_assets), main_asset_id=primary_asset)
    return {
        "shot_id": primary_id,
        "merged": len(other_ids),
        "versions": next_num - 1,
    }


def _sync_library_version_group(asset_ids: list[str], *, main_asset_id: str | None = None) -> None:
    """Sync merged timeline assets into ComfyUI's ``assets.user_metadata.waxa_version`` group."""
    clean = list(dict.fromkeys(str(i).strip() for i in asset_ids if str(i or "").strip()))
    if len(clean) < 2:
        return
    try:
        db_path_str = _common().assets_db_path()
        if not os.path.exists(db_path_str):
            return
        con = sqlite3.connect(db_path_str, timeout=30.0)
        con.row_factory = sqlite3.Row
    except Exception:  # noqa: BLE001
        return

    try:
        ph = ",".join("?" * len(clean))
        rows = con.execute(
            f"SELECT id, user_metadata, created_at FROM assets WHERE id IN ({ph})",
            clean,
        ).fetchall()
        if len(rows) < 2:
            return

        by_id: dict[str, dict[str, Any]] = {}
        existing_sets: list[str] = []
        for r in rows:
            meta = _json_dict(r["user_metadata"])
            ver = meta.get("waxa_version")
            if isinstance(ver, dict) and ver.get("set"):
                sid = str(ver["set"])
                if sid not in existing_sets:
                    existing_sets.append(sid)
            by_id[str(r["id"])] = {
                "id": str(r["id"]),
                "meta": meta,
                "created_at": str(r["created_at"] or ""),
            }

        # Include any existing siblings of touched sets
        if existing_sets:
            sph = ",".join("?" * len(existing_sets))
            for r in con.execute(
                f"SELECT id, user_metadata, created_at FROM assets WHERE json_extract(user_metadata, '$.waxa_version.set') IN ({sph})",
                existing_sets,
            ).fetchall():
                rid = str(r["id"])
                if rid not in by_id:
                    by_id[rid] = {
                        "id": rid,
                        "meta": _json_dict(r["user_metadata"]),
                        "created_at": str(r["created_at"] or ""),
                    }

        ordered = sorted(by_id.values(), key=lambda x: (x["created_at"], x["id"]))
        set_id = existing_sets[0] if existing_sets else f"vs-{uuid.uuid4().hex[:8]}"
        chosen_main = main_asset_id if main_asset_id in by_id else ordered[-1]["id"]
        sib_map = _sibling_asset_ids(con, [item["id"] for item in ordered])
        for idx, item in enumerate(ordered, start=1):
            ver_obj = {
                "set": set_id,
                "index": idx,
                "main": item["id"] == chosen_main,
            }
            for target_id in sib_map.get(item["id"], [item["id"]]):
                if target_id == item["id"]:
                    meta = dict(item["meta"])
                else:
                    srow = con.execute("SELECT user_metadata FROM assets WHERE id = ?", (target_id,)).fetchone()
                    meta = _json_dict(srow["user_metadata"]) if srow else {}
                meta["waxa_version"] = dict(ver_obj)
                con.execute(
                    "UPDATE assets SET user_metadata = ? WHERE id = ?",
                    (json.dumps(meta, ensure_ascii=False), target_id),
                )
        con.commit()
    except Exception:  # noqa: BLE001
        pass
    finally:
        con.close()


def replace_shot_asset(project_id: str, shot_id: str, asset_id: str) -> dict[str, Any]:
    """Replace the asset referenced by a shot while keeping its timeline slot."""
    now = _now()
    with connect() as conn:
        srow = conn.execute(
            "SELECT id FROM shots WHERE id = ? AND project_id = ?",
            (shot_id, project_id),
        ).fetchone()
        if not srow:
            raise KeyError("shot_not_found")
    ver = add_shot_version(shot_id, asset_id, feedback="替换素材")
    return {"shot_id": shot_id, "asset_id": asset_id, **ver}


def place_shots(
    project_id: str,
    episode_id: str,
    shot_ids: list[str],
    target_act: str,
    target_scene: str,
    target_clip_pos: int = 1,
    *,
    mode: str = "move",
    target_project_id: str = "",
    target_episode_id: str = "",
) -> int:
    """Move or copy selected shots to a target project/episode and ACT/SCN/CLIP slot.

    ``target_act`` of ``0`` is an alias for the archive slot: the shots keep
    their original ACT/SCN metadata so a later restore can return them to the
    same place, while ``lifecycle='archived'`` moves them into the dimmed
    archive section after the last act.
    """
    clean = list(dict.fromkeys(str(i).strip() for i in shot_ids if str(i or "").strip()))
    if not clean:
        return 0
    is_archive_target = _is_archive_act(target_act)
    act_label = _norm_act_label(target_act)
    scene_label = _norm_scene_label(target_scene)
    clip_pos = max(1, int(target_clip_pos or 1))
    now = _now()
    dest_project_id = str(target_project_id or "").strip() or project_id
    dest_episode_id = str(target_episode_id or "").strip() or episode_id

    with connect() as conn:
        if not conn.execute(
            "SELECT id FROM projects WHERE id = ? AND lifecycle != 'archived'",
            (dest_project_id,),
        ).fetchone():
            raise KeyError("target_project_not_found")
        if not conn.execute(
            "SELECT id FROM episodes WHERE id = ? AND project_id = ? AND lifecycle != 'archived'",
            (dest_episode_id, dest_project_id),
        ).fetchone():
            raise KeyError("target_episode_not_found")

        ph_clean = ",".join("?" * len(clean))
        source_by_id = {
            r["id"]: dict(r)
            for r in conn.execute(
                f"SELECT * FROM shots WHERE project_id = ? AND episode_id = ? AND id IN ({ph_clean}) "
                "ORDER BY timeline_order ASC, created_at ASC",
                [project_id, episode_id, *clean],
            ).fetchall()
        }
        chosen = [source_by_id[sid] for sid in clean if sid in source_by_id]
        if not chosen:
            return 0

        same_episode = dest_project_id == project_id and dest_episode_id == episode_id
        shot_id_map: dict[str, str] = {}
        target_lifecycle = "archived" if is_archive_target else "active"

        if mode == "copy":
            target_pool: list[dict[str, Any]] = []
            if not is_archive_target:
                target_pool = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM shots WHERE project_id = ? AND episode_id = ? AND lifecycle != 'archived' "
                        "ORDER BY timeline_order ASC, created_at ASC",
                        (dest_project_id, dest_episode_id),
                    ).fetchall()
                ]
            moving: list[dict[str, Any]] = []
            for src in chosen:
                new_sid = _new_id("shot")
                new_vid = ""
                ver_rows = conn.execute(
                    "SELECT * FROM shot_versions WHERE shot_id = ? ORDER BY created_at ASC",
                    (src["id"],),
                ).fetchall()
                cloned_versions: list[tuple[str, Any]] = []
                first_ver_id = ""
                for ver in ver_rows:
                    new_ver_id = _new_id("sv")
                    cloned_versions.append((new_ver_id, ver))
                    if not first_ver_id:
                        first_ver_id = new_ver_id
                    if src["active_version_id"] == ver["id"]:
                        new_vid = new_ver_id
                if ver_rows and not new_vid:
                    new_vid = first_ver_id
                if not ver_rows and src["asset_id"]:
                    new_vid = _new_id("sv")
                copy_act = src["act"] if is_archive_target else act_label
                copy_scene = scene_label
                conn.execute(
                    """INSERT INTO shots
                       (id, project_id, episode_id, timeline_order, code, act, scene, title, shot_size, camera_move,
                        seconds, trim_in_sec, trim_out_sec, prompt, dialogue_sfx, active_version_id, asset_id, lifecycle, created_at, updated_at)
                       VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        new_sid, dest_project_id, dest_episode_id, src["code"], copy_act, copy_scene,
                        src["title"], src["shot_size"], src["camera_move"], src["seconds"],
                        src["trim_in_sec"], src["trim_out_sec"], src["prompt"], src["dialogue_sfx"],
                        new_vid, src["asset_id"], target_lifecycle, now, now,
                    ),
                )
                for new_ver_id, ver in cloned_versions:
                    conn.execute(
                        "INSERT INTO shot_versions "
                        "(id, shot_id, version, asset_id, feedback, workflow_name, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            new_ver_id,
                            new_sid,
                            ver["version"],
                            ver["asset_id"],
                            ver["feedback"],
                            ver["workflow_name"],
                            now,
                        ),
                    )
                if not ver_rows and src["asset_id"]:
                    conn.execute(
                        "INSERT INTO shot_versions "
                        "(id, shot_id, version, asset_id, feedback, workflow_name, created_at) "
                        "VALUES (?, ?, 'v1', ?, '', '', ?)",
                        (new_vid, new_sid, src["asset_id"], now),
                    )
                if dest_project_id == project_id:
                    for ref in conn.execute(
                        "SELECT studio_asset_id, sort_order FROM shot_asset_refs "
                        "WHERE shot_id = ? ORDER BY sort_order ASC",
                        (src["id"],),
                    ).fetchall():
                        conn.execute(
                            "INSERT OR IGNORE INTO shot_asset_refs (shot_id, studio_asset_id, sort_order) "
                            "VALUES (?, ?, ?)",
                            (new_sid, ref["studio_asset_id"], ref["sort_order"]),
                        )
                shot_id_map[src["id"]] = new_sid
                moving.append({"id": new_sid, "act": copy_act, "scene": copy_scene})

            if shot_id_map:
                ph_map = ",".join("?" * len(shot_id_map))
                for cue in conn.execute(
                    f"SELECT * FROM episode_audio_cues WHERE project_id = ? AND episode_id = ? "
                    f"AND scope_type = 'shot' AND scope_key IN ({ph_map})",
                    [project_id, episode_id, *shot_id_map.keys()],
                ).fetchall():
                    dest_shot_id = shot_id_map.get(str(cue["scope_key"] or ""))
                    if not dest_shot_id:
                        continue
                    conn.execute(
                        "INSERT INTO episode_audio_cues "
                        "(id, project_id, episode_id, scope_type, scope_key, role, studio_asset_id, "
                        "asset_id, title, volume, notes, created_at) "
                        "VALUES (?, ?, ?, 'shot', ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            _new_id("ac"),
                            dest_project_id,
                            dest_episode_id,
                            dest_shot_id,
                            cue["role"],
                            cue["studio_asset_id"] if dest_project_id == project_id else "",
                            cue["asset_id"],
                            cue["title"],
                            cue["volume"],
                            cue["notes"],
                            now,
                        ),
                    )
        else:
            chosen_ids = {r["id"] for r in chosen}
            target_pool = []
            if is_archive_target:
                for r in chosen:
                    conn.execute(
                        "UPDATE shots SET project_id = ?, episode_id = ?, scene = ?, "
                        "lifecycle = 'archived', updated_at = ? WHERE id = ?",
                        (dest_project_id, dest_episode_id, scene_label, now, r["id"]),
                    )
            else:
                if same_episode:
                    target_pool = [
                        dict(r)
                        for r in conn.execute(
                            "SELECT * FROM shots WHERE project_id = ? AND episode_id = ? AND lifecycle != 'archived' "
                            "ORDER BY timeline_order ASC, created_at ASC",
                            (project_id, episode_id),
                        ).fetchall()
                        if r["id"] not in chosen_ids
                    ]
                else:
                    source_pool = [
                        dict(r)
                        for r in conn.execute(
                            "SELECT * FROM shots WHERE project_id = ? AND episode_id = ? AND lifecycle != 'archived' "
                            "ORDER BY timeline_order ASC, created_at ASC",
                            (project_id, episode_id),
                        ).fetchall()
                        if r["id"] not in chosen_ids
                    ]
                    for order, item in enumerate(source_pool, start=1):
                        conn.execute(
                            "UPDATE shots SET timeline_order = ?, updated_at = ? WHERE id = ?",
                            (order, now, item["id"]),
                        )
                    target_pool = [
                        dict(r)
                        for r in conn.execute(
                            "SELECT * FROM shots WHERE project_id = ? AND episode_id = ? AND lifecycle != 'archived' "
                            "ORDER BY timeline_order ASC, created_at ASC",
                            (dest_project_id, dest_episode_id),
                        ).fetchall()
                    ]
                for r in chosen:
                    r["act"] = act_label
                    r["scene"] = scene_label
                    conn.execute(
                        "UPDATE shots SET project_id = ?, episode_id = ?, act = ?, scene = ?, "
                        "lifecycle = 'active', updated_at = ? WHERE id = ?",
                        (dest_project_id, dest_episode_id, act_label, scene_label, now, r["id"]),
                    )
            if not same_episode:
                ph_chosen = ",".join("?" * len(chosen_ids))
                conn.execute(
                    f"UPDATE episode_audio_cues SET project_id = ?, episode_id = ? "
                    f"WHERE project_id = ? AND episode_id = ? AND scope_type = 'shot' "
                    f"AND scope_key IN ({ph_chosen})",
                    [dest_project_id, dest_episode_id, project_id, episode_id, *chosen_ids],
                )
            moving = chosen

        if is_archive_target:
            # The archive section is rendered after the final act; keep every
            # archived shot after the active timeline without reordering it.
            max_row = conn.execute(
                "SELECT COALESCE(MAX(timeline_order), 0) AS m FROM shots "
                "WHERE project_id = ? AND episode_id = ?",
                (dest_project_id, dest_episode_id),
            ).fetchone()
            base_order = int(max_row["m"] or 0) if max_row else 0
            for offset, item in enumerate(moving, start=1):
                conn.execute(
                    "UPDATE shots SET timeline_order = ?, updated_at = ? WHERE id = ?",
                    (base_order + offset, now, item["id"]),
                )
            for pid in {project_id, dest_project_id}:
                conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, pid))
            return len(moving)

        scene_indices = [
            i for i, r in enumerate(target_pool)
            if (r.get("act") or "第一幕") == act_label and (r.get("scene") or "SCN 1") == scene_label
        ]
        if scene_indices:
            insert_at = scene_indices[0] + min(clip_pos - 1, len(scene_indices))
        else:
            act_indices = [i for i, r in enumerate(target_pool) if (r.get("act") or "第一幕") == act_label]
            insert_at = (act_indices[-1] + 1) if act_indices else len(target_pool)

        final_order = target_pool[:insert_at] + moving + target_pool[insert_at:]
        for order, item in enumerate(final_order, start=1):
            conn.execute(
                "UPDATE shots SET timeline_order = ?, updated_at = ? WHERE id = ?",
                (order, now, item["id"]),
            )
        for pid in {project_id, dest_project_id}:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, pid))
    return len(moving)


# ------------------------------------------------------------------ studio assets (character / scene / prop)


def create_studio_asset(project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    now = _now()
    aid = _new_id("sa")
    kind = _normalize_studio_asset_type(payload.get("type"), default="character")
    name = str(payload.get("name") or "未命名设定").strip()[:120]
    summary = str(payload.get("summary") or "").strip()[:500]
    prompt = str(payload.get("appearance_prompt") or "").strip()[:2000]
    active_asset_id = str(payload.get("active_asset_id") or "").strip()
    parent_id = str(payload.get("parent_id") or "").strip()
    state_label = str(payload.get("state_label") or "默认").strip()[:40] or "默认"
    version_asset_ids: list[str] = []
    if active_asset_id:
        # Adding a grouped library asset brings its whole version set along;
        # otherwise the project asset would silently lose every other take.
        version_asset_ids = _library_version_asset_ids(active_asset_id)
        if active_asset_id not in version_asset_ids:
            version_asset_ids.insert(0, active_asset_id)
    with connect() as conn:
        conn.execute(
            """INSERT INTO studio_assets
               (id, project_id, type, name, summary, appearance_prompt, active_asset_id, parent_id, lifecycle, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)""",
            (aid, project_id, kind, name, summary, prompt, active_asset_id, parent_id, now, now),
        )
        for version_idx, version_asset_id in enumerate(version_asset_ids, start=1):
            avid = _new_id("sav")
            conn.execute(
                "INSERT INTO studio_asset_versions (id, studio_asset_id, state_label, version, asset_id, notes, created_at) VALUES (?, ?, ?, ?, ?, '', ?)",
                (
                    avid,
                    aid,
                    state_label if version_asset_id == active_asset_id else "默认",
                    f"v{version_idx}",
                    version_asset_id,
                    now,
                ),
            )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    _persist_asset_ids(version_asset_ids)
    return {"id": aid, "type": kind, "name": name, "active_asset_id": active_asset_id}


def add_studio_asset_version(
    studio_asset_id: str, asset_id: str, *, state_label: str = "默认", notes: str = ""
) -> dict[str, Any]:
    now = _now()
    avid = _new_id("sav")
    with connect() as conn:
        arow = conn.execute("SELECT project_id FROM studio_assets WHERE id = ?", (studio_asset_id,)).fetchone()
        if not arow:
            raise KeyError("studio_asset_not_found")
        cnt = conn.execute("SELECT COUNT(*) AS c FROM studio_asset_versions WHERE studio_asset_id = ?", (studio_asset_id,)).fetchone()["c"]
        ver = f"v{int(cnt) + 1}"
        conn.execute(
            "INSERT INTO studio_asset_versions (id, studio_asset_id, state_label, version, asset_id, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (avid, studio_asset_id, state_label[:40] or "默认", ver, asset_id, notes[:500], now),
        )
        conn.execute(
            "UPDATE studio_assets SET active_asset_id = ?, updated_at = ? WHERE id = ?",
            (asset_id, now, studio_asset_id),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, arow["project_id"]))
    _persist_asset_ids([asset_id])
    return {"id": avid, "version": ver, "asset_id": asset_id}


def delete_studio_asset(project_id: str, studio_asset_id: str) -> bool:
    now = _now()
    with connect() as conn:
        conn.execute(
            "UPDATE studio_assets SET default_child_id = '', updated_at = ? "
            "WHERE project_id = ? AND default_child_id = ?",
            (now, project_id, studio_asset_id),
        )
        conn.execute(
            "UPDATE studio_assets SET parent_id = '', updated_at = ? WHERE project_id = ? AND parent_id = ?",
            (now, project_id, studio_asset_id),
        )
        cur = conn.execute("DELETE FROM studio_assets WHERE id = ? AND project_id = ?", (studio_asset_id, project_id))
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
            return True
    return False


def group_studio_assets(
    project_id: str,
    studio_asset_ids: list[str],
    *,
    parent_id: str = "",
) -> dict[str, Any]:
    """Attach selected project assets as sub-assets under a parent collection (preserving individual identities/versions)."""
    clean = list(dict.fromkeys(str(i or "").strip() for i in studio_asset_ids if str(i or "").strip()))
    target_parent = str(parent_id or "").strip()
    if not target_parent:
        if len(clean) < 2:
            raise ValueError("need_at_least_two_assets")
        target_parent = clean[0]
        children = clean[1:]
    else:
        children = [i for i in clean if i != target_parent]
    if not children:
        return {"parent_id": target_parent, "updated": 0}
    now = _now()
    with connect() as conn:
        ph = ",".join("?" * len(children))
        moved_ids = [target_parent, *children]
        moved_ph = ",".join("?" * len(moved_ids))
        conn.execute(
            f"UPDATE studio_assets SET default_child_id = '', updated_at = ? "
            f"WHERE project_id = ? AND default_child_id IN ({moved_ph})",
            [now, project_id, *moved_ids],
        )
        cur = conn.execute(
            f"UPDATE studio_assets SET parent_id = ?, updated_at = ? WHERE project_id = ? AND id IN ({ph})",
            [target_parent, now, project_id, *children],
        )
        conn.execute("UPDATE studio_assets SET parent_id = '', updated_at = ? WHERE id = ? AND project_id = ?", (now, target_parent, project_id))
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return {"parent_id": target_parent, "updated": int(cur.rowcount or 0)}


def set_studio_asset_default_child(
    project_id: str, parent_id: str, child_id: str
) -> bool:
    """Set one direct child as the cover/default asset of its parent collection."""
    pid = str(parent_id or "").strip()
    cid = str(child_id or "").strip()
    if not pid or not cid or pid == cid:
        return False
    now = _now()
    with connect() as conn:
        parent = conn.execute(
            "SELECT id FROM studio_assets WHERE id = ? AND project_id = ?",
            (pid, project_id),
        ).fetchone()
        if not parent:
            return False
        child = conn.execute(
            "SELECT id FROM studio_assets WHERE id = ? AND project_id = ? "
            "AND parent_id = ? AND lifecycle != 'archived'",
            (cid, project_id, pid),
        ).fetchone()
        if not child:
            return False
        conn.execute(
            "UPDATE studio_assets SET default_child_id = ?, updated_at = ? "
            "WHERE id = ? AND project_id = ?",
            (cid, now, pid, project_id),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return True


def clear_studio_asset_default_child(
    project_id: str, parent_id: str, child_id: str = ""
) -> bool:
    """Clear a parent's default child (optionally only when it matches child_id)."""
    pid = str(parent_id or "").strip()
    if not pid:
        return False
    cid = str(child_id or "").strip()
    now = _now()
    with connect() as conn:
        if cid:
            cur = conn.execute(
                "UPDATE studio_assets SET default_child_id = '', updated_at = ? "
                "WHERE id = ? AND project_id = ? AND default_child_id = ?",
                (now, pid, project_id, cid),
            )
        else:
            cur = conn.execute(
                "UPDATE studio_assets SET default_child_id = '', updated_at = ? "
                "WHERE id = ? AND project_id = ? AND default_child_id != ''",
                (now, pid, project_id),
            )
        if cur.rowcount:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
        return bool(cur.rowcount)


def studio_asset_media_ids(project_id: str, studio_asset_id: str) -> list[str]:
    """All ComfyUI asset ids owned by one project studio asset (active + versions)."""
    with connect() as conn:
        row = conn.execute(
            "SELECT active_asset_id FROM studio_assets WHERE id = ? AND project_id = ?",
            (studio_asset_id, project_id),
        ).fetchone()
        if not row:
            return []
        ids: list[str] = []
        if row["active_asset_id"]:
            ids.append(str(row["active_asset_id"]))
        for ver in conn.execute(
            "SELECT asset_id FROM studio_asset_versions WHERE studio_asset_id = ?",
            (studio_asset_id,),
        ).fetchall():
            if ver["asset_id"]:
                ids.append(str(ver["asset_id"]))
    return list(dict.fromkeys(i for i in ids if i))


def asset_ids_referenced_outside_studio_asset(
    project_id: str, studio_asset_id: str
) -> list[str]:
    """ComfyUI asset ids still referenced elsewhere, for safe disk deletion."""
    pid = str(project_id or "").strip()
    sid = str(studio_asset_id or "").strip()
    if not pid or not sid:
        return []
    refs: set[str] = set()
    try:
        with connect() as conn:
            for row in conn.execute(
                "SELECT asset_id FROM shots WHERE project_id = ? AND asset_id != ''",
                (pid,),
            ).fetchall():
                refs.add(str(row[0]))
            for row in conn.execute(
                "SELECT sv.asset_id FROM shot_versions sv "
                "JOIN shots s ON s.id = sv.shot_id "
                "WHERE s.project_id = ? AND sv.asset_id != ''",
                (pid,),
            ).fetchall():
                refs.add(str(row[0]))
            for row in conn.execute(
                "SELECT active_asset_id FROM studio_assets "
                "WHERE project_id = ? AND id != ? AND active_asset_id != ''",
                (pid, sid),
            ).fetchall():
                refs.add(str(row[0]))
            for row in conn.execute(
                "SELECT sav.asset_id FROM studio_asset_versions sav "
                "JOIN studio_assets sa ON sa.id = sav.studio_asset_id "
                "WHERE sa.project_id = ? AND sav.studio_asset_id != ? "
                "AND sav.asset_id != ''",
                (pid, sid),
            ).fetchall():
                refs.add(str(row[0]))
            for row in conn.execute(
                "SELECT output_asset_id FROM cuts WHERE project_id = ? AND output_asset_id != ''",
                (pid,),
            ).fetchall():
                refs.add(str(row[0]))
            for row in conn.execute(
                "SELECT cover_asset_id FROM projects WHERE id = ? AND cover_asset_id != ''",
                (pid,),
            ).fetchall():
                refs.add(str(row[0]))
            for row in conn.execute(
                "SELECT covers_json FROM episodes WHERE project_id = ?",
                (pid,),
            ).fetchall():
                covers = _json_dict(row[0] if row else "{}")
                for value in covers.values():
                    aid = (
                        value.get("asset_id")
                        if isinstance(value, dict)
                        else value
                    )
                    if str(aid or "").strip():
                        refs.add(str(aid).strip())
            # Audio cues may reference this studio asset directly.
            for row in conn.execute(
                "SELECT asset_id, studio_asset_id FROM episode_audio_cues WHERE project_id = ?",
                (pid,),
            ).fetchall():
                if row["asset_id"]:
                    refs.add(str(row["asset_id"]))
                if str(row["studio_asset_id"] or "") == sid:
                    a = conn.execute(
                        "SELECT active_asset_id FROM studio_assets WHERE id = ?",
                        (sid,),
                    ).fetchone()
                    if a and a["active_asset_id"]:
                        refs.add(str(a["active_asset_id"]))
            for row in conn.execute(
                "SELECT asset_id FROM document_slots WHERE project_id = ? AND asset_id != ''",
                (pid,),
            ).fetchall():
                refs.add(str(row[0]))
    except sqlite3.Error:
        pass
    try:
        refs.update(asset_ids_in_other_projects(exclude_project_id=pid))
    except Exception:  # noqa: BLE001 - best-effort safety check
        pass
    refs.discard("")
    if not refs:
        return []
    return _expand_sibling_asset_ids(sorted(refs))


def update_studio_asset(project_id: str, studio_asset_id: str, payload: dict[str, Any]) -> bool:
    """Update a project asset's metadata, category, or active version."""
    now = _now()
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM studio_assets WHERE id = ? AND project_id = ?",
            (studio_asset_id, project_id),
        ).fetchone()
        if not row:
            return False
        kind = (
            _normalize_studio_asset_type(payload["type"], default="character")
            if "type" in payload
            else row["type"]
        )
        name = str(payload["name"]).strip()[:120] if "name" in payload else row["name"]
        summary = str(payload["summary"]).strip()[:500] if "summary" in payload else row["summary"]
        prompt = (
            str(payload["appearance_prompt"]).strip()[:2000]
            if "appearance_prompt" in payload
            else row["appearance_prompt"]
        )
        active_asset_id = (
            str(payload["active_asset_id"]).strip()
            if "active_asset_id" in payload
            else row["active_asset_id"]
        )
        if "active_version_id" in payload and "active_asset_id" not in payload:
            vrow = conn.execute(
                "SELECT asset_id FROM studio_asset_versions WHERE id = ? AND studio_asset_id = ?",
                (str(payload["active_version_id"]).strip(), studio_asset_id),
            ).fetchone()
            if vrow:
                active_asset_id = str(vrow["asset_id"] or "")
        cur_parent = (row["parent_id"] if "parent_id" in row.keys() else "") or ""
        parent_id = str(payload["parent_id"]).strip() if "parent_id" in payload else cur_parent
        if parent_id == studio_asset_id:
            parent_id = ""
        cur_lifecycle = (row["lifecycle"] if "lifecycle" in row.keys() else "active") or "active"
        lifecycle = cur_lifecycle
        if "lifecycle" in payload:
            candidate = str(payload["lifecycle"] or "").strip().lower()
            if candidate in {"active", "archived"}:
                lifecycle = candidate
        old_parent = cur_parent
        if (old_parent and parent_id != old_parent) or (
            old_parent and lifecycle == "archived" and cur_lifecycle != "archived"
        ):
            conn.execute(
                "UPDATE studio_assets SET default_child_id = '', updated_at = ? "
                "WHERE id = ? AND project_id = ? AND default_child_id = ?",
                (now, old_parent, project_id, studio_asset_id),
            )
        conn.execute(
            """UPDATE studio_assets
                  SET type = ?, name = ?, summary = ?, appearance_prompt = ?, active_asset_id = ?, parent_id = ?, lifecycle = ?, updated_at = ?
                WHERE id = ? AND project_id = ?""",
            (kind or "character", name or row["name"], summary, prompt, active_asset_id, parent_id, lifecycle, now, studio_asset_id, project_id),
        )
        version_id = str(payload.get("version_id") or "").strip()
        if version_id and ("state_label" in payload or "notes" in payload):
            vcur = conn.execute(
                "SELECT state_label, notes FROM studio_asset_versions WHERE id = ? AND studio_asset_id = ?",
                (version_id, studio_asset_id),
            ).fetchone()
            if vcur:
                sl = str(payload["state_label"]).strip()[:40] if "state_label" in payload else vcur["state_label"]
                nt = str(payload["notes"]).strip()[:500] if "notes" in payload else vcur["notes"]
                conn.execute(
                    "UPDATE studio_asset_versions SET state_label = ?, notes = ? WHERE id = ?",
                    (sl or "默认", nt, version_id),
                )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return True


def remove_studio_asset_version(project_id: str, studio_asset_id: str, version_id: str) -> bool:
    """Remove one version from a project asset and promote the next newest version if active."""
    now = _now()
    with connect() as conn:
        arow = conn.execute(
            "SELECT active_asset_id FROM studio_assets WHERE id = ? AND project_id = ?",
            (studio_asset_id, project_id),
        ).fetchone()
        if not arow:
            return False
        vrow = conn.execute(
            "SELECT id, asset_id FROM studio_asset_versions WHERE id = ? AND studio_asset_id = ?",
            (version_id, studio_asset_id),
        ).fetchone()
        if not vrow:
            return False
        conn.execute("DELETE FROM studio_asset_versions WHERE id = ?", (version_id,))
        remaining_rows = conn.execute(
            "SELECT asset_id, version, created_at FROM studio_asset_versions WHERE studio_asset_id = ?",
            (studio_asset_id,),
        ).fetchall()
        remaining = max(
            remaining_rows,
            key=lambda r: (str(r["created_at"] or ""), _version_sort_num(r["version"])),
            default=None,
        )
        next_aid = str(remaining["asset_id"]) if remaining else ""
        if str(arow["active_asset_id"] or "") == str(vrow["asset_id"] or ""):
            conn.execute(
                "UPDATE studio_assets SET active_asset_id = ?, updated_at = ? WHERE id = ?",
                (next_aid, now, studio_asset_id),
            )
        else:
            conn.execute("UPDATE studio_assets SET updated_at = ? WHERE id = ?", (now, studio_asset_id))
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return True


def merge_studio_assets(
    project_id: str,
    studio_asset_ids: list[str],
    *,
    name: str | None = None,
) -> dict[str, Any]:
    """Merge multiple project assets into one multi-version project asset."""
    clean_ids = list(dict.fromkeys(str(i or "").strip() for i in studio_asset_ids if str(i or "").strip()))
    if len(clean_ids) < 2:
        raise ValueError("need_at_least_two_assets")
    now = _now()
    with connect() as conn:
        ph = ",".join("?" * len(clean_ids))
        rows = {
            r["id"]: dict(r)
            for r in conn.execute(
                f"SELECT * FROM studio_assets WHERE project_id = ? AND id IN ({ph})",
                [project_id, *clean_ids],
            ).fetchall()
        }
        ordered_rows = [rows[i] for i in clean_ids if i in rows]
        if len(ordered_rows) < 2:
            raise ValueError("need_at_least_two_assets")
        primary = ordered_rows[0]
        primary_id = str(primary["id"])
        secondary_ids = [str(r["id"]) for r in ordered_rows[1:]]

        existing_aids = {
            str(r["asset_id"])
            for r in conn.execute(
                "SELECT asset_id FROM studio_asset_versions WHERE studio_asset_id = ?",
                (primary_id,),
            ).fetchall()
            if r["asset_id"]
        }
        next_num = conn.execute(
            "SELECT COUNT(*) AS c FROM studio_asset_versions WHERE studio_asset_id = ?",
            (primary_id,),
        ).fetchone()["c"]

        for sec in ordered_rows[1:]:
            sec_id = str(sec["id"])
            sec_versions = conn.execute(
                "SELECT * FROM studio_asset_versions WHERE studio_asset_id = ? ORDER BY created_at ASC",
                (sec_id,),
            ).fetchall()
            if not sec_versions and sec.get("active_asset_id"):
                sec_versions = [{"asset_id": sec["active_asset_id"], "state_label": sec["name"], "notes": ""}]
            for sv in sec_versions:
                aid = str(sv["asset_id"] or "").strip()
                if not aid or aid in existing_aids:
                    continue
                next_num += 1
                existing_aids.add(aid)
                conn.execute(
                    "INSERT INTO studio_asset_versions (id, studio_asset_id, state_label, version, asset_id, notes, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        _new_id("sav"),
                        primary_id,
                        str(sv["state_label"] or sec["name"] or "默认")[:40],
                        f"v{next_num}",
                        aid,
                        str(sv["notes"] or "")[:500],
                        now,
                    ),
                )
            # Re-point shot_asset_refs from secondary asset to primary asset
            for ref in conn.execute(
                "SELECT shot_id, sort_order FROM shot_asset_refs WHERE studio_asset_id = ?",
                (sec_id,),
            ).fetchall():
                conn.execute(
                    "INSERT OR IGNORE INTO shot_asset_refs (shot_id, studio_asset_id, sort_order) VALUES (?, ?, ?)",
                    (ref["shot_id"], primary_id, ref["sort_order"]),
                )
            conn.execute("DELETE FROM shot_asset_refs WHERE studio_asset_id = ?", (sec_id,))

        sec_ph = ",".join("?" * len(secondary_ids))
        conn.execute(
            f"UPDATE studio_assets SET default_child_id = '', updated_at = ? "
            f"WHERE project_id = ? AND default_child_id IN ({sec_ph})",
            [now, project_id, *secondary_ids],
        )
        conn.execute(
            f"DELETE FROM studio_assets WHERE project_id = ? AND id IN ({sec_ph})",
            [project_id, *secondary_ids],
        )
        new_name = str(name or "").strip()[:120] or primary["name"]
        conn.execute(
            "UPDATE studio_assets SET name = ?, updated_at = ? WHERE id = ?",
            (new_name, now, primary_id),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return {"id": primary_id, "merged": len(secondary_ids), "versions": next_num}


def delete_cut(project_id: str, cut_id: str) -> bool:
    now = _now()
    with connect() as conn:
        cur = conn.execute("DELETE FROM cuts WHERE id = ? AND project_id = ?", (cut_id, project_id))
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
            return True
    return False


_CUT_FILENAME_RE = re.compile(r"^v(\d+)(?:_(.+?))?$", re.IGNORECASE)
_CUT_VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}


def parse_cut_filename(filename: str) -> dict[str, Any] | None:
    """Parse ``vX[_note].ext`` cut filenames (e.g. ``v1.mp4``, ``v3_抖音古风bgm版.mp4``)."""
    stem = os.path.splitext(os.path.basename(str(filename or "")))[0].strip()
    if not stem:
        return None
    m = _CUT_FILENAME_RE.match(stem)
    if not m:
        return None
    return {
        "version": max(1, int(m.group(1))),
        "note": str(m.group(2) or "").strip(),
    }


def _episode_cuts_dirs(
    project_id: str,
    episode_id: str,
    *,
    output_root: str | None = None,
) -> tuple[str, list[str], dict[str, str]]:
    """Return ``(canonical_cuts_dir, existing_cuts_dirs, meta)`` for an episode."""
    with connect() as conn:
        proj = conn.execute(
            "SELECT id, title FROM projects WHERE id = ? AND lifecycle != 'archived'",
            (project_id,),
        ).fetchone()
        if not proj:
            raise KeyError("project_not_found")
        ep = conn.execute(
            "SELECT id, code, title FROM episodes WHERE id = ? AND project_id = ? AND lifecycle != 'archived'",
            (episode_id, project_id),
        ).fetchone()
        if not ep:
            raise KeyError("episode_not_found")

    root = os.path.abspath(output_root or _common().output_dir())
    projects_root = os.path.join(root, "Projects")
    proj_title = str(proj["title"] or "")
    ep_code = str(ep["code"] or "")
    ep_title = str(ep["title"] or "")
    ep_folder = (
        ep_title
        if (ep_code and ep_code in ep_title)
        else (f"{ep_code}_{ep_title}" if ep_code and ep_title else (ep_title or ep_code))
    )
    canonical_ep_dir = os.path.join(
        projects_root,
        _safe_path_segment(proj_title, "Project"),
        _safe_path_segment(ep_folder, "EP01"),
    )
    ep_dirs = _candidate_episode_dirs(projects_root, proj_title, ep_code, ep_title)
    base_ep_dir = ep_dirs[0] if ep_dirs else canonical_ep_dir
    canonical_cuts = os.path.join(base_ep_dir, "Cuts")
    existing_cuts: list[str] = []
    for d in ep_dirs:
        cdir = os.path.join(d, "Cuts")
        if os.path.isdir(cdir):
            existing_cuts.append(cdir)
    return canonical_cuts, existing_cuts, {"ep_code": ep_code, "ep_title": ep_title, "root": root}


def reserve_episode_cut_path(
    project_id: str,
    episode_id: str,
    *,
    note: str = "",
    ext: str = "mp4",
    output_root: str | None = None,
) -> tuple[str, str, str, str]:
    """Reserve ``Output/Projects/<Project>/<Episode>/Cuts/vX[_note].mp4`` atomically."""
    cuts_dir, existing_cuts, meta = _episode_cuts_dirs(project_id, episode_id, output_root=output_root)
    os.makedirs(cuts_dir, exist_ok=True)
    max_ver = 0
    for d in ([cuts_dir] + [x for x in existing_cuts if x != cuts_dir]):
        try:
            for name in os.listdir(d):
                parsed = parse_cut_filename(name)
                if parsed:
                    max_ver = max(max_ver, parsed["version"])
        except OSError:
            pass
    with connect() as conn:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM cuts WHERE project_id = ? AND episode_id = ?",
            (project_id, episode_id),
        ).fetchone()[0]
        max_ver = max(max_ver, int(cnt or 0))

    safe_note = _safe_path_segment(note, "") if str(note or "").strip() else ""
    ver = max_ver + 1
    while True:
        stem = f"v{ver}_{safe_note}" if safe_note else f"v{ver}"
        filename = f"{stem}.{ext}"
        abs_path = os.path.join(cuts_dir, filename)
        try:
            fd = os.open(abs_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
        except FileExistsError:
            ver += 1
            continue
        os.close(fd)
        break

    rel_subfolder = os.path.relpath(cuts_dir, meta["root"]).replace("\\", "/")
    ep_code = meta["ep_code"]
    cut_title = f"{ep_code} · {stem}" if ep_code else stem
    return abs_path, filename, rel_subfolder, cut_title


def sync_project_cuts_from_directory(
    project_id: str,
    *,
    episode_id: str = "",
    output_root: str | None = None,
    asset_resolver: Any | None = None,
) -> dict[str, Any]:
    """Scan ``Output/Projects/<Project>/<Episode>/Cuts/`` for ``vX[_note].mp4`` and record new cuts."""
    with connect() as conn:
        proj = conn.execute(
            "SELECT id, title FROM projects WHERE id = ? AND lifecycle != 'archived'",
            (project_id,),
        ).fetchone()
        if not proj:
            raise KeyError("project_not_found")
        if episode_id:
            eps = conn.execute(
                "SELECT id, code, title FROM episodes WHERE project_id = ? AND id = ? AND lifecycle != 'archived'",
                (project_id, episode_id),
            ).fetchall()
        else:
            eps = conn.execute(
                "SELECT id, code, title FROM episodes WHERE project_id = ? AND lifecycle != 'archived' ORDER BY sort_order ASC",
                (project_id,),
            ).fetchall()
        existing_cuts = {
            str(r["output_asset_id"])
            for r in conn.execute(
                "SELECT output_asset_id FROM cuts WHERE project_id = ? AND output_asset_id != ''",
                (project_id,),
            ).fetchall()
        }

    resolver = asset_resolver or _find_or_register_asset_id
    scanned = 0
    imported = 0
    skipped_existing = 0
    seen_files: set[str] = set()

    for ep in eps:
        ep_id = str(ep["id"])
        ep_code = str(ep["code"] or "")
        _canon, cuts_dirs, _meta = _episode_cuts_dirs(project_id, ep_id, output_root=output_root)
        items: list[tuple[int, str, str, str]] = []
        for cdir in cuts_dirs:
            try:
                names = sorted(os.listdir(cdir))
            except OSError:
                continue
            for name in names:
                full = os.path.join(cdir, name)
                fkey = os.path.normcase(os.path.abspath(full))
                if fkey in seen_files or not os.path.isfile(full):
                    continue
                if os.path.splitext(name)[1].lower() not in _CUT_VIDEO_EXTS:
                    continue
                parsed = parse_cut_filename(name)
                if not parsed:
                    continue
                seen_files.add(fkey)
                items.append((parsed["version"], parsed["note"], name, full))
        items.sort(key=lambda t: (t[0], t[2].lower()))
        for ver, note, _name, full in items:
            scanned += 1
            aid = str(resolver(full) or "").strip()
            if not aid:
                continue
            if aid in existing_cuts:
                skipped_existing += 1
                continue
            label = f"v{ver}" + (f" · {note}" if note else "")
            cut_title = f"{ep_code} · {label}" if ep_code else label
            record_cut(project_id, ep_id, cut_title, aid, 0.0)
            existing_cuts.add(aid)
            imported += 1

    return {"ok": True, "scanned": scanned, "imported": imported, "skipped_existing": skipped_existing}


_STUDIO_TYPE_LABELS = {
    "character": "角色",
    "scene": "场景",
    "prop": "物品",
    "poster": "海报",
    "storyboard_ref": "分镜参考",
    "style_ref": "风格参考",
    "bgm": "BGM",
    "sfx": "音效",
    "dialogue": "台词",
    "voice_ref": "音色",
}


_AUDIO_ASSET_TYPES = ("bgm", "sfx", "dialogue", "voice_ref")


def list_studio_asset_choices(project_choice: str, *, audio_only: bool = False) -> list[str]:
    """Formatted project asset choices for WaxaLoadProjectAsset / WaxaLoadProjectAudio node dropdowns."""
    choices = ["<none>"]
    project_id = parse_project_choice(project_choice)
    if not project_id:
        return choices
    try:
        with connect() as conn:
            if audio_only:
                ph = ",".join("?" * len(_AUDIO_ASSET_TYPES))
                rows = conn.execute(
                    f"SELECT id, type, name FROM studio_assets WHERE project_id = ? AND lifecycle != 'archived' "
                    f"AND type IN ({ph}) ORDER BY type ASC, created_at ASC",
                    (project_id, *_AUDIO_ASSET_TYPES),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, type, name FROM studio_assets WHERE project_id = ? AND lifecycle != 'archived' "
                    "ORDER BY type ASC, created_at ASC",
                    (project_id,),
                ).fetchall()
        for r in rows:
            t = _normalize_studio_asset_type(r["type"], default="style_ref")
            t_lbl = _STUDIO_TYPE_LABELS.get(t, t or "资产")
            choices.append(f"{t_lbl} · {r['name']} [{r['id']}]")
    except Exception:  # noqa: BLE001
        pass
    return choices


def list_studio_audio_choices(project_choice: str) -> list[str]:
    """Formatted audio asset choices for WaxaLoadProjectAudio node dropdowns."""
    return list_studio_asset_choices(project_choice, audio_only=True)


def list_studio_assets_structured(project_choice: str, *, media_kind: str = "all") -> list[dict[str, Any]]:
    """Return structured studio assets with resolved media metadata for ComfyUI Load node panels."""
    project_id = parse_project_choice(project_choice)
    if not project_id:
        return []
    try:
        with connect() as conn:
            rows = conn.execute(
                "SELECT id, type, name, active_asset_id FROM studio_assets "
                "WHERE project_id = ? AND lifecycle != 'archived' ORDER BY type ASC, created_at ASC",
                (project_id,),
            ).fetchall()
    except Exception:  # noqa: BLE001
        return []
    aids = [str(r["active_asset_id"]) for r in rows if r["active_asset_id"]]
    media_map = resolve_media_map(aids) if aids else {}
    out: list[dict[str, Any]] = []
    mk = str(media_kind or "all").strip().lower()
    for r in rows:
        t = _normalize_studio_asset_type(r["type"], default="style_ref")
        aid = str(r["active_asset_id"] or "")
        med = media_map.get(aid) if aid else None
        actual_kind = str((med or {}).get("kind") or ("audio" if t in _AUDIO_ASSET_TYPES else "image")).lower()
        if mk == "audio":
            if t not in _AUDIO_ASSET_TYPES and actual_kind != "audio":
                continue
        elif mk == "video":
            if actual_kind != "video":
                continue
        elif mk == "image":
            if t in _AUDIO_ASSET_TYPES or actual_kind in ("audio", "video"):
                continue
        out.append({
            "id": str(r["id"]),
            "type": t,
            "type_label": _STUDIO_TYPE_LABELS.get(t, t),
            "name": str(r["name"] or ""),
            "active_asset_id": aid,
            "media": med,
        })
    return out


def resolve_studio_asset_media(project_choice: str, asset_choice: str) -> dict[str, Any]:
    """Resolve a project asset choice string to its active media path and studio_asset_id."""
    text = str(asset_choice or "").strip()
    if not text or text == "<none>":
        return {}
    sa_id = ""
    m = re.search(r"\[(sa_[a-f0-9]+)\]$", text)
    if m:
        sa_id = m.group(1)
    else:
        project_id = parse_project_choice(project_choice)
        with connect() as conn:
            if project_id:
                row = conn.execute(
                    "SELECT id FROM studio_assets WHERE project_id = ? AND (id = ? OR name = ?) AND lifecycle != 'archived' LIMIT 1",
                    (project_id, text, text),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT id FROM studio_assets WHERE (id = ? OR name = ?) AND lifecycle != 'archived' LIMIT 1",
                    (text, text),
                ).fetchone()
            if row:
                sa_id = str(row["id"])
    if not sa_id:
        return {}
    with connect() as conn:
        row = conn.execute("SELECT * FROM studio_assets WHERE id = ?", (sa_id,)).fetchone()
    if not row:
        return {}
    aid = str(row["active_asset_id"] or "").strip()
    media = resolve_media_map([aid]).get(aid, {}) if aid else {}
    return {
        "studio_asset_id": sa_id,
        "project_id": str(row["project_id"]),
        "type": str(row["type"]),
        "name": str(row["name"]),
        "asset_id": aid,
        "media": media,
    }


def extract_project_asset_refs_from_prompt(prompt_graph: Any, project_id: str) -> list[str]:
    """Extract referenced ``studio_asset_id`` values from a ComfyUI prompt workflow graph."""
    if not isinstance(prompt_graph, dict) or not project_id:
        return []
    found: list[str] = []
    candidate_filenames: list[str] = []
    for node in prompt_graph.values():
        if not isinstance(node, dict):
            continue
        cls = str(node.get("class_type") or "")
        inputs = node.get("inputs") or {}
        if not isinstance(inputs, dict):
            continue
        if cls in {"WaxaLoadProjectAsset", "WaxaLoadProjectAudio", "WaxaLoadProjectVideo"}:
            raw = str(inputs.get("asset") or inputs.get("studio_asset_id") or "").strip()
            m = re.search(r"\[(sa_[a-f0-9]+)\]$", raw)
            if m:
                found.append(m.group(1))
            elif raw.startswith("sa_"):
                found.append(raw)
            sel_raw = inputs.get("selection_json")
            if sel_raw:
                try:
                    sel_obj = json.loads(sel_raw) if isinstance(sel_raw, str) else sel_raw
                    items = sel_obj.get("selected", []) if isinstance(sel_obj, dict) else (sel_obj if isinstance(sel_obj, list) else [])
                    for item in items:
                        sid = str((item.get("id") if isinstance(item, dict) else item) or "").strip()
                        if sid.startswith("sa_"):
                            found.append(sid)
                except Exception:  # noqa: BLE001
                    pass
        elif cls in {"LoadImage", "LoadImageMask", "LoadAudio", "VHS_LoadAudio", "VHS_LoadAudioUpload"}:
            fn = str(inputs.get("image") or inputs.get("audio") or inputs.get("audio_file") or "").strip()
            if fn:
                candidate_filenames.append(os.path.basename(fn).lower())

    if candidate_filenames:
        with connect() as conn:
            sa_rows = conn.execute(
                "SELECT id, active_asset_id FROM studio_assets WHERE project_id = ? AND lifecycle != 'archived'",
                (project_id,),
            ).fetchall()
            sav_rows = conn.execute(
                "SELECT sav.studio_asset_id, sav.asset_id FROM studio_asset_versions sav "
                "JOIN studio_assets sa ON sa.id = sav.studio_asset_id "
                "WHERE sa.project_id = ? AND sa.lifecycle != 'archived'",
                (project_id,),
            ).fetchall()
        aid_to_sa: dict[str, str] = {}
        for r in sav_rows:
            if r["asset_id"]:
                aid_to_sa.setdefault(str(r["asset_id"]), str(r["studio_asset_id"]))
        for r in sa_rows:
            if r["active_asset_id"]:
                aid_to_sa.setdefault(str(r["active_asset_id"]), str(r["id"]))
        media_map = resolve_media_map(list(aid_to_sa.keys()))
        name_to_sa: dict[str, str] = {}
        for aid, m in media_map.items():
            p = str(m.get("path") or "")
            if p:
                name_to_sa[os.path.basename(p).lower()] = aid_to_sa[aid]
        for fn in candidate_filenames:
            sa_id = name_to_sa.get(fn)
            if sa_id:
                found.append(sa_id)

    return list(dict.fromkeys(found))


# ------------------------------------------------------------------ node integration helpers


def list_project_choices() -> list[str]:
    """Formatted choices for ComfyUI Save-to-Project node dropdowns."""
    choices = ["<none>"]
    try:
        with connect() as conn:
            rows = conn.execute(
                "SELECT id, title FROM projects WHERE lifecycle != 'archived' ORDER BY updated_at DESC"
            ).fetchall()
        for r in rows:
            choices.append(f"{r['title']} [{r['id']}]")
    except Exception:  # noqa: BLE001
        pass
    return choices


def list_node_project_choices() -> list[str]:
    """Project dropdown choices for Save-to-Project nodes (projects + '+ 新项目')."""
    choices: list[str] = []
    try:
        with connect() as conn:
            rows = conn.execute(
                "SELECT id, title FROM projects WHERE lifecycle != 'archived' ORDER BY updated_at DESC"
            ).fetchall()
        for r in rows:
            choices.append(f"{r['title']} [{r['id']}]")
    except Exception:  # noqa: BLE001
        pass
    choices.append(NEW_PROJECT_CHOICE)
    return choices


def parse_project_choice(choice: str) -> str:
    text = str(choice or "").strip()
    if not text or text in ("<none>", "+ 新项目", "新项目"):
        return ""
    match = re.search(r"\[(proj_[a-f0-9]+)\]$", text)
    if match:
        return match.group(1)
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM projects WHERE (id = ? OR title = ?) AND lifecycle != 'archived' LIMIT 1",
            (text, text),
        ).fetchone()
        return row["id"] if row else ""


AUTO_EPISODE_CHOICE = "<自动 (最新编辑单集)>"
NEW_EPISODE_CHOICE = "+ 新单集"
NEW_PROJECT_CHOICE = "+ 新项目"


def list_episode_choices(project_choice: str) -> list[str]:
    """Formatted episode choices for ComfyUI Save-to-Project node dropdowns."""
    choices = [AUTO_EPISODE_CHOICE, NEW_EPISODE_CHOICE]
    project_id = parse_project_choice(project_choice)
    if not project_id:
        return choices
    try:
        with connect() as conn:
            rows = conn.execute(
                "SELECT id, code, title FROM episodes WHERE project_id = ? AND lifecycle != 'archived' "
                "ORDER BY sort_order ASC, created_at ASC",
                (project_id,),
            ).fetchall()
        for r in rows:
            code = str(r["code"] or "").strip()
            title = str(r["title"] or "").strip()
            label = f"{code} · {title}" if code and title and code not in title else (title or code)
            choices.append(f"{label} [{r['id']}]")
    except Exception:  # noqa: BLE001
        pass
    return choices


def list_episode_options(project_id: str) -> list[dict[str, Any]]:
    """Structured active episode list for project UI dropdowns."""
    pid = parse_project_choice(project_id)
    if not pid:
        return []
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, code, title, kind, sort_order FROM episodes "
            "WHERE project_id = ? AND lifecycle != 'archived' "
            "ORDER BY sort_order ASC, created_at ASC",
            (pid,),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "code": r["code"],
            "title": r["title"],
            "kind": r["kind"],
            "sort_order": r["sort_order"],
        }
        for r in rows
    ]


def _resolve_or_create_project_for_node(project_choice: str) -> tuple[str, str]:
    text = str(project_choice or "").strip()
    if not text or text in ("<none>", NEW_PROJECT_CHOICE, "新项目"):
        return "", ""
    pid = parse_project_choice(text)
    if pid:
        with connect() as conn:
            row = conn.execute("SELECT id, title FROM projects WHERE id = ?", (pid,)).fetchone()
            if row:
                return str(row["id"]), str(row["title"])
    if re.search(r"\[proj_[a-f0-9]+\]$", text):
        return "", ""
    created = create_project({"title": text})
    return str(created["id"]), str(created["title"])


def _resolve_or_create_episode_for_node(project_id: str, episode_choice: str) -> dict[str, str]:
    text = str(episode_choice or "").strip()
    with connect() as conn:
        if not text or text in (AUTO_EPISODE_CHOICE, NEW_EPISODE_CHOICE, "新单集", "<auto>", "auto"):
            row = conn.execute(
                "SELECT id, code, title FROM episodes WHERE project_id = ? AND lifecycle != 'archived' "
                "ORDER BY updated_at DESC, sort_order DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            if row:
                return {"id": str(row["id"]), "code": str(row["code"]), "title": str(row["title"])}
        else:
            m = re.search(r"\[(ep_[a-f0-9]+)\]$", text)
            if m:
                row = conn.execute(
                    "SELECT id, code, title FROM episodes WHERE project_id = ? AND id = ? LIMIT 1",
                    (project_id, m.group(1)),
                ).fetchone()
                if row:
                    return {"id": str(row["id"]), "code": str(row["code"]), "title": str(row["title"])}
            else:
                row = conn.execute(
                    "SELECT id, code, title FROM episodes WHERE project_id = ? AND (code = ? OR title = ? OR id = ?) "
                    "AND lifecycle != 'archived' LIMIT 1",
                    (project_id, text, text, text),
                ).fetchone()
                if row:
                    return {"id": str(row["id"]), "code": str(row["code"]), "title": str(row["title"])}

    if text and text not in (AUTO_EPISODE_CHOICE, NEW_EPISODE_CHOICE, "新单集", "<auto>", "auto"):
        if not re.search(r"\[ep_[a-f0-9]+\]$", text):
            created = create_episode(project_id, {"title": text})
            return {"id": str(created["id"]), "code": str(created["code"]), "title": str(created["title"])}

    created = create_episode(project_id, {"code": "EP01", "title": "第一集"})
    return {"id": str(created["id"]), "code": str(created["code"]), "title": str(created["title"])}


def resolve_node_save_target(
    project_choice: str,
    *,
    episode_choice: str = "",
    act: str = "",
    scene: str = "",
    clip: str = "",
    clip_mode: str = "update",
    title: str = "",
    description: str = "",
) -> dict[str, Any]:
    """Resolve exact project/episode/act/scene/clip/version slot before saving a file."""
    project_id, project_title = _resolve_or_create_project_for_node(project_choice)
    if not project_id:
        return {"linked": False, "reason": "no_project"}

    ep = _resolve_or_create_episode_for_node(project_id, episode_choice)
    episode_id = ep["id"]
    ep_code = ep["code"]
    ep_title = ep["title"]

    act_raw = str(act or "").strip()
    scene_raw = str(scene or "").strip()
    clip_raw = str(clip or "").strip()
    mode = "insert" if str(clip_mode or "").strip().lower() == "insert" else "update"
    clean_title = str(title or "").strip()[:120]

    with connect() as conn:
        active_shots = [
            dict(r)
            for r in conn.execute(
                "SELECT id, act, scene, title, timeline_order FROM shots "
                "WHERE project_id = ? AND episode_id = ? AND lifecycle != 'archived' "
                "ORDER BY timeline_order ASC, created_at ASC",
                (project_id, episode_id),
            ).fetchall()
        ]

        target_shot_id: str | None = None
        insert_after_shot_id: str | None = None
        insert_before_shot_id: str | None = None
        version_num = 1
        pad_empty_count = 0
        pad_empty_scenes: list[str] = []

        if not act_raw and not scene_raw and not clip_raw:
            if active_shots:
                last = active_shots[-1]
                act_label = last["act"] or "第一幕"
                scene_label = last["scene"] or "SCN 1"
                matching = [
                    s for s in active_shots
                    if (s["act"] or "第一幕") == act_label and (s["scene"] or "SCN 1") == scene_label
                ]
                clip_num = len(matching) + 1
                insert_after_shot_id = last["id"]
            else:
                act_label = "第一幕"
                scene_label = "SCN 1"
                clip_num = 1
        else:
            if act_raw:
                act_label = _norm_act_label(act_raw)
            else:
                act_label = (active_shots[-1]["act"] or "第一幕") if active_shots else "第一幕"

            act_shots = [s for s in active_shots if (s["act"] or "第一幕") == act_label]

            if scene_raw:
                scene_label = _norm_scene_label(scene_raw)
            else:
                scene_label = (act_shots[-1]["scene"] or "SCN 1") if act_shots else "SCN 1"

            matching = [s for s in act_shots if (s["scene"] or "SCN 1") == scene_label]
            if not matching and scene_raw:
                target_scene_num = _parse_scene_num(scene_label) or 1
                max_scene_num = max(
                    (_parse_scene_num(s["scene"] or "SCN 1") or 1 for s in act_shots),
                    default=0,
                )
                if target_scene_num > max_scene_num + 1:
                    pad_empty_scenes = [f"SCN {n}" for n in range(max_scene_num + 1, target_scene_num)]
            m_clip = re.search(r"(\d+)", clip_raw) if clip_raw else None
            clip_pos = max(1, int(m_clip.group(1))) if m_clip else None

            if clip_pos is not None and clip_pos <= len(matching):
                if mode == "insert":
                    clip_num = clip_pos
                    if clip_pos == 1:
                        insert_before_shot_id = str(matching[0]["id"])
                    else:
                        insert_after_shot_id = str(matching[clip_pos - 2]["id"])
                else:
                    target_shot = matching[clip_pos - 1]
                    target_shot_id = str(target_shot["id"])
                    clip_num = clip_pos
                    cnt = conn.execute(
                        "SELECT COUNT(*) AS c FROM shot_versions WHERE shot_id = ?",
                        (target_shot_id,),
                    ).fetchone()["c"]
                    version_num = int(cnt) + 1
            else:
                clip_num = clip_pos if clip_pos is not None else (len(matching) + 1)
                if clip_pos is not None and clip_pos > len(matching):
                    pad_empty_count = clip_pos - len(matching) - 1
                if matching:
                    insert_after_shot_id = matching[-1]["id"]
                elif act_shots:
                    insert_after_shot_id = act_shots[-1]["id"]
                elif active_shots:
                    insert_after_shot_id = active_shots[-1]["id"]

    act_num = _parse_act_num(act_label) or 1
    scene_num = _parse_scene_num(scene_label) or 1

    ep_folder = (
        ep_title
        if (ep_code and ep_code in ep_title)
        else (f"{ep_code}_{ep_title}" if ep_code and ep_title else (ep_title or ep_code))
    )
    rel_dir = os.path.join(
        "Projects",
        _safe_path_segment(project_title, "Project"),
        _safe_path_segment(ep_folder, "EP01"),
    )
    safe_title = _safe_path_segment(clean_title, "") if clean_title else ""
    stem = f"Act{act_num:02d}_Scn{scene_num:02d}_Clip{clip_num:03d}"
    if safe_title:
        stem += f"_{safe_title}"
    stem += f"_v{version_num}"

    return {
        "linked": True,
        "project_id": project_id,
        "project_title": project_title,
        "episode_id": episode_id,
        "episode_code": ep_code,
        "episode_title": ep_title,
        "act_label": act_label,
        "scene_label": scene_label,
        "act_num": act_num,
        "scene_num": scene_num,
        "clip_num": clip_num,
        "version_num": version_num,
        "target_shot_id": target_shot_id,
        "insert_after_shot_id": insert_after_shot_id,
        "insert_before_shot_id": insert_before_shot_id,
        "pad_empty_count": pad_empty_count,
        "pad_empty_scenes": pad_empty_scenes,
        "title": clean_title,
        "description": str(description or "").strip()[:2000],
        "rel_dir": rel_dir,
        "filename_stem": stem,
    }


def _sibling_asset_ids(con: sqlite3.Connection, asset_ids: list[str]) -> dict[str, list[str]]:
    """Map each asset_id to all asset_ids sharing the same file path in assets.db."""
    clean = list(dict.fromkeys(str(aid).strip() for aid in asset_ids if str(aid or "").strip()))
    if not clean:
        return {}
    try:
        ph = ",".join("?" * len(clean))
        rows = con.execute(
            f"SELECT a.id, ac.path FROM assets a "
            f"JOIN asset_contents ac ON ac.id = a.content_id WHERE a.id IN ({ph})",
            clean,
        ).fetchall()
    except sqlite3.OperationalError:
        return {aid: [aid] for aid in clean}
    raw_by_id = {str(r[0]): str(r[1] or "") for r in rows}
    raw_paths = list(dict.fromkeys(p for p in raw_by_id.values() if p))
    by_path: dict[str, list[str]] = {}
    if raw_paths:
        used_mv = False
        fcon = _open_flags_ro(con)
        if fcon is not None:
            try:
                pkeys = list(dict.fromkeys(p.replace("\\", "/").lower() for p in raw_paths))
                for i in range(0, len(pkeys), 400):
                    chunk = pkeys[i : i + 400]
                    pph = ",".join("?" * len(chunk))
                    for r in fcon.execute(
                        f"SELECT asset_id, path_key FROM waxa_asset_mv WHERE path_key IN ({pph})",
                        chunk,
                    ).fetchall():
                        by_path.setdefault(str(r[1] or ""), []).append(str(r[0]))
                used_mv = True
            except sqlite3.Error:
                by_path.clear()
            finally:
                fcon.close()
        if not used_mv:
            for i in range(0, len(raw_paths), 400):
                chunk = raw_paths[i : i + 400]
                pph = ",".join("?" * len(chunk))
                for r in con.execute(
                    f"SELECT a.id, ac.path FROM assets a "
                    f"JOIN asset_contents ac ON ac.id = a.content_id "
                    f"WHERE ac.path IN ({pph})",
                    chunk,
                ).fetchall():
                    by_path.setdefault(str(r[1] or "").replace("\\", "/").lower(), []).append(str(r[0]))
    out: dict[str, list[str]] = {}
    for aid in clean:
        lp = raw_by_id.get(aid, "").replace("\\", "/").lower()
        sibs = by_path.get(lp, [aid]) if lp else [aid]
        out[aid] = list(dict.fromkeys([aid, *sibs]))
    return out


def get_asset_attrs_map(asset_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Read unified {title, description, tags} from ComfyUI's assets.db (folding duplicate-path rows)."""
    clean = list(dict.fromkeys(str(aid).strip() for aid in asset_ids if str(aid or "").strip()))
    if not clean:
        return {}
    try:
        db_path_str = _common().assets_db_path()
    except Exception:  # noqa: BLE001
        return {}
    if not db_path_str or not os.path.exists(db_path_str):
        return {}
    try:
        con = _common().open_assets_ro(db_path_str)
    except Exception:  # noqa: BLE001
        return {}
    try:
        sib_map = _sibling_asset_ids(con, clean)
        all_ids = list(dict.fromkeys(s for sibs in sib_map.values() for s in sibs))
        if not all_ids:
            return {}
        meta_by_id: dict[str, dict[str, Any]] = {}
        tags_by_id: dict[str, list[str]] = {}
        for i in range(0, len(all_ids), 400):
            chunk = all_ids[i : i + 400]
            ph = ",".join("?" * len(chunk))
            for r in con.execute(f"SELECT id, user_metadata FROM assets WHERE id IN ({ph})", chunk).fetchall():
                meta_by_id[str(r[0])] = _json_dict(r[1])
            for r in con.execute(f"SELECT asset_id, tag_name FROM asset_tags WHERE asset_id IN ({ph})", chunk).fetchall():
                tname = str(r[1] or "").strip()
                if tname and tname != "missing" and not tname.startswith("waxa:"):
                    tags_by_id.setdefault(str(r[0]), []).append(tname)
        result: dict[str, dict[str, Any]] = {}
        for aid in clean:
            title = ""
            desc = ""
            merged_tags: list[str] = []
            seen_tags: set[str] = set()
            for sid in sib_map.get(aid, [aid]):
                m = meta_by_id.get(sid, {})
                if not title and m.get("waxa_title"):
                    title = str(m["waxa_title"]).strip()
                if not desc and m.get("waxa_description"):
                    desc = str(m["waxa_description"]).strip()
                for t in tags_by_id.get(sid, []):
                    if t not in seen_tags:
                        seen_tags.add(t)
                        merged_tags.append(t)
            result[aid] = {"title": title, "description": desc, "tags": merged_tags}
        return result
    except Exception:  # noqa: BLE001
        return {}
    finally:
        con.close()


def sync_asset_attrs(
    asset_id: str,
    *,
    title: str | None = None,
    description: str | None = None,
    tags: list[str] | None = None,
    merge_tags: bool = False,
) -> None:
    """Persist unified title/description/tags into ComfyUI's assets.db across sibling rows."""
    aid = str(asset_id or "").strip()
    if not aid or (title is None and description is None and tags is None):
        return
    try:
        db_path_str = _common().assets_db_path()
        if not db_path_str or not os.path.exists(db_path_str):
            return
        con = sqlite3.connect(db_path_str, timeout=30.0)
        con.row_factory = sqlite3.Row
    except Exception:  # noqa: BLE001
        return
    try:
        sib_ids = _sibling_asset_ids(con, [aid]).get(aid, [aid])
        ph = ",".join("?" * len(sib_ids))
        rows = con.execute(f"SELECT id, user_metadata FROM assets WHERE id IN ({ph})", sib_ids).fetchall()
        for r in rows:
            meta = _json_dict(r["user_metadata"])
            changed = False
            if title is not None:
                clean_title = str(title).strip()[:200]
                if clean_title:
                    if meta.get("waxa_title") != clean_title:
                        meta["waxa_title"] = clean_title
                        changed = True
                elif "waxa_title" in meta:
                    meta.pop("waxa_title", None)
                    changed = True
            if description is not None:
                clean_desc = str(description).strip()[:2000]
                if clean_desc:
                    if meta.get("waxa_description") != clean_desc:
                        meta["waxa_description"] = clean_desc
                        changed = True
                elif "waxa_description" in meta:
                    meta.pop("waxa_description", None)
                    changed = True
            if changed:
                con.execute(
                    "UPDATE assets SET user_metadata = ? WHERE id = ?",
                    (json.dumps(meta, ensure_ascii=False), str(r["id"])),
                )

        if tags is not None:
            clean_tags = list(dict.fromkeys(
                str(t).strip() for t in tags
                if str(t or "").strip() and str(t).strip() != "missing" and not str(t).strip().startswith("waxa:")
            ))
            for sid in sib_ids:
                existing = [
                    str(tr[0])
                    for tr in con.execute("SELECT tag_name FROM asset_tags WHERE asset_id = ?", (sid,)).fetchall()
                ]
                if merge_tags:
                    for t in clean_tags:
                        if t not in existing:
                            con.execute(
                                "INSERT OR IGNORE INTO asset_tags (asset_id, tag_name, origin, added_at) "
                                "VALUES (?, ?, 'manual', datetime('now'))",
                                (sid, t),
                            )
                else:
                    # Keep system/bookkeeping tags ('missing', 'waxa:*', and 'output' if already present and not explicitly omitted? Keep 'missing'/'waxa:*' always; if user removed 'output' in editor allow it, else keep 'output' if not mentioned)
                    keep_sys = [t for t in existing if t == "missing" or t.startswith("waxa:")]
                    desired = list(dict.fromkeys([*keep_sys, *clean_tags]))
                    for t in existing:
                        if t not in desired:
                            con.execute("DELETE FROM asset_tags WHERE asset_id = ? AND tag_name = ?", (sid, t))
                    for t in desired:
                        if t not in existing:
                            con.execute(
                                "INSERT OR IGNORE INTO asset_tags (asset_id, tag_name, origin, added_at) "
                                "VALUES (?, ?, 'manual', datetime('now'))",
                                (sid, t),
                            )
        con.commit()
    except Exception:  # noqa: BLE001
        pass
    finally:
        con.close()


def sync_shot_attrs_from_asset(
    asset_id: str,
    *,
    title: str | None = None,
    description: str | None = None,
) -> None:
    """Propagate waxa_title / waxa_description edits back to matching storyboard shots."""
    aid = str(asset_id or "").strip()
    if not aid or (title is None and description is None):
        return
    sib_ids = [aid]
    try:
        db_path_str = _common().assets_db_path()
        if db_path_str and os.path.exists(db_path_str):
            con = _common().open_assets_ro(db_path_str)
            try:
                sib_ids = _sibling_asset_ids(con, [aid]).get(aid, [aid])
            finally:
                con.close()
    except Exception:  # noqa: BLE001
        pass
    now = _now()
    ph = ",".join("?" * len(sib_ids))
    with connect() as conn:
        rows = conn.execute(f"SELECT id, title, prompt FROM shots WHERE asset_id IN ({ph})", sib_ids).fetchall()
        for r in rows:
            new_title = str(title).strip()[:120] if title is not None else r["title"]
            if title is not None and not new_title:
                new_title = r["title"]
            new_prompt = str(description).strip()[:4000] if description is not None else r["prompt"]
            conn.execute(
                "UPDATE shots SET title = ?, prompt = ?, updated_at = ? WHERE id = ?",
                (new_title, new_prompt, now, r["id"]),
            )


def set_asset_title_description(asset_id: str, title: str = "", description: str = "") -> None:
    """Persist waxa_title / waxa_description into ComfyUI's assets.user_metadata."""
    clean_title = str(title or "").strip()[:200]
    clean_desc = str(description or "").strip()[:2000]
    if not clean_title and not clean_desc:
        return
    sync_asset_attrs(
        asset_id,
        title=clean_title if clean_title else None,
        description=clean_desc if clean_desc else None,
    )


def attach_node_saved_asset(
    target: dict[str, Any],
    asset_id: str,
    *,
    workflow_name: str = "",
    asset_refs: list[str] | None = None,
) -> dict[str, Any]:
    """Attach a saved asset to the pre-resolved project/episode/act/scene/clip target."""
    if not target.get("linked") or not asset_id:
        return {"attached": False, "reason": "no_project_or_asset"}

    resolve_media_map([asset_id], persist=True)
    project_id = str(target["project_id"])
    episode_id = str(target["episode_id"])
    now = _now()
    clean_refs = list(dict.fromkeys(str(r).strip() for r in (asset_refs or []) if str(r or "").strip()))

    def _save_refs(conn: sqlite3.Connection, sid: str) -> None:
        for idx, ref_id in enumerate(clean_refs):
            conn.execute(
                "INSERT OR IGNORE INTO shot_asset_refs (shot_id, studio_asset_id, sort_order) VALUES (?, ?, ?)",
                (sid, ref_id, idx),
            )

    target_shot_id = target.get("target_shot_id")
    if target_shot_id:
        res = add_shot_version(str(target_shot_id), asset_id, workflow_name=workflow_name)
        with connect() as conn:
            if target.get("title") or target.get("description"):
                row = conn.execute("SELECT title, prompt FROM shots WHERE id = ?", (target_shot_id,)).fetchone()
                cur_title = str(row["title"] or "") if row else ""
                cur_prompt = str(row["prompt"] or "") if row else ""
                if target.get("title") and (not cur_title or cur_title.startswith(("Clip ", "镜头 ", "ComfyUI", "空镜"))):
                    conn.execute(
                        "UPDATE shots SET title = ?, updated_at = ? WHERE id = ?",
                        (str(target["title"])[:120], now, target_shot_id),
                    )
                if target.get("description") and not cur_prompt.strip():
                    conn.execute(
                        "UPDATE shots SET prompt = ?, updated_at = ? WHERE id = ?",
                        (str(target["description"])[:4000], now, target_shot_id),
                    )
            if clean_refs:
                _save_refs(conn, str(target_shot_id))
            conn.execute("UPDATE episodes SET updated_at = ? WHERE id = ?", (now, episode_id))
        return {"attached": True, "project_id": project_id, "episode_id": episode_id, "shot_id": target_shot_id, **res}

    pad_empty_scenes = [str(s) for s in (target.get("pad_empty_scenes") or []) if str(s or "").strip()]
    pad_scene_ids: list[str] = []
    for scn_label in pad_empty_scenes:
        pad_scn_shot = create_shot(
            project_id,
            episode_id,
            {
                "act": target.get("act_label") or "第一幕",
                "scene": scn_label,
                "title": "空镜",
                "asset_id": "",
            },
        )
        pad_scene_ids.append(str(pad_scn_shot["id"]))

    pad_empty_count = max(0, int(target.get("pad_empty_count") or 0))
    pad_ids: list[str] = []
    for _ in range(pad_empty_count):
        pad_shot = create_shot(
            project_id,
            episode_id,
            {
                "act": target.get("act_label") or "第一幕",
                "scene": target.get("scene_label") or "SCN 1",
                "title": "空镜",
                "asset_id": "",
            },
        )
        pad_ids.append(str(pad_shot["id"]))

    shot_title = str(target.get("title") or "").strip() or f"Clip {target.get('clip_num', 1)}"
    shot_desc = str(target.get("description") or "").strip()
    created = create_shot(
        project_id,
        episode_id,
        {
            "act": target.get("act_label") or "第一幕",
            "scene": target.get("scene_label") or "SCN 1",
            "title": shot_title,
            "prompt": shot_desc,
            "asset_id": asset_id,
        },
    )
    new_sid = str(created["id"])
    inserted_ids = [*pad_scene_ids, *pad_ids, new_sid]
    inserted_set = set(inserted_ids)
    insert_after = target.get("insert_after_shot_id")
    insert_before = target.get("insert_before_shot_id")
    with connect() as conn:
        active_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id FROM shots WHERE project_id = ? AND episode_id = ? AND lifecycle != 'archived' "
                "ORDER BY timeline_order ASC, created_at ASC",
                (project_id, episode_id),
            ).fetchall()
        ]
        pool = [r["id"] for r in active_rows if r["id"] not in inserted_set]
        if insert_before and insert_before in pool:
            idx = pool.index(insert_before)
            ordered = pool[:idx] + inserted_ids + pool[idx:]
        elif insert_after and insert_after in pool:
            idx = pool.index(insert_after) + 1
            ordered = pool[:idx] + inserted_ids + pool[idx:]
        else:
            ordered = pool + inserted_ids
        for order, sid in enumerate(ordered, start=1):
            conn.execute("UPDATE shots SET timeline_order = ?, updated_at = ? WHERE id = ?", (order, now, sid))
        if clean_refs:
            _save_refs(conn, new_sid)
        conn.execute("UPDATE episodes SET updated_at = ? WHERE id = ?", (now, episode_id))
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))

    return {
        "attached": True,
        "project_id": project_id,
        "episode_id": episode_id,
        "shot_id": new_sid,
        "version": "v1",
        **created,
    }


def attach_asset_from_node(
    project_choice: str,
    asset_id: str,
    *,
    target_kind: str = "shot",
    episode_code: str = "",
    target_name: str = "",
    workflow_name: str = "",
) -> dict[str, Any]:
    """Attach a newly saved ComfyUI asset directly into a project's shot or studio asset."""
    project_id = parse_project_choice(project_choice)
    if not project_id or not asset_id:
        return {"attached": False, "reason": "no_project_or_asset"}
    target_kind = _normalize_studio_asset_type(target_kind, default="shot")

    with connect() as conn:
        proj = conn.execute("SELECT id, cover_asset_id FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            return {"attached": False, "reason": "project_not_found"}

        if target_kind in _STUDIO_TYPE_LABELS:
            name = (target_name or "").strip()[:120] or f"新{target_kind}"
            existing = conn.execute(
                "SELECT id FROM studio_assets WHERE project_id = ? AND type = ? AND name = ? AND lifecycle != 'archived' LIMIT 1",
                (project_id, target_kind, name),
            ).fetchone()
            if existing:
                res = add_studio_asset_version(existing["id"], asset_id, notes=workflow_name)
                return {"attached": True, "project_id": project_id, "kind": target_kind, **res}
            res = create_studio_asset(project_id, {"type": target_kind, "name": name, "active_asset_id": asset_id})
            return {"attached": True, "project_id": project_id, "kind": target_kind, **res}

        # Default: attach to episode shot
        ep = None
        if episode_code.strip():
            ep = conn.execute(
                "SELECT id FROM episodes WHERE project_id = ? AND (code = ? OR title = ? OR id = ?) LIMIT 1",
                (project_id, episode_code.strip(), episode_code.strip(), episode_code.strip()),
            ).fetchone()
        if ep is None:
            ep = conn.execute(
                "SELECT id FROM episodes WHERE project_id = ? AND lifecycle != 'archived' ORDER BY sort_order ASC LIMIT 1",
                (project_id,),
            ).fetchone()
        if ep is None:
            ep_data = create_episode(project_id, {"code": episode_code.strip() or "EP01", "title": "第一集"})
            episode_id = ep_data["id"]
        else:
            episode_id = ep["id"]

        shot_name = (target_name or "").strip()[:120]
        if shot_name:
            existing_shot = conn.execute(
                "SELECT id FROM shots WHERE project_id = ? AND episode_id = ? AND (title = ? OR code = ?) AND lifecycle != 'archived' LIMIT 1",
                (project_id, episode_id, shot_name, shot_name),
            ).fetchone()
            if existing_shot:
                res = add_shot_version(existing_shot["id"], asset_id, workflow_name=workflow_name)
                return {"attached": True, "project_id": project_id, "episode_id": episode_id, "kind": "shot", **res}

    res = create_shot(
        project_id,
        episode_id,
        {"title": shot_name or "ComfyUI 生成镜头", "asset_id": asset_id},
    )
    return {"attached": True, "project_id": project_id, "episode_id": episode_id, "kind": "shot", **res}


def record_cut(project_id: str, episode_id: str | None, title: str, asset_id: str, duration_sec: float) -> dict[str, Any]:
    now = _now()
    cid = _new_id("cut")
    with connect() as conn:
        conn.execute(
            """INSERT INTO cuts (id, project_id, episode_id, title, stage, output_asset_id, duration_sec, notes, created_at, updated_at)
               VALUES (?, ?, ?, ?, 'editing', ?, ?, '', ?, ?)""",
            (cid, project_id, episode_id, title[:120], asset_id, duration_sec, now, now),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    _persist_asset_ids([asset_id])
    return {"id": cid, "title": title, "output_asset_id": asset_id, "duration_sec": duration_sec}


def _sibling_asset_ids_by_path(asset_id: str) -> list[str]:
    """Return [asset_id, ...siblings sharing the same disk path] so retired/pruned rows still match."""
    aid = str(asset_id or "").strip()
    if not aid:
        return []
    ids = [aid]
    target_path = ""
    db_path_str = ""
    found_in_assets_db = False
    try:
        db_path_str = _common().assets_db_path()
        if os.path.exists(db_path_str):
            con = sqlite3.connect(_readonly_uri(db_path_str), uri=True, timeout=10)
            try:
                row = con.execute(
                    "SELECT a.content_id, ac.path FROM assets a JOIN asset_contents ac ON ac.id = a.content_id WHERE a.id = ?",
                    (aid,),
                ).fetchone()
                if row:
                    found_in_assets_db = True
                    cid, target_path = row[0], str(row[1] or "")
                    if cid:
                        for r in con.execute(
                            "SELECT id FROM assets WHERE content_id = ?",
                            (cid,),
                        ).fetchall():
                            sid = str(r[0] or "").strip()
                            if sid and sid not in ids:
                                ids.append(sid)
            finally:
                con.close()
    except Exception:  # noqa: BLE001
        pass

    try:
        with connect() as conn:
            if not target_path:
                prow = conn.execute(
                    "SELECT path FROM asset_paths WHERE asset_id = ? LIMIT 1",
                    (aid,),
                ).fetchone()
                if prow and prow["path"]:
                    target_path = str(prow["path"])
            if target_path:
                for r in conn.execute(
                    "SELECT asset_id FROM asset_paths WHERE path = ? OR LOWER(path) = LOWER(?)",
                    (target_path, target_path),
                ).fetchall():
                    sid = str(r["asset_id"] or "").strip()
                    if sid and sid not in ids:
                        ids.append(sid)
    except Exception:  # noqa: BLE001
        pass

    if not found_in_assets_db and target_path and db_path_str and os.path.exists(db_path_str):
        try:
            con = sqlite3.connect(_readonly_uri(db_path_str), uri=True, timeout=10)
            try:
                for r in con.execute(
                    "SELECT a.id FROM assets a JOIN asset_contents ac ON ac.id = a.content_id "
                    "WHERE ac.path = ? OR LOWER(ac.path) = LOWER(?)",
                    (target_path, target_path),
                ).fetchall():
                    sid = str(r[0] or "").strip()
                    if sid and sid not in ids:
                        ids.append(sid)
            finally:
                con.close()
        except Exception:  # noqa: BLE001
            pass
    return ids


def _chunked(items: list[str], size: int = 400) -> list[list[str]]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def _expand_sibling_asset_ids(asset_ids: list[str]) -> list[str]:
    """Expand asset ids with rows sharing the same disk path or content id.

    Project references can point at an older/retired asset row while the asset
    picker still shows a sibling row of the same file.  Expanding in bulk keeps
    the "already used" filters consistent without opening one database
    connection per id.
    """

    ids = list(dict.fromkeys(
        str(asset_id or "").strip()
        for asset_id in asset_ids
        if str(asset_id or "").strip()
    ))
    if not ids:
        return []

    found = set(ids)
    paths: set[str] = set()
    content_ids: set[str] = set()
    version_sets: set[str] = set()
    studio_rows: list[Any] = []
    try:
        with connect() as conn:
            for chunk in _chunked(ids):
                ph = ",".join("?" * len(chunk))
                studio_rows.extend(
                    conn.execute(
                        f"SELECT asset_id, path FROM asset_paths WHERE asset_id IN ({ph})",
                        chunk,
                    ).fetchall()
                )
    except sqlite3.Error:
        studio_rows = []

    try:
        assets_db = _common().assets_db_path()
    except Exception:  # noqa: BLE001
        assets_db = ""
    assets_exists = bool(assets_db and os.path.exists(assets_db))

    if assets_exists:
        try:
            con = sqlite3.connect(
                _readonly_uri(assets_db), uri=True, timeout=10,
                check_same_thread=False,
            )
            try:
                for chunk in _chunked(ids):
                    ph = ",".join("?" * len(chunk))
                    for _aid, cid, path, meta_raw in con.execute(
                        "SELECT a.id, a.content_id, ac.path, a.user_metadata FROM assets a "
                        "LEFT JOIN asset_contents ac ON ac.id = a.content_id "
                        f"WHERE a.id IN ({ph})",
                        chunk,
                    ).fetchall():
                        cid_text = str(cid or "").strip()
                        if cid_text:
                            content_ids.add(cid_text)
                        path_text = str(path or "").strip().lower()
                        if path_text:
                            paths.add(path_text)
                        try:
                            meta = json.loads(meta_raw or "{}")
                        except (TypeError, ValueError):
                            meta = {}
                        version = meta.get("waxa_version") if isinstance(meta, dict) else None
                        if isinstance(version, dict):
                            set_id = str(version.get("set") or "").strip()
                            if set_id:
                                version_sets.add(set_id)
            finally:
                con.close()
        except sqlite3.Error:
            pass

    for row in studio_rows:
        raw_path = row["path"] if hasattr(row, "keys") else row[1]
        path_text = str(raw_path or "").strip().lower()
        if path_text:
            paths.add(path_text)

    if not paths and not content_ids and not version_sets:
        return sorted(found)

    try:
        with connect() as conn:
            for chunk in _chunked(sorted(paths)):
                ph = ",".join("?" * len(chunk))
                for row in conn.execute(
                    f"SELECT asset_id FROM asset_paths WHERE LOWER(path) IN ({ph})",
                    chunk,
                ).fetchall():
                    sid = str(row[0] or "").strip()
                    if sid:
                        found.add(sid)
    except sqlite3.Error:
        pass

    if assets_exists:
        try:
            con = sqlite3.connect(
                _readonly_uri(assets_db), uri=True, timeout=10,
                check_same_thread=False,
            )
            try:
                for chunk in _chunked(sorted(content_ids)):
                    ph = ",".join("?" * len(chunk))
                    for row in con.execute(
                        f"SELECT id FROM assets WHERE content_id IN ({ph})",
                        chunk,
                    ).fetchall():
                        sid = str(row[0] or "").strip()
                        if sid:
                            found.add(sid)
                for chunk in _chunked(sorted(paths)):
                    ph = ",".join("?" * len(chunk))
                    for row in con.execute(
                        "SELECT a.id FROM assets a "
                        "JOIN asset_contents ac ON ac.id = a.content_id "
                        f"WHERE LOWER(ac.path) IN ({ph})",
                        chunk,
                    ).fetchall():
                        sid = str(row[0] or "").strip()
                        if sid:
                            found.add(sid)
                for chunk in _chunked(sorted(version_sets)):
                    ph = ",".join("?" * len(chunk))
                    for row in con.execute(
                        "SELECT id FROM assets "
                        "WHERE json_valid(user_metadata) "
                        "AND json_extract(user_metadata, '$.waxa_version.set') "
                        f"IN ({ph})",
                        chunk,
                    ).fetchall():
                        sid = str(row[0] or "").strip()
                        if sid:
                            found.add(sid)
            finally:
                con.close()
        except sqlite3.Error:
            pass

    return sorted(found)


def projects_for_asset(asset_id: str) -> list[dict[str, Any]]:
    """Return every active project referencing ``asset_id`` (in shots, assets, cuts, or cover)."""
    aid = str(asset_id or "").strip()
    if not aid:
        return []
    path = db_path()
    if not os.path.exists(path):
        return []
    all_ids = _sibling_asset_ids_by_path(aid)
    ph = ",".join("?" * len(all_ids))
    with connect() as conn:
        rows = conn.execute(
            f"""
            SELECT p.id, p.title, 'shot' AS ref_kind, s.title AS target_name, s.episode_id
              FROM shots s
              JOIN projects p ON p.id = s.project_id
             WHERE p.lifecycle != 'archived' AND s.lifecycle != 'archived' AND s.asset_id IN ({ph})
            UNION
            SELECT p.id, p.title, 'shot' AS ref_kind, s.title AS target_name, s.episode_id
              FROM shot_versions sv
              JOIN shots s ON s.id = sv.shot_id
              JOIN projects p ON p.id = s.project_id
             WHERE p.lifecycle != 'archived' AND s.lifecycle != 'archived' AND sv.asset_id IN ({ph})
            UNION
            SELECT p.id, p.title, sa.type AS ref_kind, sa.name AS target_name, '' AS episode_id
              FROM studio_assets sa
              JOIN projects p ON p.id = sa.project_id
             WHERE p.lifecycle != 'archived' AND sa.lifecycle != 'archived' AND sa.active_asset_id IN ({ph})
            UNION
            SELECT p.id, p.title, sa.type AS ref_kind, sa.name AS target_name, '' AS episode_id
              FROM studio_asset_versions sav
              JOIN studio_assets sa ON sa.id = sav.studio_asset_id
              JOIN projects p ON p.id = sa.project_id
             WHERE p.lifecycle != 'archived' AND sa.lifecycle != 'archived' AND sav.asset_id IN ({ph})
            UNION
            SELECT p.id, p.title, 'cut' AS ref_kind, c.title AS target_name, coalesce(c.episode_id, '') AS episode_id
              FROM cuts c
              JOIN projects p ON p.id = c.project_id
             WHERE p.lifecycle != 'archived' AND c.output_asset_id IN ({ph})
            UNION
            SELECT p.id, p.title, 'cover' AS ref_kind, '项目封面' AS target_name, '' AS episode_id
              FROM projects p
             WHERE p.lifecycle != 'archived' AND p.cover_asset_id IN ({ph})
            """,
            [*all_ids, *all_ids, *all_ids, *all_ids, *all_ids, *all_ids],
        ).fetchall()

    by_project: dict[str, dict[str, Any]] = {}
    for r in rows:
        pid = r["id"]
        entry = by_project.get(pid)
        detail = str(r["target_name"] or "").strip()
        if entry is None:
            by_project[pid] = {
                "id": pid,
                "title": r["title"],
                "episode_id": r["episode_id"] or "",
                "refs": [detail] if detail else [],
            }
        elif detail and detail not in entry["refs"]:
            entry["refs"].append(detail)
    return list(by_project.values())


def asset_ids_in_other_projects(exclude_project_id: str = "") -> list[str]:
    """Asset ids referenced by projects other than ``exclude_project_id``.

    Uses the same reference set as :func:`projects_for_asset`: shots and their
    versions, project studio assets and their versions, cuts, and project
    covers.  The read-only query makes the asset picker's "exclude other
    projects" filter cheap enough to run server-side on every page.  Archived
    projects, episodes, shots and assets still count as “already used”: moving
    them into the archive keeps them inside the project, so they must not
    reappear as new picker candidates.
    """

    exclude = str(exclude_project_id or "").strip()
    path = db_path()
    if not os.path.exists(path):
        return []
    try:
        con = sqlite3.connect(
            _readonly_uri(path), uri=True, timeout=10, check_same_thread=False
        )
    except sqlite3.Error:
        return []
    try:
        rows = con.execute(
            """
            WITH refs(asset_id, project_id) AS (
                SELECT s.asset_id, s.project_id
                  FROM shots s
                  JOIN projects p ON p.id = s.project_id
                 WHERE s.asset_id != ''
                UNION ALL
                SELECT sv.asset_id, s.project_id
                  FROM shot_versions sv
                  JOIN shots s ON s.id = sv.shot_id
                  JOIN projects p ON p.id = s.project_id
                 WHERE sv.asset_id != ''
                UNION ALL
                SELECT sa.active_asset_id, sa.project_id
                  FROM studio_assets sa
                  JOIN projects p ON p.id = sa.project_id
                 WHERE sa.active_asset_id != ''
                UNION ALL
                SELECT sav.asset_id, sa.project_id
                  FROM studio_asset_versions sav
                  JOIN studio_assets sa ON sa.id = sav.studio_asset_id
                  JOIN projects p ON p.id = sa.project_id
                 WHERE sav.asset_id != ''
                UNION ALL
                SELECT c.output_asset_id, c.project_id
                  FROM cuts c
                  JOIN projects p ON p.id = c.project_id
                 WHERE c.output_asset_id != ''
                UNION ALL
                SELECT p.cover_asset_id, p.id
                  FROM projects p
                 WHERE p.cover_asset_id != ''
            )
            SELECT DISTINCT asset_id
              FROM refs
             WHERE project_id != ?
            """,
            (exclude,),
        ).fetchall()
        return _expand_sibling_asset_ids(
            [str(row[0]) for row in rows if row and row[0]]
        )
    except sqlite3.Error:
        return []
    finally:
        con.close()


def asset_ids_in_other_episodes(
    project_id: str, exclude_episode_id: str = ""
) -> list[str]:
    """Asset ids referenced by other episodes of ``project_id``.

    This is the narrower sibling of :func:`asset_ids_in_other_projects`: it
    only looks inside the given project and ignores the episode currently
    being edited.  It covers shots, their versions and episode-scoped cuts,
    including archived episodes/shots because archiving keeps the reference
    inside the project.
    """

    pid = str(project_id or "").strip()
    exclude = str(exclude_episode_id or "").strip()
    if not pid:
        return []
    path = db_path()
    if not os.path.exists(path):
        return []
    try:
        con = sqlite3.connect(
            _readonly_uri(path), uri=True, timeout=10, check_same_thread=False
        )
    except sqlite3.Error:
        return []
    try:
        rows = con.execute(
            """
            WITH refs(asset_id) AS (
                SELECT s.asset_id
                  FROM shots s
                  JOIN projects p ON p.id = s.project_id
                  JOIN episodes e ON e.id = s.episode_id AND e.project_id = s.project_id
                 WHERE s.project_id = ?
                   AND s.episode_id != ?
                   AND s.asset_id != ''
                UNION ALL
                SELECT sv.asset_id
                  FROM shot_versions sv
                  JOIN shots s ON s.id = sv.shot_id
                  JOIN projects p ON p.id = s.project_id
                  JOIN episodes e ON e.id = s.episode_id AND e.project_id = s.project_id
                 WHERE s.project_id = ?
                   AND s.episode_id != ?
                   AND sv.asset_id != ''
                UNION ALL
                SELECT c.output_asset_id
                  FROM cuts c
                  JOIN projects p ON p.id = c.project_id
                  JOIN episodes e ON e.id = c.episode_id AND e.project_id = c.project_id
                 WHERE c.project_id = ?
                   AND c.episode_id IS NOT NULL
                   AND c.episode_id != ''
                   AND c.episode_id != ?
                   AND c.output_asset_id != ''
            )
            SELECT DISTINCT asset_id FROM refs
            """,
            (pid, exclude, pid, exclude, pid, exclude),
        ).fetchall()
        return _expand_sibling_asset_ids(
            [str(row[0]) for row in rows if row and row[0]]
        )
    except sqlite3.Error:
        return []
    finally:
        con.close()


def asset_ids_in_episode(project_id: str, episode_id: str) -> list[str]:
    """Every asset referenced by one episode, including archived shots.

    Used by the storyboard import picker so assets already placed in the
    current episode never reappear as candidates, whether the shot is active,
    archived, or referenced through a shot version / episode cut.
    """

    pid = str(project_id or "").strip()
    eid = str(episode_id or "").strip()
    if not pid or not eid:
        return []
    path = db_path()
    if not os.path.exists(path):
        return []
    try:
        con = sqlite3.connect(
            _readonly_uri(path), uri=True, timeout=10, check_same_thread=False
        )
    except sqlite3.Error:
        return []
    try:
        rows = con.execute(
            """
            SELECT s.asset_id
              FROM shots s
             WHERE s.project_id = ? AND s.episode_id = ? AND s.asset_id != ''
            UNION
            SELECT sv.asset_id
              FROM shot_versions sv
              JOIN shots s ON s.id = sv.shot_id
             WHERE s.project_id = ? AND s.episode_id = ? AND sv.asset_id != ''
            UNION
            SELECT c.output_asset_id
              FROM cuts c
             WHERE c.project_id = ? AND c.episode_id = ? AND c.output_asset_id != ''
            """,
            (pid, eid, pid, eid, pid, eid),
        ).fetchall()
        return _expand_sibling_asset_ids(
            [str(row[0]) for row in rows if row and row[0]]
        )
    except sqlite3.Error:
        return []
    finally:
        con.close()


# ------------------------------------------------------------------ directory sync


_CLIP_FILENAME_RE = re.compile(
    r"^act(\d+)_scn(\d+)_clip(\d+)(?:_(.+?))?_v(\d+)(?:_\d+)?$",
    re.IGNORECASE,
)

_SYNC_MEDIA_EXTS = {
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif",
    ".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi",
    ".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac",
}

_SYNC_MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".gif": "image/gif",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".m4v": "video/x-m4v",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
}


def parse_project_clip_filename(filename: str) -> dict[str, Any] | None:
    """Parse ``actXX_scnXX_clipXXX[_title]_vX[_N].ext`` (case-insensitive)."""
    stem = os.path.splitext(os.path.basename(str(filename or "")))[0].strip()
    if not stem:
        return None
    match = _CLIP_FILENAME_RE.match(stem)
    if not match:
        return None
    act_num = max(1, int(match.group(1)))
    scene_num = max(1, int(match.group(2)))
    clip_num = max(1, int(match.group(3)))
    title = str(match.group(4) or "").strip()
    version_num = max(1, int(match.group(5)))
    return {
        "act_num": act_num,
        "scene_num": scene_num,
        "clip_num": clip_num,
        "title": title,
        "version_num": version_num,
    }


def _find_or_register_asset_id(file_path: str) -> str:
    """Look up an asset_id in ComfyUI's assets DB by path, or register it in place."""
    abs_path = os.path.abspath(file_path)
    db_path = _common().assets_db_path()
    if os.path.exists(db_path):
        try:
            con = _common().open_assets_ro(db_path)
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
        except Exception:  # noqa: BLE001
            pass

    try:
        from app.assets.services.ingest import register_file_in_place

        ext = os.path.splitext(abs_path)[1].lower()
        mime = _SYNC_MIME_BY_EXT.get(ext, "application/octet-stream")
        result = register_file_in_place(abs_path, os.path.basename(abs_path), ["output"], mime)
        raw_id = getattr(getattr(result, "ref", None), "id", None) or getattr(
            getattr(result, "asset", None), "id", None
        )
        if raw_id:
            asset_id = str(raw_id)
            _common().strip_upload_tag(asset_id)
            return asset_id
    except Exception:  # noqa: BLE001
        pass
    return ""


def _candidate_episode_dirs(
    projects_root: str,
    project_title: str,
    ep_code: str,
    ep_title: str,
) -> list[str]:
    """Return existing directories under ``Projects/<project>/`` matching this episode."""
    if not os.path.isdir(projects_root):
        return []

    proj_candidates = [
        _safe_path_segment(project_title, "Project"),
        project_title.strip(),
    ]
    proj_dirs: list[str] = []
    seen_proj: set[str] = set()
    for name in proj_candidates:
        if not name:
            continue
        pdir = os.path.join(projects_root, name)
        key = os.path.normcase(os.path.abspath(pdir))
        if key not in seen_proj and os.path.isdir(pdir):
            seen_proj.add(key)
            proj_dirs.append(pdir)

    if not proj_dirs:
        return []

    ep_folder = (
        ep_title
        if (ep_code and ep_code in ep_title)
        else (f"{ep_code}_{ep_title}" if ep_code and ep_title else (ep_title or ep_code))
    )
    ep_names = {
        n.lower()
        for n in (
            _safe_path_segment(ep_folder, "EP01"),
            _safe_path_segment(ep_title, ""),
            _safe_path_segment(ep_code, ""),
            ep_folder.strip(),
            ep_title.strip(),
            ep_code.strip(),
        )
        if n
    }
    code_lower = ep_code.strip().lower()

    matched: list[str] = []
    seen_ep: set[str] = set()
    for pdir in proj_dirs:
        try:
            entries = sorted(os.listdir(pdir))
        except OSError:
            continue
        for entry in entries:
            full = os.path.join(pdir, entry)
            if not os.path.isdir(full):
                continue
            low = entry.lower()
            is_match = low in ep_names or (
                bool(code_lower)
                and (
                    low == code_lower
                    or low.startswith(f"{code_lower}_")
                    or low.startswith(f"{code_lower} ")
                    or low.startswith(f"{code_lower}.")
                )
            )
            if is_match:
                key = os.path.normcase(os.path.abspath(full))
                if key not in seen_ep:
                    seen_ep.add(key)
                    matched.append(full)
    return matched


def sync_episode_from_directory(
    project_id: str,
    episode_id: str,
    *,
    output_root: str | None = None,
    asset_resolver: Any | None = None,
) -> dict[str, Any]:
    """Scan ``Output/Projects/<project>/<episode>/`` and attach matching clips."""
    with connect() as conn:
        proj = conn.execute(
            "SELECT id, title FROM projects WHERE id = ? AND lifecycle != 'archived'",
            (project_id,),
        ).fetchone()
        if not proj:
            raise KeyError("project_not_found")
        ep = conn.execute(
            "SELECT id, code, title FROM episodes WHERE id = ? AND project_id = ? AND lifecycle != 'archived'",
            (episode_id, project_id),
        ).fetchone()
        if not ep:
            raise KeyError("episode_not_found")
        existing_rows = conn.execute(
            "SELECT s.asset_id AS a1, sv.asset_id AS a2 FROM shots s "
            "LEFT JOIN shot_versions sv ON sv.shot_id = s.id "
            "WHERE s.project_id = ? AND s.episode_id = ? AND s.lifecycle != 'archived'",
            (project_id, episode_id),
        ).fetchall()

    existing_asset_ids: set[str] = set()
    for r in existing_rows:
        if r["a1"]:
            existing_asset_ids.add(str(r["a1"]))
        if r["a2"]:
            existing_asset_ids.add(str(r["a2"]))

    root = os.path.abspath(output_root or _common().output_dir())
    projects_root = os.path.join(root, "Projects")
    dirs = _candidate_episode_dirs(
        projects_root,
        str(proj["title"] or ""),
        str(ep["code"] or ""),
        str(ep["title"] or ""),
    )

    resolver = asset_resolver or _find_or_register_asset_id
    parsed_items: list[tuple[tuple[int, int, int, int, str], str, dict[str, Any]]] = []
    skipped_unmatched = 0

    for d in dirs:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for name in names:
            full = os.path.join(d, name)
            if not os.path.isfile(full):
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext not in _SYNC_MEDIA_EXTS:
                continue
            parsed = parse_project_clip_filename(name)
            if not parsed:
                skipped_unmatched += 1
                continue
            sort_key = (
                parsed["act_num"],
                parsed["scene_num"],
                parsed["clip_num"],
                parsed["version_num"],
                name.lower(),
            )
            parsed_items.append((sort_key, full, parsed))

    parsed_items.sort(key=lambda item: item[0])

    imported = 0
    skipped_existing = 0
    skipped_unregistered = 0
    for _sort_key, full, parsed in parsed_items:
        asset_id = str(resolver(full) or "").strip()
        if not asset_id:
            skipped_unregistered += 1
            continue
        if asset_id in existing_asset_ids:
            skipped_existing += 1
            continue
        target = resolve_node_save_target(
            project_id,
            episode_choice=episode_id,
            act=str(parsed["act_num"]),
            scene=str(parsed["scene_num"]),
            clip=str(parsed["clip_num"]),
            clip_mode="update",
            title=parsed["title"],
        )
        attach_node_saved_asset(target, asset_id)
        existing_asset_ids.add(asset_id)
        imported += 1

    return {
        "ok": True,
        "dirs": dirs,
        "scanned": len(parsed_items),
        "imported": imported,
        "skipped_existing": skipped_existing,
        "skipped_unmatched": skipped_unmatched,
        "skipped_unregistered": skipped_unregistered,
    }


def _count_asset_references(conn: sqlite3.Connection, asset_id: str) -> int:
    """Count total active references to ``asset_id`` across projects, shots, studio assets, and cuts."""
    aid = str(asset_id or "").strip()
    if not aid:
        return 0
    total = 0
    queries = (
        "SELECT COUNT(*) FROM shots WHERE lifecycle != 'archived' AND asset_id = ?",
        "SELECT COUNT(*) FROM shot_versions sv JOIN shots s ON s.id = sv.shot_id "
        "WHERE s.lifecycle != 'archived' AND sv.asset_id = ?",
        "SELECT COUNT(*) FROM studio_assets WHERE lifecycle != 'archived' AND active_asset_id = ?",
        "SELECT COUNT(*) FROM studio_asset_versions sav JOIN studio_assets sa ON sa.id = sav.studio_asset_id "
        "WHERE sa.lifecycle != 'archived' AND sav.asset_id = ?",
        "SELECT COUNT(*) FROM cuts WHERE output_asset_id = ?",
        "SELECT COUNT(*) FROM projects WHERE lifecycle != 'archived' AND cover_asset_id = ?",
    )
    for sql in queries:
        row = conn.execute(sql, (aid,)).fetchone()
        if row:
            total += int(row[0] or 0)
    # A shot's active asset_id is also stored in shot_versions; count distinct logical usages
    # by subtracting 1 when both shots.asset_id and shot_versions.asset_id point to the same shot.
    overlap = conn.execute(
        "SELECT COUNT(*) FROM shots s JOIN shot_versions sv ON sv.shot_id = s.id "
        "WHERE s.lifecycle != 'archived' AND s.asset_id = ? AND sv.asset_id = ?",
        (aid, aid),
    ).fetchone()
    if overlap:
        total = max(0, total - int(overlap[0] or 0))
    return total


def _unique_dest_path(target_dir: str, stem: str, ext: str) -> str:
    candidate = os.path.join(target_dir, f"{stem}{ext}")
    if not os.path.exists(candidate):
        return candidate
    idx = 1
    while True:
        candidate = os.path.join(target_dir, f"{stem}_{idx}{ext}")
        if not os.path.exists(candidate):
            return candidate
        idx += 1


def _retarget_asset_path_in_db(old_path: str, new_path: str, asset_id: str = "") -> bool:
    """Update ComfyUI's assets/asset_contents path in-place (works in both ComfyUI and standalone)."""
    retargeted = False
    try:
        try:
            from .organize import _retarget_content
        except ImportError:
            from organize import _retarget_content  # type: ignore[no-redef]
        retargeted = bool(_retarget_content(old_path, new_path))
    except Exception:  # noqa: BLE001
        retargeted = False
    if retargeted:
        return True
    try:
        db_path_str = _common().assets_db_path()
        if not db_path_str or not os.path.exists(db_path_str):
            return False
        con = sqlite3.connect(db_path_str, timeout=30.0)
        try:
            old_abs = os.path.abspath(old_path)
            new_abs = os.path.abspath(new_path)
            new_name = os.path.basename(new_abs)
            cids = [
                r[0]
                for r in con.execute(
                    "SELECT id FROM asset_contents WHERE lower(path) = ?",
                    (old_abs.lower(),),
                ).fetchall()
            ]
            if asset_id:
                arow = con.execute("SELECT content_id FROM assets WHERE id = ?", (asset_id,)).fetchone()
                if arow and arow[0] and arow[0] not in cids:
                    cids.append(arow[0])
            if not cids and not asset_id:
                return False

            existing = con.execute(
                "SELECT id FROM asset_contents WHERE lower(path) = ? LIMIT 1",
                (new_abs.lower(),),
            ).fetchone()
            if existing:
                target_cid = existing[0]
                con.execute("UPDATE asset_contents SET is_missing = 0 WHERE id = ?", (target_cid,))
                if cids:
                    ph = ",".join("?" * len(cids))
                    con.execute(
                        f"UPDATE assets SET content_id = ?, name = ?, updated_at = datetime('now') WHERE content_id IN ({ph})",
                        [target_cid, new_name, *cids],
                    )
                    old_only = [c for c in cids if c != target_cid]
                    if old_only:
                        oph = ",".join("?" * len(old_only))
                        con.execute(f"UPDATE asset_contents SET is_missing = 1 WHERE id IN ({oph})", old_only)
                if asset_id:
                    con.execute(
                        "UPDATE assets SET content_id = ?, name = ?, updated_at = datetime('now') WHERE id = ?",
                        (target_cid, new_name, asset_id),
                    )
            else:
                if not cids:
                    return False
                ph = ",".join("?" * len(cids))
                con.execute(
                    f"UPDATE asset_contents SET path = ?, is_missing = 0 WHERE id IN ({ph})",
                    [new_abs, *cids],
                )
                con.execute(
                    f"UPDATE assets SET name = ?, updated_at = datetime('now') WHERE content_id IN ({ph})",
                    [new_name, *cids],
                )
            con.commit()
            return True
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return False


def _default_reconcile_move(old_path: str, new_path: str, copy_only: bool) -> str:
    """Move or copy ``old_path`` -> ``new_path`` and sync ComfyUI's asset DB. Returns resulting asset_id."""
    import shutil

    os.makedirs(os.path.dirname(new_path), exist_ok=True)
    if copy_only:
        shutil.copy2(old_path, new_path)
        return _find_or_register_asset_id(new_path)

    shutil.move(old_path, new_path)
    if not _retarget_asset_path_in_db(old_path, new_path):
        try:
            try:
                from .organize import _reseed_output
            except ImportError:
                from organize import _reseed_output  # type: ignore[no-redef]
            _reseed_output()
        except Exception:  # noqa: BLE001
            pass
    return _find_or_register_asset_id(new_path)


def _ops_module():
    try:
        from . import waxa_ops
    except ImportError:
        import waxa_ops  # type: ignore
    return waxa_ops


def _operation_log_path() -> str:
    return _ops_module().operation_log_path(db_path())


def _log_operation(
    operation_id: str,
    action: str,
    phase: str,
    **details: Any,
) -> None:
    _ops_module().try_log_event(
        db_path(),
        operation_id,
        action,
        phase,
        **details,
    )


def _update_studio_asset_path_in_tx(
    conn: sqlite3.Connection,
    asset_id: str,
    old_path: str,
    new_path: str,
) -> None:
    if not asset_id:
        return
    conn.execute(
        "INSERT INTO asset_paths (asset_id, path, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(asset_id) DO UPDATE SET path = excluded.path, "
        "updated_at = excluded.updated_at",
        (asset_id, os.path.abspath(new_path), time.time()),
    )


def _insert_reconciled_shot_in_tx(
    conn: sqlite3.Connection,
    project_id: str,
    episode_id: str,
    *,
    act: str,
    scene: str,
    title: str,
    asset_id: str,
    lifecycle: str = "active",
    asset_refs: list[str] | None = None,
) -> dict[str, Any]:
    """Insert a shot + initial version inside an existing SQLite transaction."""

    now = _now()
    sid = _new_id("shot")
    row = conn.execute(
        "SELECT COALESCE(MAX(timeline_order), 0) AS m FROM shots WHERE episode_id = ?",
        (episode_id,),
    ).fetchone()
    order = int(row["m"] or 0) + 1
    code = f"S{order:02d}"
    conn.execute(
        """INSERT INTO shots
           (id, project_id, episode_id, timeline_order, code, act, scene, title,
            shot_size, camera_move, seconds, trim_in_sec, trim_out_sec, prompt,
            dialogue_sfx, active_version_id, asset_id, lifecycle, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, '中景', '', 5.0, 0.0, 0.0, '', '',
                   '', ?, ?, ?, ?)""",
        (sid, project_id, episode_id, order, code, act, scene, title, asset_id, lifecycle, now, now),
    )
    vid = ""
    if asset_id:
        vid = _new_id("sv")
        conn.execute(
            "INSERT INTO shot_versions "
            "(id, shot_id, version, asset_id, feedback, workflow_name, created_at) "
            "VALUES (?, ?, 'v1', ?, '', '', ?)",
            (vid, sid, asset_id, now),
        )
        conn.execute(
            "UPDATE shots SET active_version_id = ? WHERE id = ?",
            (vid, sid),
        )
    for idx, ref_id in enumerate(asset_refs or []):
        if str(ref_id or "").strip():
            conn.execute(
                "INSERT OR IGNORE INTO shot_asset_refs "
                "(shot_id, studio_asset_id, sort_order) VALUES (?, ?, ?)",
                (sid, str(ref_id).strip(), idx),
            )
    return {
        "id": sid,
        "active_version_id": vid,
        "asset_id": asset_id,
        "timeline_order": order,
    }


def _attach_reconciled_clip_in_tx(
    conn: sqlite3.Connection,
    project_id: str,
    episode_id: str,
    item: dict[str, Any],
    asset_id: str,
) -> str:
    """Attach one directory clip using the transaction's connection."""

    act = _norm_act_label(str(item.get("act_num") or "1"))
    scene = _norm_scene_label(str(item.get("scene_num") or "1"))
    clip_num = max(1, int(item.get("clip_num") or 1))
    title = str(item.get("title") or "").strip()[:120] or f"Clip {clip_num}"
    now = _now()
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT id, act, scene FROM shots "
            "WHERE project_id = ? AND episode_id = ? AND lifecycle != 'archived' "
            "ORDER BY timeline_order ASC, created_at ASC",
            (project_id, episode_id),
        ).fetchall()
    ]
    matching = [
        row
        for row in rows
        if str(row.get("act") or "第一幕") == act and str(row.get("scene") or "SCN 1") == scene
    ]
    if clip_num <= len(matching):
        shot_id = str(matching[clip_num - 1]["id"])
        cnt = conn.execute(
            "SELECT COUNT(*) AS c FROM shot_versions WHERE shot_id = ?",
            (shot_id,),
        ).fetchone()["c"]
        vid = _new_id("sv")
        conn.execute(
            "INSERT INTO shot_versions "
            "(id, shot_id, version, asset_id, feedback, workflow_name, created_at) "
            "VALUES (?, ?, ?, ?, '', '', ?)",
            (vid, shot_id, f"v{int(cnt) + 1}", asset_id, now),
        )
        conn.execute(
            "UPDATE shots SET asset_id = ?, active_version_id = ?, updated_at = ? WHERE id = ?",
            (asset_id, vid, now, shot_id),
        )
        conn.execute("UPDATE episodes SET updated_at = ? WHERE id = ?", (now, episode_id))
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
        return shot_id

    # Match resolve_node_save_target's padding convention for explicit gaps:
    # missing earlier scenes and clips become empty placeholder shots.
    target_act_rows = [row for row in rows if str(row.get("act") or "第一幕") == act]
    target_num = _parse_scene_num(scene) or 1
    max_scene = max(
        (_parse_scene_num(str(row.get("scene") or "SCN 1")) or 1 for row in target_act_rows),
        default=0,
    )
    pads: list[dict[str, Any]] = []
    if not matching:
        for scene_num in range(max_scene + 1, target_num):
            pads.append(
                _insert_reconciled_shot_in_tx(
                    conn,
                    project_id,
                    episode_id,
                    act=act,
                    scene=f"SCN {scene_num}",
                    title="空镜",
                    asset_id="",
                )
            )
    for _ in range(max(0, clip_num - len(matching) - 1)):
        pads.append(
            _insert_reconciled_shot_in_tx(
                conn,
                project_id,
                episode_id,
                act=act,
                scene=scene,
                title="空镜",
                asset_id="",
            )
        )
    created = _insert_reconciled_shot_in_tx(
        conn,
        project_id,
        episode_id,
        act=act,
        scene=scene,
        title=title,
        asset_id=asset_id,
    )
    inserted = [*(str(p["id"]) for p in pads), str(created["id"])]
    ordered_ids = [str(row["id"]) for row in rows if str(row["id"]) not in inserted]
    anchor = ""
    if matching:
        anchor = str(matching[-1]["id"])
    else:
        target_act_num = _parse_act_num(act) or 1
        candidates = []
        for row in rows:
            row_act = str(row.get("act") or "第一幕")
            row_scene_num = _parse_scene_num(str(row.get("scene") or "SCN 1")) or 1
            row_act_num = _parse_act_num(row_act) or 1
            if (row_act_num, row_scene_num) < (target_act_num, target_num):
                candidates.append(row)
        if candidates:
            anchor = str(candidates[-1]["id"])
    if anchor and anchor in ordered_ids:
        idx = ordered_ids.index(anchor) + 1
        final_order = ordered_ids[:idx] + inserted + ordered_ids[idx:]
    elif not anchor and ordered_ids:
        # Same/later act found: insert before the first row that sorts after
        # this target rather than appending to the very end of the episode.
        final_order = inserted + ordered_ids
    else:
        final_order = ordered_ids + inserted
    for order_idx, sid in enumerate(final_order, start=1):
        conn.execute(
            "UPDATE shots SET timeline_order = ?, updated_at = ? WHERE id = ?",
            (order_idx, now, sid),
        )
    conn.execute("UPDATE episodes SET updated_at = ? WHERE id = ?", (now, episode_id))
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return str(created["id"])


def _compensate_file_actions(actions: list[dict[str, Any]]) -> list[str]:
    """Undo moved/copied files in reverse order; return any rollback failures."""

    import shutil

    rollback_errors: list[str] = []
    for action in reversed(actions):
        src = str(action.get("src") or "")
        dest = str(action.get("dest") or "")
        is_copy = bool(action.get("copy"))
        try:
            if is_copy:
                if dest and os.path.isfile(dest):
                    os.remove(dest)
                continue
            if not dest or not os.path.exists(dest):
                continue
            if src and os.path.exists(src):
                rollback_errors.append(
                    f"rollback move skipped (source already exists): {src}"
                )
                continue
            os.makedirs(os.path.dirname(src) or ".", exist_ok=True)
            was_indexed = _comfy_path_is_indexed(dest)
            shutil.move(dest, src)
            restored = _retarget_asset_path_in_db(
                dest,
                src,
                asset_id=str(action.get("asset_id") or ""),
            )
            if was_indexed and not restored:
                rollback_errors.append(f"rollback assets.db path failed: {src}")
        except Exception as err:  # noqa: BLE001
            rollback_errors.append(f"rollback {src or dest}: {err}")
    return rollback_errors


def _comfy_path_is_indexed(path: str) -> bool:
    """Whether ComfyUI's read-only assets DB currently tracks *path*."""

    try:
        assets_db = _common().assets_db_path()
        if not assets_db or not os.path.exists(assets_db):
            return False
        con = _common().open_assets_ro(assets_db, timeout=10)
        try:
            row = con.execute(
                "SELECT 1 FROM asset_contents WHERE lower(path) = lower(?) LIMIT 1",
                (os.path.abspath(path),),
            ).fetchone()
            return row is not None
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return False


def reconcile_episode(
    project_id: str,
    episode_id: str,
    *,
    dry_run: bool = True,
    import_matched: bool = True,
    migrate_shots: bool = True,
    copy_shared: bool = False,
    archive_unmatched: bool = True,
    output_root: str | None = None,
    asset_resolver: Any | None = None,
    file_mover: Any | None = None,
) -> dict[str, Any]:
    """Preview (dry_run=True) or execute 3-way directory reconciliation for an episode."""
    with connect() as conn:
        proj = conn.execute(
            "SELECT id, title FROM projects WHERE id = ? AND lifecycle != 'archived'",
            (project_id,),
        ).fetchone()
        if not proj:
            raise KeyError("project_not_found")
        ep = conn.execute(
            "SELECT id, code, title FROM episodes WHERE id = ? AND project_id = ? AND lifecycle != 'archived'",
            (episode_id, project_id),
        ).fetchone()
        if not ep:
            raise KeyError("episode_not_found")

        all_ep_shots = conn.execute(
            "SELECT s.id, s.act, s.scene, s.title, s.asset_id, s.lifecycle "
            "FROM shots s WHERE s.project_id = ? AND s.episode_id = ? "
            "ORDER BY s.timeline_order ASC, s.created_at ASC",
            (project_id, episode_id),
        ).fetchall()
        version_rows = conn.execute(
            "SELECT sv.id, sv.shot_id, sv.version, sv.asset_id "
            "FROM shot_versions sv JOIN shots s ON s.id = sv.shot_id "
            "WHERE s.project_id = ? AND s.episode_id = ? "
            "ORDER BY sv.created_at ASC",
            (project_id, episode_id),
        ).fetchall()
        cut_rows = conn.execute(
            "SELECT output_asset_id FROM cuts WHERE project_id = ? AND episode_id = ? AND output_asset_id != ''",
            (project_id, episode_id),
        ).fetchall()

    existing_asset_ids: set[str] = set()
    for s in all_ep_shots:
        if s["asset_id"]:
            existing_asset_ids.add(str(s["asset_id"]))
    versions_by_shot: dict[str, list[dict[str, Any]]] = {}
    for v in version_rows:
        if v["asset_id"]:
            existing_asset_ids.add(str(v["asset_id"]))
        versions_by_shot.setdefault(str(v["shot_id"]), []).append(dict(v))
    cut_asset_ids = {str(r["output_asset_id"]) for r in cut_rows if r["output_asset_id"]}

    root = os.path.abspath(output_root or _common().output_dir())
    projects_root = os.path.join(root, "Projects")
    ep_code = str(ep["code"] or "")
    ep_title = str(ep["title"] or "")
    proj_title = str(proj["title"] or "")
    ep_folder = (
        ep_title
        if (ep_code and ep_code in ep_title)
        else (f"{ep_code}_{ep_title}" if ep_code and ep_title else (ep_title or ep_code))
    )
    canonical_dir = os.path.join(
        projects_root,
        _safe_path_segment(proj_title, "Project"),
        _safe_path_segment(ep_folder, "EP01"),
    )
    dirs = _candidate_episode_dirs(projects_root, proj_title, ep_code, ep_title)
    target_dir = dirs[0] if dirs else canonical_dir

    resolver = asset_resolver or _find_or_register_asset_id
    mover = file_mover or _default_reconcile_move

    to_import: list[dict[str, Any]] = []
    to_archive: list[dict[str, Any]] = []

    for d in dirs:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for name in names:
            full = os.path.join(d, name)
            if not os.path.isfile(full):
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext not in _SYNC_MEDIA_EXTS:
                continue
            parsed = parse_project_clip_filename(name)
            asset_id = str(resolver(full) or "").strip()
            if parsed:
                if asset_id and asset_id in existing_asset_ids:
                    continue
                to_import.append({
                    "path": full,
                    "filename": name,
                    "asset_id": asset_id,
                    **parsed,
                })
            else:
                if asset_id and (asset_id in existing_asset_ids or asset_id in cut_asset_ids):
                    continue
                to_archive.append({
                    "path": full,
                    "filename": name,
                    "asset_id": asset_id,
                })

    to_import.sort(
        key=lambda item: (
            item["act_num"],
            item["scene_num"],
            item["clip_num"],
            item["version_num"],
            item["filename"].lower(),
        )
    )

    # Plan migrations for active shots whose files are outside target_dir (within output_root)
    active_shots = [dict(s) for s in all_ep_shots if s["lifecycle"] != "archived"]
    all_shot_aids = list(
        dict.fromkeys(
            [str(s["asset_id"]) for s in active_shots if s["asset_id"]]
            + [str(v["asset_id"]) for s in active_shots for v in versions_by_shot.get(str(s["id"]), []) if v["asset_id"]]
        )
    )
    media_map = resolve_media_map(all_shot_aids)
    root_prefix = os.path.normcase(root.rstrip("\\/") + os.sep)
    target_norm = os.path.normcase(os.path.abspath(target_dir))

    to_migrate: list[dict[str, Any]] = []
    shared_skips: list[dict[str, Any]] = []
    already_organized = 0

    scene_counters: dict[tuple[str, str], int] = {}
    seen_migrate_aids: set[str] = set()
    with connect() as conn:
        for s in active_shots:
            act_label = str(s["act"] or "第一幕")
            scene_label = str(s["scene"] or "SCN 1")
            key = (act_label, scene_label)
            scene_counters[key] = scene_counters.get(key, 0) + 1
            clip_num = scene_counters[key]
            act_num = _parse_act_num(act_label) or 1
            scene_num = _parse_scene_num(scene_label) or 1
            raw_title = str(s["title"] or "").strip()
            safe_title = (
                _safe_path_segment(raw_title, "")
                if raw_title and not raw_title.startswith(("Clip ", "镜头 ", "ComfyUI", "空镜"))
                else ""
            )

            s_versions = versions_by_shot.get(str(s["id"]), [])
            if not s_versions and s["asset_id"]:
                s_versions = [{"id": "", "shot_id": s["id"], "version": "v1", "asset_id": s["asset_id"]}]

            for idx_v, v in enumerate(s_versions, start=1):
                aid = str(v.get("asset_id") or "").strip()
                if not aid:
                    continue
                src_path = str((media_map.get(aid) or {}).get("path") or "")
                if not src_path or not os.path.isfile(src_path):
                    continue
                src_abs = os.path.abspath(src_path)
                if not os.path.normcase(src_abs).startswith(root_prefix):
                    continue
                ver_label = str(v.get("version") or f"v{idx_v}").strip() or f"v{idx_v}"
                ext = os.path.splitext(src_abs)[1].lower()
                stem = f"Act{act_num:02d}_Scn{scene_num:02d}_Clip{clip_num:03d}"
                if safe_title:
                    stem += f"_{safe_title}"
                stem += f"_{ver_label}"

                in_target_dir = os.path.normcase(os.path.dirname(src_abs)) == target_norm
                cur_stem = os.path.splitext(os.path.basename(src_abs))[0]
                if in_target_dir and (cur_stem.lower() == stem.lower() or cur_stem.lower().startswith(stem.lower() + "_")):
                    already_organized += 1
                    continue

                ref_count = _count_asset_references(conn, aid)
                is_shared = ref_count > 1 or aid in seen_migrate_aids
                seen_migrate_aids.add(aid)

                entry = {
                    "shot_id": str(s["id"]),
                    "version_id": str(v.get("id") or ""),
                    "is_active_version": aid == str(s["asset_id"] or ""),
                    "asset_id": aid,
                    "src_path": src_abs,
                    "src_name": os.path.basename(src_abs),
                    "target_dir": target_dir,
                    "target_stem": stem,
                    "ext": ext,
                    "shared": is_shared,
                    "ref_count": ref_count,
                    "action": "copy" if (is_shared and copy_shared) else ("skip_shared" if is_shared else "move"),
                }
                if is_shared and not copy_shared:
                    shared_skips.append(entry)
                else:
                    to_migrate.append(entry)

    result: dict[str, Any] = {
        "ok": True,
        "dry_run": dry_run,
        "target_dir": target_dir,
        "dirs": dirs,
        "plan": {
            "to_import": to_import,
            "to_migrate": to_migrate,
            "shared_skips": shared_skips,
            "to_archive": to_archive,
            "already_organized": already_organized,
        },
        "summary": {
            "import_count": len(to_import),
            "migrate_count": sum(1 for m in to_migrate if m["action"] == "move"),
            "copy_count": sum(1 for m in to_migrate if m["action"] == "copy"),
            "shared_skip_count": len(shared_skips),
            "archive_count": len(to_archive),
            "already_organized": already_organized,
        },
        "executed": {
            "imported": 0,
            "migrated": 0,
            "copied": 0,
            "archived": 0,
            "errors": [],
        },
    }
    if dry_run:
        return result

    operation_id = _ops_module().new_operation_id("reconcile")
    log_path = _operation_log_path()
    result["operation_id"] = operation_id
    result["log_path"] = log_path
    _log_operation(
        operation_id,
        "reconcile",
        "start",
        project_id=project_id,
        episode_id=episode_id,
        target_dir=target_dir,
        summary=result["summary"],
    )

    file_actions: list[dict[str, Any]] = []
    pending_version_groups: list[tuple[list[str], str]] = []
    counts = {"imported": 0, "migrated": 0, "copied": 0, "archived": 0}

    # File moves cannot participate in a SQLite transaction, so the database
    # share is one transaction and every filesystem change is paired with an
    # explicit compensation entry.  Any failure rolls both sides back.
    try:
        with connect() as tx:
            if import_matched:
                for item in to_import:
                    aid = item["asset_id"] or str(resolver(item["path"]) or "").strip()
                    if not aid or aid in existing_asset_ids:
                        continue
                    try:
                        shot_id = _attach_reconciled_clip_in_tx(
                            tx, project_id, episode_id, item, aid
                        )
                    except Exception as err:  # noqa: BLE001
                        raise RuntimeError(f"import {item['filename']}: {err}") from err
                    existing_asset_ids.add(aid)
                    counts["imported"] += 1
                    version_ids = [
                        str(r["asset_id"])
                        for r in tx.execute(
                            "SELECT asset_id FROM shot_versions WHERE shot_id = ? "
                            "ORDER BY created_at ASC",
                            (shot_id,),
                        ).fetchall()
                        if r["asset_id"]
                    ]
                    if len(version_ids) >= 2:
                        pending_version_groups.append((version_ids, aid))
                    _log_operation(
                        operation_id,
                        "reconcile",
                        "import",
                        file=item["filename"],
                        asset_id=aid,
                        shot_id=shot_id,
                    )

            if migrate_shots:
                for m in to_migrate:
                    src_abs = m["src_path"]
                    if not os.path.isfile(src_abs):
                        continue
                    dest_path = _unique_dest_path(
                        m["target_dir"], m["target_stem"], m["ext"]
                    )
                    is_copy = m["action"] == "copy"
                    action_record = {
                        "src": src_abs,
                        "dest": dest_path,
                        "copy": is_copy,
                        "asset_id": m["asset_id"],
                    }
                    file_actions.append(action_record)
                    try:
                        new_aid = str(mover(src_abs, dest_path, is_copy) or "").strip()
                        if is_copy:
                            if not new_aid:
                                raise RuntimeError("copy did not return an asset id")
                            now = _now()
                            if m["version_id"]:
                                tx.execute(
                                    "UPDATE shot_versions SET asset_id = ? WHERE id = ?",
                                    (new_aid, m["version_id"]),
                                )
                            if m["is_active_version"]:
                                tx.execute(
                                    "UPDATE shots SET asset_id = ?, updated_at = ? WHERE id = ?",
                                    (new_aid, now, m["shot_id"]),
                                )
                            _update_studio_asset_path_in_tx(
                                tx, new_aid, dest_path, dest_path
                            )
                            version_ids = [
                                str(r["asset_id"])
                                for r in tx.execute(
                                    "SELECT sv.asset_id FROM shot_versions sv "
                                    "WHERE sv.shot_id = ? ORDER BY sv.created_at ASC",
                                    (m["shot_id"],),
                                ).fetchall()
                                if r["asset_id"]
                            ]
                            if len(version_ids) >= 2:
                                pending_version_groups.append((version_ids, new_aid))
                            counts["copied"] += 1
                        else:
                            _update_studio_asset_path_in_tx(
                                tx, m["asset_id"], src_abs, dest_path
                            )
                            counts["migrated"] += 1
                    except Exception as err:  # noqa: BLE001
                        raise RuntimeError(
                            f"{m['action']} {m['src_name']}: {err}"
                        ) from err
                    _log_operation(
                        operation_id,
                        "reconcile",
                        "copy" if is_copy else "migrate",
                        source=src_abs,
                        destination=dest_path,
                        asset_id=new_aid or m["asset_id"],
                    )

            if archive_unmatched:
                for item in to_archive:
                    aid = item["asset_id"] or str(resolver(item["path"]) or "").strip()
                    if not aid or aid in existing_asset_ids:
                        continue
                    try:
                        created = _insert_reconciled_shot_in_tx(
                            tx,
                            project_id,
                            episode_id,
                            act="已归档",
                            scene="目录扫描",
                            title=os.path.splitext(item["filename"])[0][:120],
                            asset_id=aid,
                            lifecycle="archived",
                        )
                    except Exception as err:  # noqa: BLE001
                        raise RuntimeError(
                            f"archive {item['filename']}: {err}"
                        ) from err
                    existing_asset_ids.add(aid)
                    counts["archived"] += 1
                    _log_operation(
                        operation_id,
                        "reconcile",
                        "archive",
                        file=item["filename"],
                        asset_id=aid,
                        shot_id=created["id"],
                    )
    except Exception as err:  # noqa: BLE001 - transaction already rolled back
        rollback_errors = _compensate_file_actions(file_actions)
        result["executed"] = {
            "imported": 0,
            "migrated": 0,
            "copied": 0,
            "archived": 0,
            "errors": [str(err)],
            "rolled_back": True,
            "rollback_errors": rollback_errors,
        }
        _log_operation(
            operation_id,
            "reconcile",
            "rollback",
            error=str(err),
            rollback_errors=rollback_errors,
        )
        return result

    # Version-library metadata lives in ComfyUI's assets.db; update it only
    # after the studio transaction committed, and never roll back a completed
    # reconcile when that optional sidecar update is unavailable.
    for version_ids, main_aid in pending_version_groups:
        try:
            _sync_library_version_group(version_ids, main_asset_id=main_aid)
        except Exception as err:  # noqa: BLE001
            _log_operation(
                operation_id,
                "reconcile",
                "version_group_skipped",
                error=str(err),
            )

    result["executed"] = {
        **counts,
        "errors": [],
        "rolled_back": False,
        "rollback_errors": [],
    }
    _log_operation(
        operation_id,
        "reconcile",
        "complete",
        executed=counts,
    )
    return result


def _rollback_normalized_files(
    started: list[dict[str, Any]],
    staged: list[tuple[dict[str, Any], str]],
) -> list[str]:
    """Restore finalized and merely-staged rename files in reverse order."""

    import shutil

    errors: list[str] = []
    for entry in reversed(started):
        src = str(entry.get("src") or "")
        dest = str(entry.get("dest") or "")
        if not dest or not os.path.exists(dest):
            continue
        if os.path.exists(src):
            errors.append(f"rollback rename skipped (source already exists): {src}")
            continue
        try:
            os.makedirs(os.path.dirname(src) or ".", exist_ok=True)
            shutil.move(dest, src)
            if entry.get("retargeted_comfy"):
                restored = _retarget_asset_path_in_db(
                    dest,
                    src,
                    asset_id=str(entry.get("asset_id") or ""),
                )
                if not restored:
                    errors.append(f"rollback assets.db path failed: {src}")
        except Exception as err:  # noqa: BLE001
            errors.append(f"rollback rename {dest} -> {src}: {err}")
    for op, tmp_path in reversed(staged):
        if not tmp_path or not os.path.exists(tmp_path):
            continue
        src = str(op.get("src_path") or "")
        if not src:
            continue
        if os.path.exists(src):
            errors.append(f"rollback staged file skipped (source exists): {src}")
            continue
        try:
            os.makedirs(os.path.dirname(src) or ".", exist_ok=True)
            shutil.move(tmp_path, src)
        except Exception as err:  # noqa: BLE001
            errors.append(f"rollback staged file {tmp_path} -> {src}: {err}")
    return errors


def normalize_episode_filenames(
    project_id: str,
    episode_id: str,
    *,
    dry_run: bool = True,
    rename_archived: bool = True,
    output_root: str | None = None,
    file_mover: Any | None = None,
) -> dict[str, Any]:
    """Collision-safe two-phase rename of episode shot files to match current timeline coordinates.

    Active shots (and all their versions) are renamed to ``ActXX_ScnXX_ClipXXX[_Title]_vX.ext``.
    Archived shots inside the episode directory are prefixed with ``archived_`` when ``rename_archived=True``.
    """
    import shutil

    with connect() as conn:
        proj = conn.execute(
            "SELECT id, title FROM projects WHERE id = ? AND lifecycle != 'archived'",
            (project_id,),
        ).fetchone()
        if not proj:
            raise KeyError("project_not_found")
        ep = conn.execute(
            "SELECT id, code, title FROM episodes WHERE id = ? AND project_id = ? AND lifecycle != 'archived'",
            (episode_id, project_id),
        ).fetchone()
        if not ep:
            raise KeyError("episode_not_found")

        all_ep_shots = conn.execute(
            "SELECT s.id, s.act, s.scene, s.title, s.asset_id, s.lifecycle "
            "FROM shots s WHERE s.project_id = ? AND s.episode_id = ? "
            "ORDER BY s.timeline_order ASC, s.created_at ASC",
            (project_id, episode_id),
        ).fetchall()
        version_rows = conn.execute(
            "SELECT sv.id, sv.shot_id, sv.version, sv.asset_id "
            "FROM shot_versions sv JOIN shots s ON s.id = sv.shot_id "
            "WHERE s.project_id = ? AND s.episode_id = ? "
            "ORDER BY sv.created_at ASC",
            (project_id, episode_id),
        ).fetchall()

    versions_by_shot: dict[str, list[dict[str, Any]]] = {}
    all_aids: list[str] = []
    for s in all_ep_shots:
        if s["asset_id"]:
            all_aids.append(str(s["asset_id"]))
    for v in version_rows:
        if v["asset_id"]:
            all_aids.append(str(v["asset_id"]))
        versions_by_shot.setdefault(str(v["shot_id"]), []).append(dict(v))
    all_aids = list(dict.fromkeys(all_aids))

    root = os.path.abspath(output_root or _common().output_dir())
    projects_root = os.path.join(root, "Projects")
    ep_code = str(ep["code"] or "")
    ep_title = str(ep["title"] or "")
    proj_title = str(proj["title"] or "")
    ep_folder = (
        ep_title
        if (ep_code and ep_code in ep_title)
        else (f"{ep_code}_{ep_title}" if ep_code and ep_title else (ep_title or ep_code))
    )
    canonical_dir = os.path.join(
        projects_root,
        _safe_path_segment(proj_title, "Project"),
        _safe_path_segment(ep_folder, "EP01"),
    )
    dirs = _candidate_episode_dirs(projects_root, proj_title, ep_code, ep_title)
    target_dir = dirs[0] if dirs else canonical_dir
    ep_dir_norms = {os.path.normcase(os.path.abspath(d)) for d in [target_dir, *dirs]}
    root_prefix = os.path.normcase(root.rstrip("\\/") + os.sep)
    target_norm = os.path.normcase(os.path.abspath(target_dir))

    media_map = resolve_media_map(all_aids)
    active_shots = [dict(s) for s in all_ep_shots if s["lifecycle"] != "archived"]
    archived_shots = [dict(s) for s in all_ep_shots if s["lifecycle"] == "archived"]

    active_aids: set[str] = set()
    to_rename: list[dict[str, Any]] = []
    to_archive_rename: list[dict[str, Any]] = []
    shared_skips: list[dict[str, Any]] = []
    already_normalized = 0
    seen_aids: set[str] = set()
    scene_counters: dict[tuple[str, str], int] = {}

    with connect() as conn:
        for s in active_shots:
            act_label = str(s["act"] or "第一幕")
            scene_label = str(s["scene"] or "SCN 1")
            key = (act_label, scene_label)
            scene_counters[key] = scene_counters.get(key, 0) + 1
            clip_num = scene_counters[key]
            act_num = _parse_act_num(act_label) or 1
            scene_num = _parse_scene_num(scene_label) or 1
            raw_title = str(s["title"] or "").strip()
            safe_title = (
                _safe_path_segment(raw_title, "")
                if raw_title and not raw_title.startswith(("Clip ", "镜头 ", "ComfyUI", "空镜"))
                else ""
            )

            s_versions = versions_by_shot.get(str(s["id"]), [])
            if not s_versions and s["asset_id"]:
                s_versions = [{"id": "", "shot_id": s["id"], "version": "v1", "asset_id": s["asset_id"]}]

            for idx_v, v in enumerate(s_versions, start=1):
                aid = str(v.get("asset_id") or "").strip()
                if not aid:
                    continue
                active_aids.add(aid)
                src_path = str((media_map.get(aid) or {}).get("path") or "")
                if not src_path or not os.path.isfile(src_path):
                    continue
                src_abs = os.path.abspath(src_path)
                if not os.path.normcase(src_abs).startswith(root_prefix):
                    continue

                ver_label = str(v.get("version") or f"v{idx_v}").strip() or f"v{idx_v}"
                ext = os.path.splitext(src_abs)[1].lower()
                stem = f"Act{act_num:02d}_Scn{scene_num:02d}_Clip{clip_num:03d}"
                if safe_title:
                    stem += f"_{safe_title}"
                stem += f"_{ver_label}"
                dest_path = os.path.join(target_dir, f"{stem}{ext}")

                in_target_dir = os.path.normcase(os.path.dirname(src_abs)) == target_norm
                cur_stem = os.path.splitext(os.path.basename(src_abs))[0]
                if in_target_dir and cur_stem.lower() == stem.lower():
                    already_normalized += 1
                    seen_aids.add(aid)
                    continue

                ref_count = _count_asset_references(conn, aid)
                is_shared = ref_count > 1 or aid in seen_aids
                seen_aids.add(aid)
                entry = {
                    "shot_id": str(s["id"]),
                    "asset_id": aid,
                    "src_path": src_abs,
                    "src_name": os.path.basename(src_abs),
                    "target_dir": target_dir,
                    "target_stem": stem,
                    "target_name": f"{stem}{ext}",
                    "target_path": dest_path,
                    "ext": ext,
                    "is_archived": False,
                    "shared": is_shared,
                    "ref_count": ref_count,
                }
                if is_shared:
                    shared_skips.append(entry)
                else:
                    to_rename.append(entry)

        if rename_archived:
            for s in archived_shots:
                s_versions = versions_by_shot.get(str(s["id"]), [])
                if not s_versions and s["asset_id"]:
                    s_versions = [{"id": "", "shot_id": s["id"], "version": "v1", "asset_id": s["asset_id"]}]
                for v in s_versions:
                    aid = str(v.get("asset_id") or "").strip()
                    if not aid or aid in active_aids or aid in seen_aids:
                        continue
                    src_path = str((media_map.get(aid) or {}).get("path") or "")
                    if not src_path or not os.path.isfile(src_path):
                        continue
                    src_abs = os.path.abspath(src_path)
                    src_dir = os.path.dirname(src_abs)
                    if os.path.normcase(src_dir) not in ep_dir_norms:
                        continue
                    base_name = os.path.basename(src_abs)
                    if base_name.lower().startswith("archived_"):
                        already_normalized += 1
                        seen_aids.add(aid)
                        continue
                    ref_count = _count_asset_references(conn, aid)
                    if ref_count > 1:
                        shared_skips.append({
                            "shot_id": str(s["id"]),
                            "asset_id": aid,
                            "src_path": src_abs,
                            "src_name": base_name,
                            "ref_count": ref_count,
                            "shared": True,
                        })
                        seen_aids.add(aid)
                        continue
                    seen_aids.add(aid)
                    ext = os.path.splitext(base_name)[1].lower()
                    stem_raw = os.path.splitext(base_name)[0]
                    new_stem = f"archived_{stem_raw}"
                    to_archive_rename.append({
                        "shot_id": str(s["id"]),
                        "asset_id": aid,
                        "src_path": src_abs,
                        "src_name": base_name,
                        "target_dir": src_dir,
                        "target_stem": new_stem,
                        "target_name": f"{new_stem}{ext}",
                        "target_path": os.path.join(src_dir, f"{new_stem}{ext}"),
                        "ext": ext,
                        "is_archived": True,
                        "shared": False,
                        "ref_count": ref_count,
                    })

    result: dict[str, Any] = {
        "ok": True,
        "action": "normalize",
        "dry_run": dry_run,
        "target_dir": target_dir,
        "plan": {
            "to_rename": to_rename,
            "to_archive_rename": to_archive_rename,
            "shared_skips": shared_skips,
            "already_normalized": already_normalized,
        },
        "summary": {
            "rename_count": len(to_rename),
            "archive_rename_count": len(to_archive_rename),
            "shared_skip_count": len(shared_skips),
            "already_normalized": already_normalized,
        },
        "executed": {
            "renamed": 0,
            "archived_renamed": 0,
            "errors": [],
        },
    }
    if dry_run:
        return result

    ops = [*to_rename, *(to_archive_rename if rename_archived else [])]
    if not ops:
        return result

    operation_id = _ops_module().new_operation_id("normalize")
    log_path = _operation_log_path()
    result["operation_id"] = operation_id
    result["log_path"] = log_path
    _log_operation(
        operation_id,
        "normalize",
        "start",
        project_id=project_id,
        episode_id=episode_id,
        summary=result["summary"],
    )

    staged: list[tuple[dict[str, Any], str]] = []
    completed: list[dict[str, Any]] = []
    renamed = 0
    archived_renamed = 0
    try:
        with connect() as tx:
            # Phase 1: stage every source at a collision-free temporary name.
            for idx, op in enumerate(ops):
                src_abs = op["src_path"]
                if not os.path.isfile(src_abs):
                    continue
                os.makedirs(op["target_dir"], exist_ok=True)
                tmp_path = os.path.join(
                    op["target_dir"],
                    f".__waxa_norm_{idx}_{uuid.uuid4().hex[:6]}{op['ext']}",
                )
                try:
                    shutil.move(src_abs, tmp_path)
                except Exception as err:  # noqa: BLE001
                    raise RuntimeError(f"stage {op['src_name']}: {err}") from err
                staged.append((op, tmp_path))
                _log_operation(
                    operation_id,
                    "normalize",
                    "stage",
                    source=src_abs,
                    temporary=tmp_path,
                )

            # Phase 2: move staged files to clean final paths and retarget both
            # databases inside the same journaled unit of work.
            for op, tmp_path in staged:
                final_dest = _unique_dest_path(
                    op["target_dir"], op["target_stem"], op["ext"]
                )
                aid = str(op.get("asset_id") or "")
                entry = {
                    "src": op["src_path"],
                    "tmp": tmp_path,
                    "dest": final_dest,
                    "asset_id": aid,
                    "retargeted_comfy": False,
                    "custom_mover": file_mover is not None,
                }
                completed.append(entry)
                try:
                    if file_mover is not None:
                        file_mover(tmp_path, final_dest, False)
                    else:
                        was_indexed = _comfy_path_is_indexed(op["src_path"])
                        shutil.move(tmp_path, final_dest)
                        retargeted = bool(
                            _retarget_asset_path_in_db(
                                op["src_path"],
                                final_dest,
                                asset_id=aid,
                            )
                        )
                        entry["retargeted_comfy"] = retargeted
                        if was_indexed and not retargeted:
                            raise RuntimeError(
                                "asset path retarget failed for "
                                + str(op["src_path"])
                            )
                        _update_studio_asset_path_in_tx(
                            tx, aid, op["src_path"], final_dest
                        )
                    entry["tmp"] = ""
                    if op["is_archived"]:
                        archived_renamed += 1
                    else:
                        renamed += 1
                except Exception as err:  # noqa: BLE001
                    raise RuntimeError(
                        f"rename {op['src_name']} -> {op['target_name']}: {err}"
                    ) from err
                _log_operation(
                    operation_id,
                    "normalize",
                    "rename",
                    source=op["src_path"],
                    destination=final_dest,
                    asset_id=aid,
                )
    except Exception as err:  # noqa: BLE001 - studio transaction rolled back
        rollback_errors = _rollback_normalized_files(completed, staged)
        result["executed"] = {
            "renamed": 0,
            "archived_renamed": 0,
            "errors": [str(err)],
            "rolled_back": True,
            "rollback_errors": rollback_errors,
        }
        _log_operation(
            operation_id,
            "normalize",
            "rollback",
            error=str(err),
            rollback_errors=rollback_errors,
        )
        return result

    result["executed"] = {
        "renamed": renamed,
        "archived_renamed": archived_renamed,
        "errors": [],
        "rolled_back": False,
        "rollback_errors": [],
    }
    _log_operation(
        operation_id,
        "normalize",
        "complete",
        renamed=renamed,
        archived_renamed=archived_renamed,
    )
    return result


# ------------------------------------------------------------------ audio cues (v0.7.2)

_AUDIO_CUE_SCOPES = {"episode", "act", "scene", "shot"}
_AUDIO_CUE_ROLES = {"bgm", "sfx", "dialogue"}


def add_episode_audio_cue(project_id: str, episode_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Attach a semantic audio cue (BGM / SFX / Dialogue) to an episode, act, scene, or shot."""
    scope_type = str(payload.get("scope_type") or "episode").strip().lower()
    if scope_type not in _AUDIO_CUE_SCOPES:
        scope_type = "episode"
    scope_key = str(payload.get("scope_key") or "").strip()[:160]
    role = str(payload.get("role") or "bgm").strip().lower()
    if role not in _AUDIO_CUE_ROLES:
        role = "bgm"
    studio_asset_id = str(payload.get("studio_asset_id") or "").strip()
    asset_id = str(payload.get("asset_id") or "").strip()
    title = str(payload.get("title") or "").strip()[:120]
    try:
        volume = max(0.0, min(2.0, float(payload.get("volume", 1.0))))
    except (TypeError, ValueError):
        volume = 1.0
    notes = str(payload.get("notes") or "").strip()[:500]

    now = _now()
    cid = _new_id("ac")
    with connect() as conn:
        if studio_asset_id:
            sa = conn.execute(
                "SELECT name, active_asset_id FROM studio_assets WHERE id = ? AND project_id = ?",
                (studio_asset_id, project_id),
            ).fetchone()
            if sa:
                if not asset_id:
                    asset_id = str(sa["active_asset_id"] or "")
                if not title:
                    title = str(sa["name"] or "")
        if not title:
            title = {"bgm": "背景音乐", "sfx": "音效", "dialogue": "台词"}.get(role, "音频")
        conn.execute(
            "INSERT INTO episode_audio_cues "
            "(id, project_id, episode_id, scope_type, scope_key, role, studio_asset_id, asset_id, title, volume, notes, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (cid, project_id, episode_id, scope_type, scope_key, role, studio_asset_id, asset_id, title, volume, notes, now),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))

    _persist_asset_ids([asset_id])
    media = resolve_media_map([asset_id]).get(asset_id) if asset_id else None
    return {
        "id": cid,
        "episode_id": episode_id,
        "scope_type": scope_type,
        "scope_key": scope_key,
        "role": role,
        "studio_asset_id": studio_asset_id,
        "asset_id": asset_id,
        "title": title,
        "volume": volume,
        "notes": notes,
        "created_at": now,
        "media": media,
    }


def delete_episode_audio_cue(project_id: str, cue_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM episode_audio_cues WHERE id = ? AND project_id = ?",
            (cue_id, project_id),
        )
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (_now(), project_id))
            return True
    return False


# ------------------------------------------------------------------ storyboard script import (v0.7.2)

_SCRIPT_COL_ALIASES = {
    "act": "act", "幕": "act", "幕次": "act",
    "scene": "scene", "scn": "scene", "场景": "scene",
    "title": "title", "镜头": "title", "标题": "title", "分镜": "title", "画面": "title", "shot": "title",
    "shot_size": "shot_size", "size": "shot_size", "景别": "shot_size",
    "camera_move": "camera_move", "camera": "camera_move", "运镜": "camera_move",
    "seconds": "seconds", "duration": "seconds", "dur": "seconds", "时长": "seconds", "秒": "seconds",
    "prompt": "prompt", "提示词": "prompt", "画面描述": "prompt",
    "dialogue_sfx": "dialogue_sfx", "dialogue": "dialogue_sfx", "sfx": "dialogue_sfx",
    "台词": "dialogue_sfx", "音效": "dialogue_sfx", "台词/音效": "dialogue_sfx", "对白": "dialogue_sfx",
    "refs": "refs", "ref": "refs", "assets": "refs", "参考": "refs", "资产": "refs", "角色": "refs",
}


def _parse_seconds_value(raw: Any, default: float = 5.0) -> float:
    if raw is None or raw == "":
        return default
    m = re.search(r"(\d+(?:\.\d+)?)", str(raw))
    if not m:
        return default
    return max(0.5, min(600.0, float(m.group(1))))


def _split_refs(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    text = str(raw or "").strip()
    if not text:
        return []
    return [tok.strip() for tok in re.split(r"[,，、;/；]+", text) if tok.strip()]


def _parse_script_items(raw_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Parse JSON, CSV, or Markdown storyboard script into normalized shot dicts."""
    text = str(raw_text or "").strip().lstrip("\ufeff")
    if not text:
        return "empty", []

    # 1. JSON
    if text.startswith("{") or text.startswith("["):
        try:
            data = json.loads(text)
            rows = data if isinstance(data, list) else (data.get("shots") or data.get("clips") or [])
            if isinstance(rows, list):
                items: list[dict[str, Any]] = []
                cur_act = "第一幕"
                cur_scn = "SCN 1"
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    act_raw = row.get("act") or row.get("幕")
                    scn_raw = row.get("scene") or row.get("scn") or row.get("场景")
                    if act_raw:
                        cur_act = _norm_act_label(act_raw)
                    if scn_raw:
                        cur_scn = _norm_scene_label(scn_raw)
                    title = str(row.get("title") or row.get("镜头") or row.get("name") or "").strip()
                    prompt = str(row.get("prompt") or row.get("提示词") or "").strip()
                    if not title and not prompt:
                        continue
                    items.append({
                        "act": cur_act,
                        "scene": cur_scn,
                        "title": (title or prompt[:32])[:120],
                        "shot_size": str(row.get("shot_size") or row.get("景别") or "中景").strip()[:20] or "中景",
                        "camera_move": str(row.get("camera_move") or row.get("运镜") or "").strip()[:40],
                        "seconds": _parse_seconds_value(row.get("seconds") or row.get("duration") or row.get("时长")),
                        "prompt": prompt[:2000],
                        "dialogue_sfx": str(
                            row.get("dialogue_sfx") or row.get("dialogue") or row.get("台词") or ""
                        ).strip()[:1000],
                        "refs": _split_refs(row.get("refs") or row.get("assets") or row.get("参考")),
                    })
                return "json", items
        except (ValueError, TypeError):
            pass

    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]

    # 2. Markdown pipe table
    pipe_lines = [ln for ln in lines if ln.strip().startswith("|") and ln.count("|") >= 2]
    if len(pipe_lines) >= 2:
        headers = [c.strip().lower() for c in pipe_lines[0].strip().strip("|").split("|")]
        mapped = [_SCRIPT_COL_ALIASES.get(h, "") for h in headers]
        if any(mapped):
            items = []
            cur_act = "第一幕"
            cur_scn = "SCN 1"
            for ln in pipe_lines[1:]:
                cells = [c.strip() for c in ln.strip().strip("|").split("|")]
                if all(re.fullmatch(r"[-:\s]+", c or "-") for c in cells):
                    continue
                row: dict[str, str] = {}
                for idx, key in enumerate(mapped):
                    if key and idx < len(cells):
                        row[key] = cells[idx]
                if row.get("act"):
                    cur_act = _norm_act_label(row["act"])
                if row.get("scene"):
                    cur_scn = _norm_scene_label(row["scene"])
                title = row.get("title", "").strip()
                prompt = row.get("prompt", "").strip()
                if not title and not prompt:
                    continue
                items.append({
                    "act": cur_act,
                    "scene": cur_scn,
                    "title": (title or prompt[:32])[:120],
                    "shot_size": (row.get("shot_size") or "中景")[:20],
                    "camera_move": row.get("camera_move", "")[:40],
                    "seconds": _parse_seconds_value(row.get("seconds")),
                    "prompt": prompt[:2000],
                    "dialogue_sfx": row.get("dialogue_sfx", "")[:1000],
                    "refs": _split_refs(row.get("refs")),
                })
            if items:
                return "markdown_table", items

    # 3. CSV
    import csv
    import io as _io

    first_row = next(csv.reader([lines[0]]), [])
    if len(first_row) >= 2:
        csv_mapped = [_SCRIPT_COL_ALIASES.get(c.strip().lower(), "") for c in first_row]
        if any(csv_mapped) and not lines[0].lstrip().startswith("#"):
            reader = csv.reader(_io.StringIO(text))
            next(reader, None)
            items = []
            cur_act = "第一幕"
            cur_scn = "SCN 1"
            for cells in reader:
                if not any(c.strip() for c in cells):
                    continue
                row = {}
                for idx, key in enumerate(csv_mapped):
                    if key and idx < len(cells):
                        row[key] = cells[idx].strip()
                if row.get("act"):
                    cur_act = _norm_act_label(row["act"])
                if row.get("scene"):
                    cur_scn = _norm_scene_label(row["scene"])
                title = row.get("title", "").strip()
                prompt = row.get("prompt", "").strip()
                if not title and not prompt:
                    continue
                items.append({
                    "act": cur_act,
                    "scene": cur_scn,
                    "title": (title or prompt[:32])[:120],
                    "shot_size": (row.get("shot_size") or "中景")[:20],
                    "camera_move": row.get("camera_move", "")[:40],
                    "seconds": _parse_seconds_value(row.get("seconds")),
                    "prompt": prompt[:2000],
                    "dialogue_sfx": row.get("dialogue_sfx", "")[:1000],
                    "refs": _split_refs(row.get("refs")),
                })
            if items:
                return "csv", items

    # 4. Markdown headings + bullet/numbered lines
    items = []
    cur_act = "第一幕"
    cur_scn = "SCN 1"
    for ln in lines:
        s = ln.strip()
        hm = re.match(r"^(#{1,4})\s+(.+)$", s)
        if hm:
            heading = hm.group(2).strip()
            if re.search(r"第[零一二三四五六七八九十\d]+幕|act\s*\d+", heading, re.I):
                m_act = re.search(r"(第[零一二三四五六七八九十\d]+幕)", heading)
                if m_act:
                    cur_act = m_act.group(1)
                else:
                    m_num = re.search(r"act\s*(\d+)", heading, re.I)
                    cur_act = _norm_act_label(m_num.group(1)) if m_num else _norm_act_label(heading)
            elif re.search(r"(scn|scene|场景)\s*\d+", heading, re.I):
                m_scn = re.search(r"(?:scn|scene|场景)\s*(\d+)", heading, re.I)
                cur_scn = _norm_scene_label(m_scn.group(1)) if m_scn else _norm_scene_label(heading)
            continue

        bm = re.match(r"^(?:[-*•]|\d+[.)、])\s+(.+)$", s)
        if not bm:
            continue
        body = bm.group(1).strip()
        parts = [p.strip() for p in body.split("|")]
        head = parts[0]
        shot_size = "中景"
        seconds = 5.0
        for tag in re.findall(r"[\[【]([^\]】]+)[\]】]", head):
            t = tag.strip()
            if re.fullmatch(r"\d+(?:\.\d+)?\s*[sS秒]", t):
                seconds = _parse_seconds_value(t)
            elif t in ("远景", "全景", "中景", "中近景", "近景", "特写", "大特写", "微距", "俯拍", "仰拍", "主观"):
                shot_size = t
        title = re.sub(r"[\[【][^\]】]+[\]】]", "", head).strip()
        prompt = ""
        dialogue = ""
        refs: list[str] = []
        camera_move = ""
        for seg in parts[1:]:
            kv = re.match(r"^([^:：]{1,12})[:：]\s*(.+)$", seg)
            if kv:
                k = _SCRIPT_COL_ALIASES.get(kv.group(1).strip().lower(), "")
                v = kv.group(2).strip()
                if k == "prompt":
                    prompt = v
                elif k == "dialogue_sfx":
                    dialogue = v
                elif k == "refs":
                    refs = _split_refs(v)
                elif k == "shot_size":
                    shot_size = v[:20]
                elif k == "seconds":
                    seconds = _parse_seconds_value(v)
                elif k == "camera_move":
                    camera_move = v[:40]
            elif not prompt:
                prompt = seg
        if not title and not prompt:
            continue
        items.append({
            "act": cur_act,
            "scene": cur_scn,
            "title": (title or prompt[:32])[:120],
            "shot_size": shot_size,
            "camera_move": camera_move,
            "seconds": seconds,
            "prompt": prompt[:2000],
            "dialogue_sfx": dialogue[:1000],
            "refs": refs,
        })
    return "markdown", items


def import_storyboard_script(project_id: str, episode_id: str, raw_text: str) -> dict[str, Any]:
    """Batch-create empty placeholder shots from Markdown / CSV / JSON script text."""
    fmt, items = _parse_script_items(raw_text)
    if not items:
        return {"ok": False, "error": "未能解析出任何分镜条目，请检查格式（支持 Markdown / CSV / JSON）。", "format": fmt}

    with connect() as conn:
        sa_rows = conn.execute(
            "SELECT id, name FROM studio_assets WHERE project_id = ? AND lifecycle != 'archived'",
            (project_id,),
        ).fetchall()
    sa_by_id = {str(r["id"]): str(r["id"]) for r in sa_rows}
    sa_by_name = {str(r["name"]).strip().lower(): str(r["id"]) for r in sa_rows if r["name"]}

    created: list[dict[str, Any]] = []
    for item in items:
        shot = create_shot(
            project_id,
            episode_id,
            {
                "act": item["act"],
                "scene": item["scene"],
                "title": item["title"],
                "shot_size": item["shot_size"],
                "camera_move": item["camera_move"],
                "seconds": item["seconds"],
                "prompt": item["prompt"],
                "dialogue_sfx": item["dialogue_sfx"],
                "asset_id": "",
            },
        )
        matched_refs: list[str] = []
        for token in item.get("refs") or []:
            rid = sa_by_id.get(token) or sa_by_name.get(token.lower())
            if rid and rid not in matched_refs:
                matched_refs.append(rid)
        if matched_refs:
            with connect() as conn:
                for order, rid in enumerate(matched_refs):
                    conn.execute(
                        "INSERT OR IGNORE INTO shot_asset_refs (shot_id, studio_asset_id, sort_order) VALUES (?, ?, ?)",
                        (shot["id"], rid, order),
                    )
        shot["asset_refs"] = matched_refs
        created.append(shot)

    return {"ok": True, "format": fmt, "created_count": len(created), "shots": created}


# ------------------------------------------------------------------ agent production plan (v0.7.2)


def get_episode_production_plan(project_id: str, episode_id: str = "") -> dict[str, Any] | None:
    """Return an Agent-friendly structured production plan for an episode."""
    proj = get_project_full(project_id)
    if not proj:
        return None
    episodes = proj.get("episodes") or []
    ep = next((e for e in episodes if e["id"] == episode_id), None) if episode_id else None
    if not ep:
        ep = episodes[0] if episodes else None
    if not ep:
        return None

    asset_by_id: dict[str, dict[str, Any]] = {}
    for a in proj.get("assets") or []:
        m = a.get("media") or {}
        asset_by_id[a["id"]] = {
            "id": a["id"],
            "type": a["type"],
            "name": a["name"],
            "summary": a.get("summary") or "",
            "appearance_prompt": a.get("appearance_prompt") or "",
            "active_asset_id": a.get("active_asset_id") or "",
            "path": m.get("path") or "",
            "url": m.get("url") or "",
            "kind": m.get("kind") or "",
        }

    ep_shots = [
        s for s in (proj.get("shots") or [])
        if s.get("episode_id") == ep["id"] and s.get("lifecycle", "active") != "archived"
    ]
    ep_shots.sort(key=lambda x: int(x.get("timeline_order") or 0))

    act_order: dict[str, int] = {}
    scene_order: dict[tuple[str, str], int] = {}
    clip_counter: dict[tuple[str, str], int] = {}

    all_plans: list[dict[str, Any]] = []
    missing_plans: list[dict[str, Any]] = []
    for s in ep_shots:
        act_lbl = s.get("act") or "第一幕"
        scn_lbl = s.get("scene") or "SCN 1"
        if act_lbl not in act_order:
            act_order[act_lbl] = _parse_act_num(act_lbl) or (len(act_order) + 1)
        if (act_lbl, scn_lbl) not in scene_order:
            same_act_count = sum(1 for a_k, _ in scene_order if a_k == act_lbl)
            scene_order[(act_lbl, scn_lbl)] = _parse_scene_num(scn_lbl) or (same_act_count + 1)
        clip_counter[(act_lbl, scn_lbl)] = clip_counter.get((act_lbl, scn_lbl), 0) + 1

        is_empty = not bool(s.get("asset_id"))
        m = s.get("media") or {}
        ref_assets = [asset_by_id[rid] for rid in (s.get("asset_refs") or []) if rid in asset_by_id]
        entry = {
            "shot_id": s["id"],
            "timeline_order": s["timeline_order"],
            "act": act_lbl,
            "act_num": act_order[act_lbl],
            "scene": scn_lbl,
            "scene_num": scene_order[(act_lbl, scn_lbl)],
            "clip_num": clip_counter[(act_lbl, scn_lbl)],
            "title": s.get("title") or "",
            "shot_size": s.get("shot_size") or "中景",
            "camera_move": s.get("camera_move") or "",
            "seconds": float(s.get("seconds") or 5.0),
            "prompt": s.get("prompt") or "",
            "dialogue_sfx": s.get("dialogue_sfx") or "",
            "is_empty": is_empty,
            "asset_id": s.get("asset_id") or "",
            "media_path": m.get("path") or "",
            "ref_assets": ref_assets,
        }
        all_plans.append(entry)
        if is_empty:
            missing_plans.append(entry)

    ep_cues = [
        {
            "id": c["id"],
            "scope_type": c["scope_type"],
            "scope_key": c["scope_key"],
            "role": c["role"],
            "title": c["title"],
            "volume": c["volume"],
            "notes": c["notes"],
            "asset_id": c["asset_id"],
            "path": (c.get("media") or {}).get("path") or "",
        }
        for c in (proj.get("audio_cues") or [])
        if c.get("episode_id") == ep["id"]
    ]

    return {
        "ok": True,
        "project": {
            "id": proj["id"],
            "title": proj["title"],
            "aspect_ratio": proj.get("aspect_ratio") or "16:9",
            "style": proj.get("style") or "",
            "genre": proj.get("genre") or "",
        },
        "episode": {
            "id": ep["id"],
            "code": ep.get("code") or "EP01",
            "title": ep.get("title") or "",
            "synopsis": ep.get("synopsis") or "",
        },
        "summary": {
            "total_shots": len(all_plans),
            "filled_shots": len(all_plans) - len(missing_plans),
            "missing_shots": len(missing_plans),
            "audio_cues": len(ep_cues),
        },
        "missing_shots": missing_plans,
        "all_shots": all_plans,
        "project_assets": list(asset_by_id.values()),
        "audio_cues": ep_cues,
    }


# ------------------------------------------------------------------ documents, notes & media slots (v0.8.0)

_DOC_KINDS = {"note", "chapter", "script", "outline"}
_SLOT_KINDS = {"image", "video", "audio"}


def create_document(project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    now = _now()
    did = _new_id("doc")
    kind = str(payload.get("kind") or "note").strip().lower()
    if kind not in _DOC_KINDS:
        kind = "note"
    title = str(payload.get("title") or "").strip()[:160]
    if not title:
        title = {"note": "灵感随记", "chapter": "新章节", "script": "新脚本", "outline": "故事大纲"}.get(kind, "未命名文档")
    content = str(payload.get("content") or "")
    episode_id = str(payload.get("episode_id") or "").strip()
    tags = payload.get("tags")
    if isinstance(tags, str):
        tags = [t.strip() for t in re.split(r"[,，]+", tags) if t.strip()]
    elif not isinstance(tags, list):
        tags = []

    with connect() as conn:
        row = conn.execute("SELECT MAX(sort_order) AS m FROM studio_documents WHERE project_id = ?", (project_id,)).fetchone()
        next_order = int(row["m"] if row and row["m"] is not None else 0) + 1
        conn.execute(
            "INSERT INTO studio_documents "
            "(id, project_id, episode_id, kind, sort_order, title, content, tags_json, lifecycle, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (did, project_id, episode_id, kind, next_order, title, content, json.dumps(tags, ensure_ascii=False), now, now),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return {
        "id": did,
        "episode_id": episode_id,
        "kind": kind,
        "sort_order": next_order,
        "title": title,
        "content": content,
        "tags": tags,
        "slots": [],
        "created_at": now,
        "updated_at": now,
    }


def update_document(project_id: str, document_id: str, payload: dict[str, Any]) -> bool:
    fields: list[str] = []
    params: list[Any] = []
    if "title" in payload:
        fields.append("title = ?")
        params.append(str(payload["title"] or "").strip()[:160] or "未命名文档")
    if "kind" in payload:
        k = str(payload["kind"] or "note").strip().lower()
        fields.append("kind = ?")
        params.append(k if k in _DOC_KINDS else "note")
    if "content" in payload:
        fields.append("content = ?")
        params.append(str(payload["content"] or ""))
    if "episode_id" in payload:
        fields.append("episode_id = ?")
        params.append(str(payload["episode_id"] or "").strip())
    if "sort_order" in payload:
        try:
            fields.append("sort_order = ?")
            params.append(int(payload["sort_order"]))
        except (TypeError, ValueError):
            pass
    if "tags" in payload:
        tags = payload["tags"]
        if isinstance(tags, str):
            tags = [t.strip() for t in re.split(r"[,，]+", tags) if t.strip()]
        elif not isinstance(tags, list):
            tags = []
        fields.append("tags_json = ?")
        params.append(json.dumps(tags, ensure_ascii=False))
    if not fields:
        return False
    now = _now()
    fields.append("updated_at = ?")
    params.extend([now, document_id, project_id])
    with connect() as conn:
        cur = conn.execute(
            f"UPDATE studio_documents SET {', '.join(fields)} WHERE id = ? AND project_id = ?",
            params,
        )
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
            return True
    return False


def delete_document(project_id: str, document_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM studio_documents WHERE id = ? AND project_id = ?",
            (document_id, project_id),
        )
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (_now(), project_id))
            return True
    return False


def create_document_slot(project_id: str, document_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    now = _now()
    sid = _new_id("slot")
    kind = str(payload.get("kind") or "image").strip().lower()
    if kind not in _SLOT_KINDS:
        kind = "image"
    title = str(payload.get("title") or "").strip()[:120] or {"image": "插图槽", "video": "视频槽", "audio": "音频槽"}[kind]
    prompt = str(payload.get("prompt") or "").strip()[:2000]
    asset_id = str(payload.get("asset_id") or "").strip()
    notes = str(payload.get("notes") or "").strip()[:500]
    refs = payload.get("ref_asset_ids")
    if isinstance(refs, str):
        refs = [r.strip() for r in re.split(r"[,，]+", refs) if r.strip()]
    elif not isinstance(refs, list):
        refs = []

    with connect() as conn:
        row = conn.execute("SELECT MAX(sort_order) AS m FROM document_slots WHERE document_id = ?", (document_id,)).fetchone()
        next_order = int(row["m"] if row and row["m"] is not None else 0) + 1
        conn.execute(
            "INSERT INTO document_slots "
            "(id, project_id, document_id, sort_order, title, kind, prompt, ref_asset_ids_json, asset_id, notes, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (sid, project_id, document_id, next_order, title, kind, prompt, json.dumps(refs, ensure_ascii=False), asset_id, notes, now, now),
        )
        conn.execute("UPDATE studio_documents SET updated_at = ? WHERE id = ?", (now, document_id))
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    _persist_asset_ids([asset_id])
    media = resolve_media_map([asset_id]).get(asset_id) if asset_id else None
    return {
        "id": sid,
        "document_id": document_id,
        "sort_order": next_order,
        "title": title,
        "kind": kind,
        "prompt": prompt,
        "ref_asset_ids": refs,
        "asset_id": asset_id,
        "notes": notes,
        "media": media,
    }


def update_document_slot(project_id: str, slot_id: str, payload: dict[str, Any]) -> bool:
    fields: list[str] = []
    params: list[Any] = []
    if "title" in payload:
        fields.append("title = ?")
        params.append(str(payload["title"] or "").strip()[:120])
    if "kind" in payload:
        k = str(payload["kind"] or "image").strip().lower()
        fields.append("kind = ?")
        params.append(k if k in _SLOT_KINDS else "image")
    if "prompt" in payload:
        fields.append("prompt = ?")
        params.append(str(payload["prompt"] or "").strip()[:2000])
    if "asset_id" in payload:
        fields.append("asset_id = ?")
        params.append(str(payload["asset_id"] or "").strip())
    if "notes" in payload:
        fields.append("notes = ?")
        params.append(str(payload["notes"] or "").strip()[:500])
    if "ref_asset_ids" in payload:
        refs = payload["ref_asset_ids"]
        if isinstance(refs, str):
            refs = [r.strip() for r in re.split(r"[,，]+", refs) if r.strip()]
        elif not isinstance(refs, list):
            refs = []
        fields.append("ref_asset_ids_json = ?")
        params.append(json.dumps(refs, ensure_ascii=False))
    if not fields:
        return False
    now = _now()
    fields.append("updated_at = ?")
    params.extend([now, slot_id, project_id])
    updated = False
    with connect() as conn:
        cur = conn.execute(
            f"UPDATE document_slots SET {', '.join(fields)} WHERE id = ? AND project_id = ?",
            params,
        )
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
            updated = True
    if updated and "asset_id" in payload:
        _persist_asset_ids([str(payload.get("asset_id") or "").strip()])
    return updated


def delete_document_slot(project_id: str, slot_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM document_slots WHERE id = ? AND project_id = ?",
            (slot_id, project_id),
        )
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (_now(), project_id))
            return True
    return False


def promote_document_to_storyboard(project_id: str, document_id: str, episode_id: str) -> dict[str, Any]:
    """Optional bridge: push a document's media slots (or script text) into an episode storyboard."""
    proj = get_project_full(project_id)
    if not proj:
        return {"ok": False, "error": "project_not_found"}
    doc = next((d for d in (proj.get("documents") or []) if d["id"] == document_id), None)
    if not doc:
        return {"ok": False, "error": "document_not_found"}

    slots = doc.get("slots") or []
    if slots:
        created: list[dict[str, Any]] = []
        for sl in slots:
            if sl.get("kind") == "audio":
                continue
            shot = create_shot(
                project_id,
                episode_id,
                {
                    "act": "第一幕",
                    "scene": "SCN 1",
                    "title": sl.get("title") or doc["title"],
                    "prompt": sl.get("prompt") or "",
                    "asset_id": sl.get("asset_id") or "",
                },
            )
            refs = sl.get("ref_asset_ids") or []
            if refs:
                with connect() as conn:
                    for order, rid in enumerate(refs):
                        conn.execute(
                            "INSERT OR IGNORE INTO shot_asset_refs (shot_id, studio_asset_id, sort_order) VALUES (?, ?, ?)",
                            (shot["id"], str(rid), order),
                        )
            shot["asset_refs"] = refs
            created.append(shot)
        return {"ok": True, "source": "slots", "created_count": len(created), "shots": created}

    # Otherwise try parsing document Markdown/CSV/JSON content as a storyboard script
    return import_storyboard_script(project_id, episode_id, doc.get("content") or "")


def get_project_workspace_plan(project_id: str) -> dict[str, Any] | None:
    """Return a unified Agent-friendly overview of missing document slots + missing episode shots."""
    proj = get_project_full(project_id)
    if not proj:
        return None
    asset_by_id = {
        a["id"]: {
            "id": a["id"],
            "type": a["type"],
            "name": a["name"],
            "path": (a.get("media") or {}).get("path") or "",
        }
        for a in (proj.get("assets") or [])
    }
    missing_doc_slots: list[dict[str, Any]] = []
    for d in proj.get("documents") or []:
        for sl in d.get("slots") or []:
            if not sl.get("asset_id"):
                missing_doc_slots.append({
                    "document_id": d["id"],
                    "document_title": d["title"],
                    "document_kind": d["kind"],
                    "slot_id": sl["id"],
                    "title": sl["title"],
                    "kind": sl["kind"],
                    "prompt": sl["prompt"],
                    "ref_assets": [asset_by_id[rid] for rid in (sl.get("ref_asset_ids") or []) if rid in asset_by_id],
                })
    episodes_summary = []
    for ep in proj.get("episodes") or []:
        ep_plan = get_episode_production_plan(project_id, ep["id"])
        if ep_plan:
            episodes_summary.append({
                "episode": ep_plan["episode"],
                "summary": ep_plan["summary"],
                "missing_shots": ep_plan["missing_shots"],
            })
    return {
        "ok": True,
        "project": {
            "id": proj["id"],
            "title": proj["title"],
            "aspect_ratio": proj.get("aspect_ratio") or "16:9",
            "style": proj.get("style") or "",
        },
        "missing_document_slots": missing_doc_slots,
        "episodes": episodes_summary,
        "project_assets": list(asset_by_id.values()),
    }


def interpret_creation_intent(prompt: str, attachments: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Classify a freeform creation prompt + media attachments into a structured intent."""
    text = str(prompt or "").strip()
    low = text.lower()
    atts = [a for a in (attachments or []) if isinstance(a, dict)]
    att_kinds = [str(a.get("kind") or "text").lower() for a in atts]

    intent = "note"
    label = "灵感记录"
    confidence = 0.65

    if any(k in low for k in ("脚本", "分镜", "剧本", "大纲", "故事", "几幕", "几场", "script", "storyboard", "outline")):
        intent, label, confidence = "script", "策划分镜脚本", 0.9
    elif any(k in low for k in ("视频", "动画", "运镜", "镜头", "转动态", "动起来", "video", "animate", "motion", "fps")):
        intent, label, confidence = "video", "生成视频片段", 0.9
    elif any(k in low for k in ("音频", "配音", "台词", "音效", "bgm", "音乐", "旁白", "歌声", "audio", "voice", "sfx", "music")):
        intent, label, confidence = "audio", "生成音频 / 配音", 0.88
    elif any(k in low for k in ("图", "海报", "角色", "场景", "立绘", "封面", "设定图", "插图", "image", "photo", "draw", "paint")):
        intent, label, confidence = "image", "生成图像 / 设定", 0.88
    elif "image" in att_kinds and any(k in low for k in ("动", "视频", "参考", "变")):
        intent, label, confidence = "video", "图生视频", 0.82
    elif "image" in att_kinds:
        intent, label, confidence = "image", "参考图再创作", 0.76
    elif "video" in att_kinds:
        intent, label, confidence = "video", "视频二次创作", 0.78
    elif "audio" in att_kinds:
        intent, label, confidence = "audio", "音频配镜 / 声音处理", 0.78

    att_summary: dict[str, int] = {}
    for k in att_kinds:
        att_summary[k] = att_summary.get(k, 0) + 1

    suggested_actions = {
        "script": ["保存为项目脚本", "拆解分镜时间轴", "发送给 Agent 扩写"],
        "video": ["发送给 Agent 生成视频", "保存为灵感待执行", "转入项目分镜"],
        "image": ["发送给 Agent 生成图片", "保存为灵感待执行", "加入项目资产设定"],
        "audio": ["发送给 Agent 生成音频", "保存为灵感待执行", "挂载到时间轴"],
        "note": ["保存为灵感记录", "扩展为分镜脚本", "转入新建项目"],
    }.get(intent, ["保存为灵感记录"])

    return {
        "intent": intent,
        "label": label,
        "confidence": confidence,
        "prompt": text,
        "attachments": atts,
        "attachments_summary": att_summary,
        "suggested_actions": suggested_actions,
    }


def _inspiration_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    try:
        atts = json.loads(row["attachments_json"] or "[]")
    except (TypeError, ValueError):
        atts = []
    try:
        meta = json.loads(row["meta_json"] or "{}")
    except (TypeError, ValueError):
        meta = {}
    return {
        "id": row["id"],
        "prompt": row["prompt"],
        "intent": row["intent"],
        "intent_label": row["intent_label"],
        "attachments": atts if isinstance(atts, list) else [],
        "project_id": row["project_id"],
        "status": row["status"],
        "meta": meta if isinstance(meta, dict) else {},
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_inspirations(limit: int = 50) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM studio_inspirations ORDER BY updated_at DESC LIMIT ?",
            (max(1, min(int(limit or 50), 200)),),
        ).fetchall()
    return [_inspiration_row_to_dict(r) for r in rows]


def create_inspiration(
    prompt: str,
    attachments: list[dict[str, Any]] | None = None,
    project_id: str = "",
    intent: str = "",
) -> dict[str, Any]:
    parsed = interpret_creation_intent(prompt, attachments)
    final_intent = (intent or parsed["intent"]).strip() or "note"
    label_map = {
        "script": "策划分镜脚本",
        "video": "生成视频片段",
        "image": "生成图像 / 设定",
        "audio": "生成音频 / 配音",
        "note": "灵感记录",
    }
    final_label = label_map.get(final_intent, parsed["label"])
    now = _now()
    iid = _new_id("insp")
    with connect() as conn:
        conn.execute(
            "INSERT INTO studio_inspirations "
            "(id, prompt, intent, intent_label, attachments_json, project_id, status, meta_json, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?)",
            (
                iid,
                parsed["prompt"],
                final_intent,
                final_label,
                json.dumps(parsed["attachments"], ensure_ascii=False),
                str(project_id or "").strip(),
                json.dumps({"confidence": parsed["confidence"], "suggested_actions": parsed["suggested_actions"]}, ensure_ascii=False),
                now,
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM studio_inspirations WHERE id = ?", (iid,)).fetchone()
    return _inspiration_row_to_dict(row) if row else {"id": iid}


def delete_inspiration(inspiration_id: str) -> bool:
    iid = str(inspiration_id or "").strip()
    if not iid:
        return False
    with connect() as conn:
        cur = conn.execute("DELETE FROM studio_inspirations WHERE id = ?", (iid,))
        conn.commit()
        return cur.rowcount > 0


def promote_inspiration_to_project(
    inspiration_id: str,
    project_id: str = "",
    new_project_title: str = "",
) -> dict[str, Any]:
    iid = str(inspiration_id or "").strip()
    with connect() as conn:
        row = conn.execute("SELECT * FROM studio_inspirations WHERE id = ?", (iid,)).fetchone()
    if not row:
        raise KeyError("inspiration_not_found")
    insp = _inspiration_row_to_dict(row)
    pid = str(project_id or "").strip()
    if not pid:
        title = str(new_project_title or "").strip() or (insp["prompt"][:24] or "灵感新项目")
        proj = create_project({"title": title})
        pid = proj["id"]
    doc_title = (insp["prompt"].splitlines()[0][:36] if insp["prompt"] else "") or insp["intent_label"] or "灵感创作"
    doc = create_document(
        pid,
        {
            "title": doc_title,
            "kind": "script" if insp["intent"] == "script" else "note",
            "content": insp["prompt"],
        },
    )
    now = _now()
    with connect() as conn:
        conn.execute(
            "UPDATE studio_inspirations SET project_id = ?, status = 'promoted', updated_at = ? WHERE id = ?",
            (pid, now, iid),
        )
        conn.commit()
    return {"ok": True, "project_id": pid, "document": doc}
