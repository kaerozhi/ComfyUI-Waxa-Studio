"""Waxa Studio — Episode Directory Sync, Reconcile & Filename Normalization."""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import time
import uuid
from typing import Any


def _db() -> Any:
    try:
        from . import studio_db
    except ImportError:  # standalone top-level import
        import studio_db  # type: ignore
    return studio_db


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
    db_path = _db()._common().assets_db_path()
    if os.path.exists(db_path):
        try:
            con = _db()._common().open_assets_ro(db_path)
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
            _db()._common().strip_upload_tag(asset_id)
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
        _db()._safe_path_segment(project_title, "Project"),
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
            _db()._safe_path_segment(ep_folder, "EP01"),
            _db()._safe_path_segment(ep_title, ""),
            _db()._safe_path_segment(ep_code, ""),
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
    with _db().connect() as conn:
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

    root = os.path.abspath(output_root or _db()._common().output_dir())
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
        target = _db().resolve_node_save_target(
            project_id,
            episode_choice=episode_id,
            act=str(parsed["act_num"]),
            scene=str(parsed["scene_num"]),
            clip=str(parsed["clip_num"]),
            clip_mode="update",
            title=parsed["title"],
        )
        _db().attach_node_saved_asset(target, asset_id)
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
        retargeted, _retarget_error = _retarget_content(old_path, new_path)
    except Exception:  # noqa: BLE001
        retargeted = False
    if retargeted:
        return True
    try:
        db_path_str = _db()._common().assets_db_path()
        if not db_path_str or not os.path.exists(db_path_str):
            return False
        con = sqlite3.connect(db_path_str, timeout=30.0)
        try:
            old_abs = os.path.abspath(old_path)
            new_abs = os.path.abspath(new_path)
            new_name = os.path.basename(new_abs)
            cids_rows = con.execute(
                "SELECT id, is_missing FROM asset_contents WHERE lower(path) = ? "
                "ORDER BY is_missing ASC",
                (old_abs.lower(),),
            ).fetchall()
            cids = [r[0] for r in cids_rows]
            own_cid = None
            if asset_id:
                arow = con.execute("SELECT content_id FROM assets WHERE id = ?", (asset_id,)).fetchone()
                if arow and arow[0]:
                    own_cid = arow[0]
                    if own_cid not in cids:
                        cids.append(own_cid)
            if not cids and not asset_id:
                return False

            existing = con.execute(
                "SELECT id FROM asset_contents WHERE lower(path) = ? LIMIT 1",
                (new_abs.lower(),),
            ).fetchone()
            if existing:
                target_cid = existing[0]
            else:
                if not cids:
                    return False
                # Pick a single live/primary content_id so updating is_missing = 0
                # never collides on uq_asset_contents_path_live when duplicate
                # historical rows share lower(old_abs).
                live_cids = [r[0] for r in cids_rows if int(r[1] or 0) == 0]
                target_cid = live_cids[0] if live_cids else (own_cid or cids[0])
                con.execute(
                    "UPDATE asset_contents SET path = ?, is_missing = 0 WHERE id = ?",
                    (new_abs, target_cid),
                )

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
            affected_aids = [
                str(r[0])
                for r in con.execute("SELECT id FROM assets WHERE content_id = ?", (target_cid,)).fetchall()
            ]
            con.commit()
            flags_path = os.path.join(os.path.dirname(db_path_str), "waxa_asset_flags.db")
            if affected_aids and os.path.exists(flags_path):
                try:
                    fcon = sqlite3.connect(flags_path, timeout=10.0)
                    try:
                        aph = ",".join("?" * len(affected_aids))
                        fcon.execute(
                            f"UPDATE waxa_asset_mv SET path = ?, path_key = ?, name = ?, name_lower = ?, is_missing = 0 "
                            f"WHERE asset_id IN ({aph})",
                            [new_abs, new_abs.replace("\\", "/").lower(), new_name, new_name.lower(), *affected_aids],
                        )
                        fcon.commit()
                    finally:
                        fcon.close()
                except sqlite3.Error:
                    pass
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
    return _ops_module().operation_log_path(_db().db_path())


def _log_operation(
    operation_id: str,
    action: str,
    phase: str,
    **details: Any,
) -> None:
    _ops_module().try_log_event(
        _db().db_path(),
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

    now = _db()._now()
    sid = _db()._new_id("shot")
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
        vid = _db()._new_id("sv")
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

    act = _db()._norm_act_label(str(item.get("act_num") or "1"))
    scene = _db()._norm_scene_label(str(item.get("scene_num") or "1"))
    clip_num = max(1, int(item.get("clip_num") or 1))
    title = str(item.get("title") or "").strip()[:120] or f"Clip {clip_num}"
    now = _db()._now()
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
        vid = _db()._new_id("sv")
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
    target_num = _db()._parse_scene_num(scene) or 1
    max_scene = max(
        (_db()._parse_scene_num(str(row.get("scene") or "SCN 1")) or 1 for row in target_act_rows),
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
        target_act_num = _db()._parse_act_num(act) or 1
        candidates = []
        for row in rows:
            row_act = str(row.get("act") or "第一幕")
            row_scene_num = _db()._parse_scene_num(str(row.get("scene") or "SCN 1")) or 1
            row_act_num = _db()._parse_act_num(row_act) or 1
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
        assets_db = _db()._common().assets_db_path()
        if not assets_db or not os.path.exists(assets_db):
            return False
        con = _db()._common().open_assets_ro(assets_db, timeout=10)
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
    with _db().connect() as conn:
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

    root = os.path.abspath(output_root or _db()._common().output_dir())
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
        _db()._safe_path_segment(proj_title, "Project"),
        _db()._safe_path_segment(ep_folder, "EP01"),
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
    media_map = _db().resolve_media_map(all_shot_aids)
    root_prefix = os.path.normcase(root.rstrip("\\/") + os.sep)
    target_norm = os.path.normcase(os.path.abspath(target_dir))

    to_migrate: list[dict[str, Any]] = []
    shared_skips: list[dict[str, Any]] = []
    already_organized = 0

    scene_counters: dict[tuple[str, str], int] = {}
    seen_migrate_aids: set[str] = set()
    with _db().connect() as conn:
        for s in active_shots:
            act_label = str(s["act"] or "第一幕")
            scene_label = str(s["scene"] or "SCN 1")
            key = (act_label, scene_label)
            scene_counters[key] = scene_counters.get(key, 0) + 1
            clip_num = scene_counters[key]
            act_num = _db()._parse_act_num(act_label) or 1
            scene_num = _db()._parse_scene_num(scene_label) or 1
            raw_title = str(s["title"] or "").strip()
            safe_title = (
                _db()._safe_path_segment(raw_title, "")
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
        with _db().connect() as tx:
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
                            now = _db()._now()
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
            _db()._sync_library_version_group(version_ids, main_asset_id=main_aid)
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

    with _db().connect() as conn:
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

    root = os.path.abspath(output_root or _db()._common().output_dir())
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
        _db()._safe_path_segment(proj_title, "Project"),
        _db()._safe_path_segment(ep_folder, "EP01"),
    )
    dirs = _candidate_episode_dirs(projects_root, proj_title, ep_code, ep_title)
    target_dir = dirs[0] if dirs else canonical_dir
    ep_dir_norms = {os.path.normcase(os.path.abspath(d)) for d in [target_dir, *dirs]}
    root_prefix = os.path.normcase(root.rstrip("\\/") + os.sep)
    target_norm = os.path.normcase(os.path.abspath(target_dir))

    media_map = _db().resolve_media_map(all_aids)
    active_shots = [dict(s) for s in all_ep_shots if s["lifecycle"] != "archived"]
    archived_shots = [dict(s) for s in all_ep_shots if s["lifecycle"] == "archived"]

    active_aids: set[str] = set()
    to_rename: list[dict[str, Any]] = []
    to_archive_rename: list[dict[str, Any]] = []
    shared_skips: list[dict[str, Any]] = []
    already_normalized = 0
    seen_aids: set[str] = set()
    scene_counters: dict[tuple[str, str], int] = {}

    with _db().connect() as conn:
        for s in active_shots:
            act_label = str(s["act"] or "第一幕")
            scene_label = str(s["scene"] or "SCN 1")
            key = (act_label, scene_label)
            scene_counters[key] = scene_counters.get(key, 0) + 1
            clip_num = scene_counters[key]
            act_num = _db()._parse_act_num(act_label) or 1
            scene_num = _db()._parse_scene_num(scene_label) or 1
            raw_title = str(s["title"] or "").strip()
            safe_title = (
                _db()._safe_path_segment(raw_title, "")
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
        with _db().connect() as tx:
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

