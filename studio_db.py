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
from typing import Any, Iterator
from urllib.parse import quote

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    slug TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '系列短片',
    genre TEXT NOT NULL DEFAULT '剧情',
    style TEXT NOT NULL DEFAULT '电影写实',
    description TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    cover_asset_id TEXT NOT NULL DEFAULT '',
    aspect_ratio TEXT NOT NULL DEFAULT '16:9',
    lifecycle TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS episodes (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    code TEXT NOT NULL DEFAULT 'EP01',
    kind TEXT NOT NULL DEFAULT 'episode',
    sort_order INTEGER NOT NULL DEFAULT 1,
    title TEXT NOT NULL,
    synopsis TEXT NOT NULL DEFAULT '',
    acts_json TEXT NOT NULL DEFAULT '{}',
    timeline_json TEXT NOT NULL DEFAULT '{}',
    lifecycle TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_ep_proj ON episodes(project_id, sort_order);

CREATE TABLE IF NOT EXISTS shots (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    episode_id TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    timeline_order INTEGER NOT NULL DEFAULT 1,
    code TEXT NOT NULL DEFAULT '',
    act TEXT NOT NULL DEFAULT '第一幕',
    scene TEXT NOT NULL DEFAULT 'SCN 1',
    title TEXT NOT NULL,
    shot_size TEXT NOT NULL DEFAULT '中景',
    camera_move TEXT NOT NULL DEFAULT '',
    seconds REAL NOT NULL DEFAULT 5.0,
    trim_in_sec REAL NOT NULL DEFAULT 0.0,
    trim_out_sec REAL NOT NULL DEFAULT 0.0,
    prompt TEXT NOT NULL DEFAULT '',
    dialogue_sfx TEXT NOT NULL DEFAULT '',
    active_version_id TEXT NOT NULL DEFAULT '',
    asset_id TEXT NOT NULL DEFAULT '',
    lifecycle TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_shots_ep ON shots(episode_id, timeline_order);
CREATE INDEX IF NOT EXISTS idx_studio_shots_proj ON shots(project_id);

CREATE TABLE IF NOT EXISTS shot_versions (
    id TEXT PRIMARY KEY,
    shot_id TEXT NOT NULL REFERENCES shots(id) ON DELETE CASCADE,
    version TEXT NOT NULL DEFAULT 'v1',
    asset_id TEXT NOT NULL DEFAULT '',
    feedback TEXT NOT NULL DEFAULT '',
    workflow_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_sv_shot ON shot_versions(shot_id);

CREATE TABLE IF NOT EXISTS studio_assets (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    type TEXT NOT NULL DEFAULT 'character',
    name TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    appearance_prompt TEXT NOT NULL DEFAULT '',
    active_asset_id TEXT NOT NULL DEFAULT '',
    lifecycle TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_assets_proj ON studio_assets(project_id);

CREATE TABLE IF NOT EXISTS studio_asset_versions (
    id TEXT PRIMARY KEY,
    studio_asset_id TEXT NOT NULL REFERENCES studio_assets(id) ON DELETE CASCADE,
    state_label TEXT NOT NULL DEFAULT '默认',
    version TEXT NOT NULL DEFAULT 'v1',
    asset_id TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_sav_asset ON studio_asset_versions(studio_asset_id);

CREATE TABLE IF NOT EXISTS shot_asset_refs (
    shot_id TEXT NOT NULL REFERENCES shots(id) ON DELETE CASCADE,
    studio_asset_id TEXT NOT NULL REFERENCES studio_assets(id) ON DELETE CASCADE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (shot_id, studio_asset_id)
);

CREATE TABLE IF NOT EXISTS cuts (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    episode_id TEXT REFERENCES episodes(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT 'editing',
    output_asset_id TEXT NOT NULL DEFAULT '',
    duration_sec REAL NOT NULL DEFAULT 0.0,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_cuts_proj ON cuts(project_id);
"""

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
            conn.execute("UPDATE shots SET act = '第一幕' WHERE act IN ('起', 'ACT 1', '')")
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
        return None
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
    return None


def resolve_media_map(asset_ids: list[str]) -> dict[str, dict[str, Any]]:
    ids = list(dict.fromkeys(str(i).strip() for i in asset_ids if str(i or "").strip()))
    if not ids:
        return {}
    try:
        rows = _common().asset_rows(ids)
    except Exception:  # noqa: BLE001
        rows = {}
    out: dict[str, dict[str, Any]] = {}
    for aid in ids:
        row = rows.get(aid) or {}
        path = str(row.get("path") or "")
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


# ------------------------------------------------------------------ projects


def list_projects() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT p.*,
                   (SELECT COUNT(*) FROM episodes e WHERE e.project_id = p.id AND e.lifecycle != 'archived') AS ep_count,
                   (SELECT COUNT(*) FROM shots s WHERE s.project_id = p.id AND s.lifecycle != 'archived') AS shot_count,
                   (SELECT COUNT(*) FROM studio_assets a WHERE a.project_id = p.id AND a.lifecycle != 'archived') AS asset_count
              FROM projects p
             WHERE p.lifecycle != 'archived'
             ORDER BY p.updated_at DESC, p.created_at DESC
            """
        ).fetchall()
        fallback_covers: dict[str, str] = {}
        for r in rows:
            if r["cover_asset_id"]:
                continue
            shot_row = conn.execute(
                """
                SELECT s.asset_id
                  FROM shots s
                  JOIN episodes e ON e.id = s.episode_id
                 WHERE s.project_id = ?
                   AND s.lifecycle != 'archived'
                   AND e.lifecycle != 'archived'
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
            "episode_count": int(r["ep_count"] or 0),
            "shot_count": int(r["shot_count"] or 0),
            "asset_count": int(r["asset_count"] or 0),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        })
    return result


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
               VALUES (?, ?, 'EP01', 'episode', 1, '第一集', '', 'active', ?, ?)""",
            (ep_id, pid, now, now),
        )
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
        tags_json = (
            json.dumps([str(t).strip() for t in (payload.get("tags") or []) if str(t).strip()][:20], ensure_ascii=False)
            if "tags" in payload
            else row["tags_json"]
        )
        conn.execute(
            """UPDATE projects
                  SET title=?, slug=?, category=?, genre=?, style=?, description=?, tags_json=?, cover_asset_id=?, aspect_ratio=?, updated_at=?
                WHERE id=?""",
            (title or "未命名项目", _slugify(title or "未命名项目"), category, genre, style, description, tags_json, cover_id, aspect, now, project_id),
        )
    return get_project_full(project_id)


def delete_project(project_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        return cur.rowcount > 0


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
        for offset in range(0, len(set_ids), 200):
            chunk = set_ids[offset : offset + 200]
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


def get_project_full(project_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        proj = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            return None
        episodes = conn.execute(
            "SELECT * FROM episodes WHERE project_id = ? AND lifecycle != 'archived' ORDER BY sort_order ASC, created_at ASC",
            (project_id,),
        ).fetchall()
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

        assets = conn.execute(
            "SELECT * FROM studio_assets WHERE project_id = ? AND lifecycle != 'archived' ORDER BY type ASC, created_at ASC",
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

        cuts = conn.execute(
            "SELECT * FROM cuts WHERE project_id = ? ORDER BY updated_at DESC",
            (project_id,),
        ).fetchall()

    # Batch resolve all ComfyUI asset_ids
    all_media_ids: list[str] = []
    if proj["cover_asset_id"]:
        all_media_ids.append(proj["cover_asset_id"])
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

    media = resolve_media_map(all_media_ids)
    lib_versions = resolve_library_versions([s["asset_id"] for s in shots if s["asset_id"]])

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
        "created_at": proj["created_at"],
        "updated_at": proj["updated_at"],
        "episodes": [
            {
                "id": e["id"],
                "code": e["code"],
                "kind": e["kind"],
                "sort_order": e["sort_order"],
                "title": e["title"],
                "synopsis": e["synopsis"],
                "acts": _json_dict(e["acts_json"]),
                "timeline": _json_dict(e["timeline_json"]),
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
                "title": s["title"],
                "shot_size": s["shot_size"],
                "camera_move": s["camera_move"],
                "seconds": float(s["seconds"] or 5.0),
                "trim_in_sec": float(s["trim_in_sec"] or 0.0),
                "trim_out_sec": float(s["trim_out_sec"] or 0.0),
                "prompt": s["prompt"],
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
                "media": media.get(a["active_asset_id"] or ""),
                "versions": [
                    {**av, "media": media.get(av["asset_id"] or "")}
                    for av in av_by_asset.get(a["id"], [])
                ],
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
        conn.execute(
            "UPDATE episodes SET code=?, title=?, kind=?, synopsis=?, updated_at=? WHERE id=?",
            (code, title, kind, synopsis, now, episode_id),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return True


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
        prompt = str(payload.get("prompt") or "").strip()[:4000]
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
            "prompt": str(payload["prompt"]).strip()[:4000] if "prompt" in payload else row["prompt"],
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
    return True


def add_shot_version(shot_id: str, asset_id: str, *, feedback: str = "", workflow_name: str = "") -> dict[str, Any]:
    now = _now()
    vid = _new_id("sv")
    with connect() as conn:
        srow = conn.execute("SELECT project_id FROM shots WHERE id = ?", (shot_id,)).fetchone()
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
        for idx, item in enumerate(ordered, start=1):
            meta = dict(item["meta"])
            meta["waxa_version"] = {
                "set": set_id,
                "index": idx,
                "main": item["id"] == chosen_main,
            }
            con.execute(
                "UPDATE assets SET user_metadata = ? WHERE id = ?",
                (json.dumps(meta, ensure_ascii=False), item["id"]),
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
) -> int:
    """Move or copy selected shots to an exact ACT / SCN / CLIP position."""
    clean = list(dict.fromkeys(str(i).strip() for i in shot_ids if str(i or "").strip()))
    if not clean:
        return 0
    act_label = _norm_act_label(target_act)
    scene_label = _norm_scene_label(target_scene)
    clip_pos = max(1, int(target_clip_pos or 1))
    now = _now()

    with connect() as conn:
        all_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM shots WHERE project_id = ? AND episode_id = ? AND lifecycle != 'archived' "
                "ORDER BY timeline_order ASC, created_at ASC",
                (project_id, episode_id),
            ).fetchall()
        ]
        by_id = {r["id"]: r for r in all_rows}
        chosen = [by_id[sid] for sid in clean if sid in by_id]
        if not chosen:
            return 0

        if mode == "copy":
            inserted: list[dict[str, Any]] = []
            for src in chosen:
                new_sid = _new_id("shot")
                new_vid = ""
                conn.execute(
                    """INSERT INTO shots
                       (id, project_id, episode_id, timeline_order, code, act, scene, title, shot_size, camera_move,
                        seconds, trim_in_sec, trim_out_sec, prompt, dialogue_sfx, active_version_id, asset_id, lifecycle, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, 'active', ?, ?)""",
                    (
                        new_sid, project_id, episode_id, 0, src["code"], act_label, scene_label,
                        src["title"], src["shot_size"], src["camera_move"], src["seconds"],
                        src["trim_in_sec"], src["trim_out_sec"], src["prompt"], src["dialogue_sfx"],
                        src["asset_id"], now, now,
                    ),
                )
                if src["asset_id"]:
                    new_vid = _new_id("sv")
                    conn.execute(
                        "INSERT INTO shot_versions (id, shot_id, version, asset_id, feedback, workflow_name, created_at) "
                        "VALUES (?, ?, 'v1', ?, '', '', ?)",
                        (new_vid, new_sid, src["asset_id"], now),
                    )
                    conn.execute("UPDATE shots SET active_version_id = ? WHERE id = ?", (new_vid, new_sid))
                inserted.append({"id": new_sid, "act": act_label, "scene": scene_label})
            pool = all_rows
            moving = inserted
        else:
            chosen_set = set(clean)
            pool = [r for r in all_rows if r["id"] not in chosen_set]
            for r in chosen:
                r["act"] = act_label
                r["scene"] = scene_label
                conn.execute(
                    "UPDATE shots SET act = ?, scene = ?, lifecycle = 'active', updated_at = ? WHERE id = ?",
                    (act_label, scene_label, now, r["id"]),
                )
            moving = chosen

        # Find insertion index inside pool matching (act_label, scene_label)
        scene_indices = [
            i for i, r in enumerate(pool)
            if (r.get("act") or "第一幕") == act_label and (r.get("scene") or "SCN 1") == scene_label
        ]
        if scene_indices:
            insert_at = scene_indices[0] + min(clip_pos - 1, len(scene_indices))
        else:
            act_indices = [i for i, r in enumerate(pool) if (r.get("act") or "第一幕") == act_label]
            insert_at = (act_indices[-1] + 1) if act_indices else len(pool)

        final_order = pool[:insert_at] + moving + pool[insert_at:]
        for order, item in enumerate(final_order, start=1):
            conn.execute(
                "UPDATE shots SET timeline_order = ?, updated_at = ? WHERE id = ?",
                (order, now, item["id"]),
            )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return len(moving)


# ------------------------------------------------------------------ studio assets (character / scene / prop)


def create_studio_asset(project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    now = _now()
    aid = _new_id("sa")
    kind = str(payload.get("type") or "character").strip()[:20]
    name = str(payload.get("name") or "未命名设定").strip()[:120]
    summary = str(payload.get("summary") or "").strip()[:500]
    prompt = str(payload.get("appearance_prompt") or "").strip()[:2000]
    active_asset_id = str(payload.get("active_asset_id") or "").strip()
    with connect() as conn:
        conn.execute(
            """INSERT INTO studio_assets
               (id, project_id, type, name, summary, appearance_prompt, active_asset_id, lifecycle, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)""",
            (aid, project_id, kind, name, summary, prompt, active_asset_id, now, now),
        )
        if active_asset_id:
            avid = _new_id("sav")
            conn.execute(
                "INSERT INTO studio_asset_versions (id, studio_asset_id, state_label, version, asset_id, notes, created_at) VALUES (?, ?, ?, 'v1', ?, '', ?)",
                (avid, aid, str(payload.get("state_label") or "默认")[:40], active_asset_id, now),
            )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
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
    return {"id": avid, "version": ver, "asset_id": asset_id}


def delete_studio_asset(project_id: str, studio_asset_id: str) -> bool:
    now = _now()
    with connect() as conn:
        cur = conn.execute("DELETE FROM studio_assets WHERE id = ? AND project_id = ?", (studio_asset_id, project_id))
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
            return True
    return False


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
        "title": clean_title,
        "rel_dir": rel_dir,
        "filename_stem": stem,
    }


def set_asset_title_description(asset_id: str, title: str = "", description: str = "") -> None:
    """Persist waxa_title / waxa_description into ComfyUI's assets.user_metadata."""
    aid = str(asset_id or "").strip()
    clean_title = str(title or "").strip()[:200]
    clean_desc = str(description or "").strip()[:2000]
    if not aid or (not clean_title and not clean_desc):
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
        row = con.execute("SELECT user_metadata FROM assets WHERE id = ?", (aid,)).fetchone()
        if not row:
            return
        meta = _json_dict(row["user_metadata"])
        if clean_title:
            meta["waxa_title"] = clean_title
        if clean_desc:
            meta["waxa_description"] = clean_desc
        con.execute(
            "UPDATE assets SET user_metadata = ? WHERE id = ?",
            (json.dumps(meta, ensure_ascii=False), aid),
        )
        con.commit()
    except Exception:  # noqa: BLE001
        pass
    finally:
        con.close()


def attach_node_saved_asset(
    target: dict[str, Any],
    asset_id: str,
    *,
    workflow_name: str = "",
) -> dict[str, Any]:
    """Attach a saved asset to the pre-resolved project/episode/act/scene/clip target."""
    if not target.get("linked") or not asset_id:
        return {"attached": False, "reason": "no_project_or_asset"}

    project_id = str(target["project_id"])
    episode_id = str(target["episode_id"])
    now = _now()

    target_shot_id = target.get("target_shot_id")
    if target_shot_id:
        res = add_shot_version(str(target_shot_id), asset_id, workflow_name=workflow_name)
        with connect() as conn:
            if target.get("title"):
                row = conn.execute("SELECT title FROM shots WHERE id = ?", (target_shot_id,)).fetchone()
                cur_title = str(row["title"] or "") if row else ""
                if not cur_title or cur_title.startswith(("Clip ", "镜头 ", "ComfyUI")):
                    conn.execute(
                        "UPDATE shots SET title = ?, updated_at = ? WHERE id = ?",
                        (str(target["title"])[:120], now, target_shot_id),
                    )
            conn.execute("UPDATE episodes SET updated_at = ? WHERE id = ?", (now, episode_id))
        return {"attached": True, "project_id": project_id, "episode_id": episode_id, "shot_id": target_shot_id, **res}

    shot_title = str(target.get("title") or "").strip() or f"Clip {target.get('clip_num', 1)}"
    created = create_shot(
        project_id,
        episode_id,
        {
            "act": target.get("act_label") or "第一幕",
            "scene": target.get("scene_label") or "SCN 1",
            "title": shot_title,
            "asset_id": asset_id,
        },
    )
    new_sid = str(created["id"])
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
        pool = [r["id"] for r in active_rows if r["id"] != new_sid]
        if insert_before and insert_before in pool:
            idx = pool.index(insert_before)
            ordered = pool[:idx] + [new_sid] + pool[idx:]
        elif insert_after and insert_after in pool:
            idx = pool.index(insert_after) + 1
            ordered = pool[:idx] + [new_sid] + pool[idx:]
        else:
            ordered = pool + [new_sid]
        for order, sid in enumerate(ordered, start=1):
            conn.execute("UPDATE shots SET timeline_order = ?, updated_at = ? WHERE id = ?", (order, now, sid))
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

    with connect() as conn:
        proj = conn.execute("SELECT id, cover_asset_id FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            return {"attached": False, "reason": "project_not_found"}

        if target_kind in ("character", "scene", "prop", "style"):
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
    return {"id": cid, "title": title, "output_asset_id": asset_id, "duration_sec": duration_sec}


def _sibling_asset_ids_by_path(asset_id: str) -> list[str]:
    """Return [asset_id, ...siblings sharing the same disk path] so retired pre-job rows still match."""
    aid = str(asset_id or "").strip()
    if not aid:
        return []
    ids = [aid]
    try:
        db_path_str = _common().assets_db_path()
        if not os.path.exists(db_path_str):
            return ids
        con = sqlite3.connect(f"file:{db_path_str}?mode=ro", uri=True, timeout=10)
        try:
            row = con.execute(
                "SELECT ac.path FROM assets a JOIN asset_contents ac ON ac.id = a.content_id WHERE a.id = ?",
                (aid,),
            ).fetchone()
            if row and row[0]:
                for r in con.execute(
                    "SELECT a.id FROM assets a JOIN asset_contents ac ON ac.id = a.content_id WHERE ac.path = ?",
                    (row[0],),
                ).fetchall():
                    sid = str(r[0] or "").strip()
                    if sid and sid not in ids:
                        ids.append(sid)
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        pass
    return ids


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
