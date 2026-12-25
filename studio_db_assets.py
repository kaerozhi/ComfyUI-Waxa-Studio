"""Waxa Studio — Studio assets: siblings, attrs sync, cross-project/episode references."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from typing import Any


def _db() -> Any:
    try:
        from . import studio_db
    except ImportError:  # standalone top-level import
        import studio_db  # type: ignore
    return studio_db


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
        fcon = _db()._open_flags_ro(con)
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
    records = _db()._load_asset_records(clean)
    return _db()._build_attrs_map(records, clean)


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
        db_path_str = _db()._common().assets_db_path()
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
            meta = _db()._json_dict(r["user_metadata"])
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
    except Exception as error:  # noqa: BLE001
        _db()._ops_log("sync_asset_attrs", "failed", error=str(error), asset_id=aid)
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
        db_path_str = _db()._common().assets_db_path()
        if db_path_str and os.path.exists(db_path_str):
            con = _db()._common().open_assets_ro(db_path_str)
            try:
                sib_ids = _sibling_asset_ids(con, [aid]).get(aid, [aid])
            finally:
                con.close()
    except Exception:  # noqa: BLE001
        pass
    now = _db()._now()
    ph = ",".join("?" * len(sib_ids))
    with _db().connect() as conn:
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

    _db().resolve_media_map([asset_id], persist=True)
    project_id = str(target["project_id"])
    episode_id = str(target["episode_id"])
    now = _db()._now()
    clean_refs = list(dict.fromkeys(str(r).strip() for r in (asset_refs or []) if str(r or "").strip()))

    def _save_refs(conn: sqlite3.Connection, sid: str) -> None:
        for idx, ref_id in enumerate(clean_refs):
            conn.execute(
                "INSERT OR IGNORE INTO shot_asset_refs (shot_id, studio_asset_id, sort_order) VALUES (?, ?, ?)",
                (sid, ref_id, idx),
            )

    target_shot_id = target.get("target_shot_id")
    pending_ver_aids: list[str] = []
    pending_persist: list[str] = []
    if target_shot_id:
        with _db().connect() as conn:
            res = _db()._add_shot_version_in_tx(
                conn, str(target_shot_id), asset_id, workflow_name=workflow_name, now=now,
            )
            pending_ver_aids = res["ver_aids"]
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
        if len(pending_ver_aids) >= 2:
            _db()._sync_library_version_group(pending_ver_aids, main_asset_id=asset_id)
        _db()._persist_asset_ids([asset_id, *pending_ver_aids])
        return {"attached": True, "project_id": project_id, "episode_id": episode_id, "shot_id": target_shot_id, **res}

    pad_empty_scenes = [str(s) for s in (target.get("pad_empty_scenes") or []) if str(s or "").strip()]
    pad_scene_ids: list[str] = []
    pad_empty_count = max(0, int(target.get("pad_empty_count") or 0))
    pad_ids: list[str] = []
    shot_title = str(target.get("title") or "").strip() or f"Clip {target.get('clip_num', 1)}"
    shot_desc = str(target.get("description") or "").strip()
    created: dict[str, Any] = {}
    with _db().connect() as conn:
        for scn_label in pad_empty_scenes:
            pad_scn_shot = _db()._insert_shot_in_tx(
                conn, project_id, episode_id,
                {"act": target.get("act_label") or "第一幕", "scene": scn_label, "title": "空镜", "asset_id": ""},
                now,
            )
            pad_scene_ids.append(str(pad_scn_shot["id"]))
        for _ in range(pad_empty_count):
            pad_shot = _db()._insert_shot_in_tx(
                conn, project_id, episode_id,
                {"act": target.get("act_label") or "第一幕", "scene": target.get("scene_label") or "SCN 1", "title": "空镜", "asset_id": ""},
                now,
            )
            pad_ids.append(str(pad_shot["id"]))
        created = _db()._insert_shot_in_tx(
            conn, project_id, episode_id,
            {
                "act": target.get("act_label") or "第一幕",
                "scene": target.get("scene_label") or "SCN 1",
                "title": shot_title,
                "prompt": shot_desc,
                "asset_id": asset_id,
            },
            now,
        )
        new_sid = str(created["id"])
        inserted_ids = [*pad_scene_ids, *pad_ids, new_sid]
        inserted_set = set(inserted_ids)
        insert_after = target.get("insert_after_shot_id")
        insert_before = target.get("insert_before_shot_id")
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

    _db()._persist_asset_ids([asset_id])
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
    project_id = _db().parse_project_choice(project_choice)
    if not project_id or not asset_id:
        return {"attached": False, "reason": "no_project_or_asset"}
    target_kind = _db()._normalize_studio_asset_type(target_kind, default="shot")

    with _db().connect() as conn:
        proj = conn.execute("SELECT id, cover_asset_id FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            return {"attached": False, "reason": "project_not_found"}

        if target_kind in _db()._STUDIO_TYPE_LABELS:
            name = (target_name or "").strip()[:120] or f"新{target_kind}"
            existing = conn.execute(
                "SELECT id FROM studio_assets WHERE project_id = ? AND type = ? AND name = ? AND lifecycle != 'archived' LIMIT 1",
                (project_id, target_kind, name),
            ).fetchone()
            if existing:
                res = _db().add_studio_asset_version(existing["id"], asset_id, notes=workflow_name)
                return {"attached": True, "project_id": project_id, "kind": target_kind, **res}
            res = _db().create_studio_asset(project_id, {"type": target_kind, "name": name, "active_asset_id": asset_id})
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
            ep_data = _db().create_episode(project_id, {"code": episode_code.strip() or "EP01", "title": "第一集"})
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
                res = _db().add_shot_version(existing_shot["id"], asset_id, workflow_name=workflow_name)
                return {"attached": True, "project_id": project_id, "episode_id": episode_id, "kind": "shot", **res}

    res = _db().create_shot(
        project_id,
        episode_id,
        {"title": shot_name or "ComfyUI 生成镜头", "asset_id": asset_id},
    )
    return {"attached": True, "project_id": project_id, "episode_id": episode_id, "kind": "shot", **res}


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
        db_path_str = _db()._common().assets_db_path()
        if os.path.exists(db_path_str):
            con = sqlite3.connect(_db()._readonly_uri(db_path_str), uri=True, timeout=10)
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
        with _db().connect() as conn:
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
            con = sqlite3.connect(_db()._readonly_uri(db_path_str), uri=True, timeout=10)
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
        with _db().connect() as conn:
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
        assets_db = _db()._common().assets_db_path()
    except Exception:  # noqa: BLE001
        assets_db = ""
    assets_exists = bool(assets_db and os.path.exists(assets_db))

    if assets_exists:
        try:
            con = sqlite3.connect(
                _db()._readonly_uri(assets_db), uri=True, timeout=10,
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
        with _db().connect() as conn:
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
                _db()._readonly_uri(assets_db), uri=True, timeout=10,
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
    path = _db().db_path()
    if not os.path.exists(path):
        return []
    all_ids = _sibling_asset_ids_by_path(aid)
    ph = ",".join("?" * len(all_ids))
    with _db().connect() as conn:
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
            SELECT p.id, p.title, sa.type AS ref_kind, sa.name AS target_name, coalesce(sa.episode_id, '') AS episode_id
              FROM studio_assets sa
              JOIN projects p ON p.id = sa.project_id
             WHERE p.lifecycle != 'archived' AND sa.lifecycle != 'archived' AND sa.active_asset_id IN ({ph})
            UNION
            SELECT p.id, p.title, sa.type AS ref_kind, sa.name AS target_name, coalesce(sa.episode_id, '') AS episode_id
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
            SELECT p.id, p.title, eac.role AS ref_kind, eac.title AS target_name, eac.episode_id
              FROM episode_audio_cues eac
              JOIN projects p ON p.id = eac.project_id
             WHERE p.lifecycle != 'archived' AND eac.asset_id IN ({ph})
            UNION
            SELECT p.id, p.title, 'cover' AS ref_kind, '项目封面' AS target_name, '' AS episode_id
              FROM projects p
             WHERE p.lifecycle != 'archived' AND p.cover_asset_id IN ({ph})
            """,
            [*all_ids, *all_ids, *all_ids, *all_ids, *all_ids, *all_ids, *all_ids],
        ).fetchall()

        ep_ids = list(
            dict.fromkeys(str(r["episode_id"] or "").strip() for r in rows if str(r["episode_id"] or "").strip())
        )
        ep_map: dict[str, dict[str, str]] = {}
        if ep_ids:
            ep_ph = ",".join("?" * len(ep_ids))
            for er in conn.execute(
                f"SELECT id, code, title FROM episodes WHERE id IN ({ep_ph}) AND lifecycle != 'archived'",
                ep_ids,
            ).fetchall():
                ep_map[str(er["id"])] = {
                    "id": str(er["id"]),
                    "code": str(er["code"] or ""),
                    "title": str(er["title"] or ""),
                }

    by_project: dict[str, dict[str, Any]] = {}
    for r in rows:
        pid = r["id"]
        entry = by_project.get(pid)
        detail = str(r["target_name"] or "").strip()
        eid = str(r["episode_id"] or "").strip()
        ep_info = ep_map.get(eid) if eid else None
        if entry is None:
            by_project[pid] = {
                "id": pid,
                "title": r["title"],
                "episode_id": eid,
                "episodes": [ep_info] if ep_info else [],
                "refs": [detail] if detail else [],
            }
        else:
            if not entry["episode_id"] and eid:
                entry["episode_id"] = eid
            if ep_info and not any(e["id"] == eid for e in entry["episodes"]):
                entry["episodes"].append(ep_info)
            if detail and detail not in entry["refs"]:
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
    path = _db().db_path()
    if not os.path.exists(path):
        return []
    try:
        con = sqlite3.connect(
            _db()._readonly_uri(path), uri=True, timeout=10, check_same_thread=False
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
    path = _db().db_path()
    if not os.path.exists(path):
        return []
    try:
        con = sqlite3.connect(
            _db()._readonly_uri(path), uri=True, timeout=10, check_same_thread=False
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
    path = _db().db_path()
    if not os.path.exists(path):
        return []
    try:
        con = sqlite3.connect(
            _db()._readonly_uri(path), uri=True, timeout=10, check_same_thread=False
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


def scoped_asset_ids(
    project_id: str,
    episode_id: str = "",
    *,
    include_public: bool = False,
) -> list[str]:
    """Asset ids for the project/episode-scoped asset browser.

    No ``episode_id`` means the whole project: timeline clips and their
    versions, cuts, the project/episode studio library and the cover.

    With an episode it is that episode's timeline + its own studio library;
    ``include_public`` additionally folds in project-public library assets
    (``studio_assets.episode_id`` empty), matching the "项目公用 / 仅单集"
    placement split in the join-project dialog.
    """

    pid = str(project_id or "").strip()
    eid = str(episode_id or "").strip()
    if not pid:
        return []
    path = _db().db_path()
    if not os.path.exists(path):
        return []
    try:
        con = sqlite3.connect(
            _db()._readonly_uri(path), uri=True, timeout=10, check_same_thread=False
        )
    except sqlite3.Error:
        return []
    try:
        if not eid:
            rows = con.execute(
                """
                WITH refs(asset_id) AS (
                    SELECT s.asset_id FROM shots s
                     WHERE s.project_id = ? AND s.asset_id != ''
                    UNION ALL
                    SELECT sv.asset_id FROM shot_versions sv
                      JOIN shots s ON s.id = sv.shot_id
                     WHERE s.project_id = ? AND sv.asset_id != ''
                    UNION ALL
                    SELECT c.output_asset_id FROM cuts c
                     WHERE c.project_id = ? AND c.output_asset_id != ''
                    UNION ALL
                    SELECT sa.active_asset_id FROM studio_assets sa
                     WHERE sa.project_id = ? AND sa.active_asset_id != ''
                    UNION ALL
                    SELECT sav.asset_id FROM studio_asset_versions sav
                      JOIN studio_assets sa ON sa.id = sav.studio_asset_id
                     WHERE sa.project_id = ? AND sav.asset_id != ''
                    UNION ALL
                    SELECT p.cover_asset_id FROM projects p
                     WHERE p.id = ? AND p.cover_asset_id != ''
                )
                SELECT DISTINCT asset_id FROM refs
                """,
                (pid, pid, pid, pid, pid, pid),
            ).fetchall()
        else:
            public_sql = ""
            # shots / shot_versions / cuts / studio_assets / studio_asset_versions
            params: list[Any] = [
                pid, eid, pid, eid,
                pid, eid, pid, eid,
                pid, eid,
            ]
            if include_public:
                public_sql = """
                    UNION ALL
                    SELECT sa.active_asset_id FROM studio_assets sa
                     WHERE sa.project_id = ?
                       AND (sa.episode_id IS NULL OR sa.episode_id = '')
                       AND sa.active_asset_id != ''
                    UNION ALL
                    SELECT sav.asset_id FROM studio_asset_versions sav
                      JOIN studio_assets sa ON sa.id = sav.studio_asset_id
                     WHERE sa.project_id = ?
                       AND (sa.episode_id IS NULL OR sa.episode_id = '')
                       AND sav.asset_id != ''
                """
                params.extend([pid, pid])
            rows = con.execute(
                f"""
                WITH refs(asset_id) AS (
                    SELECT s.asset_id FROM shots s
                     WHERE s.project_id = ? AND s.episode_id = ? AND s.asset_id != ''
                    UNION ALL
                    SELECT sv.asset_id FROM shot_versions sv
                      JOIN shots s ON s.id = sv.shot_id
                     WHERE s.project_id = ? AND s.episode_id = ? AND sv.asset_id != ''
                    UNION ALL
                    SELECT c.output_asset_id FROM cuts c
                     WHERE c.project_id = ? AND c.episode_id = ? AND c.output_asset_id != ''
                    UNION ALL
                    SELECT sa.active_asset_id FROM studio_assets sa
                     WHERE sa.project_id = ? AND sa.episode_id = ?
                       AND sa.active_asset_id != ''
                    UNION ALL
                    SELECT sav.asset_id FROM studio_asset_versions sav
                      JOIN studio_assets sa ON sa.id = sav.studio_asset_id
                     WHERE sa.project_id = ? AND sa.episode_id = ?
                       AND sav.asset_id != ''
                    {public_sql}
                )
                SELECT DISTINCT asset_id FROM refs
                """,
                tuple(params),
            ).fetchall()
        return _expand_sibling_asset_ids(
            [str(row[0]) for row in rows if row and row[0]]
        )
    except sqlite3.Error:
        return []
    finally:
        con.close()


VERSION_META_KEY = "waxa_version"


def join_asset_versions(asset_ids: list[str], main_id: str = "") -> dict[str, Any]:
    """Write one ``waxa_version`` set over the given assets.

    Mirrors the grid's V shortcut server-side so surfaces that only have asset
    ids (timeline multi-select, future scoped views) get identical grouping:
    existing members of every touched set are folded in, the newest take is
    main unless an explicit main / single-set main survives, and indexes are
    assigned in rowid order.
    """

    ids = list(dict.fromkeys(str(a).strip() for a in (asset_ids or []) if str(a or "").strip()))
    if len(ids) < 2:
        return {"ok": False, "error": "need_two_assets", "updated": 0}
    assets_db = _db()._common().assets_db_path()
    if not assets_db or not os.path.exists(assets_db):
        return {"ok": False, "error": "assets_unavailable", "updated": 0}
    con = sqlite3.connect(assets_db, timeout=30.0)
    con.row_factory = sqlite3.Row
    try:
        ph = ",".join("?" * len(ids))
        rows = con.execute(
            f"SELECT id, user_metadata, rowid AS sort_row FROM assets WHERE id IN ({ph})",
            ids,
        ).fetchall()
        if len(rows) < 2:
            return {"ok": False, "error": "need_two_assets", "updated": 0}

        meta_by_id = {r["id"]: _db()._json_dict(r["user_metadata"]) for r in rows}
        set_ids = {
            str(m.get(VERSION_META_KEY, {}).get("set") or "")
            for m in meta_by_id.values()
            if isinstance(m.get(VERSION_META_KEY), dict)
        }
        set_ids.discard("")

        # Fold in every member of touched existing sets.
        if set_ids:
            sph = ",".join("?" * len(set_ids))
            extra = con.execute(
                """
                SELECT id, user_metadata, rowid AS sort_row FROM assets
                 WHERE json_extract(user_metadata, '$.waxa_version.set') IN ("""
                + sph
                + ")",
                tuple(set_ids),
            ).fetchall()
            for r in extra:
                if r["id"] not in meta_by_id:
                    meta_by_id[r["id"]] = _db()._json_dict(r["user_metadata"])
                    rows.append(r)

        ordered = sorted(rows, key=lambda r: int(r["sort_row"] or 0))
        member_ids = [r["id"] for r in ordered]
        existing_sets = [
            str(meta_by_id[aid].get(VERSION_META_KEY, {}).get("set") or "")
            for aid in member_ids
            if isinstance(meta_by_id[aid].get(VERSION_META_KEY), dict)
        ]
        target_set = next((s for s in existing_sets if s), "") or (
            f"vs-{int(time.time() * 1000):x}"
        )

        requested_main = str(main_id or "").strip()
        keep_main = ""
        if len(set_ids) == 1:
            for aid in member_ids:
                info = meta_by_id[aid].get(VERSION_META_KEY)
                if isinstance(info, dict) and info.get("main"):
                    keep_main = aid
                    break
        if requested_main in meta_by_id:
            keep_main = requested_main
        main_asset = keep_main if keep_main in meta_by_id else member_ids[-1]

        updated = 0
        for index, aid in enumerate(member_ids, start=1):
            meta = meta_by_id[aid]
            meta[VERSION_META_KEY] = {
                "set": target_set,
                "index": index,
                "main": aid == main_asset,
            }
            con.execute(
                "UPDATE assets SET user_metadata = ? WHERE id = ?",
                (json.dumps(meta, ensure_ascii=False), aid),
            )
            updated += 1
        con.commit()
        return {
            "ok": True,
            "set": target_set,
            "main": main_asset,
            "ids": member_ids,
            "updated": updated,
        }
    except sqlite3.Error as error:
        con.rollback()
        _db()._ops_log("join_asset_versions", "failed", error=str(error))
        return {"ok": False, "error": "write_failed", "detail": str(error), "updated": 0}
    finally:
        con.close()
