"""Waxa Studio — Cuts CRUD, directory scan/confirm, filename parsing & audio cues."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from typing import Any
from urllib.parse import quote


def _db() -> Any:
    try:
        from . import studio_db
    except ImportError:  # standalone top-level import
        import studio_db  # type: ignore
    return studio_db


def delete_cut(project_id: str, cut_id: str) -> bool:
    now = _db()._now()
    with _db().connect() as conn:
        cur = conn.execute("DELETE FROM cuts WHERE id = ? AND project_id = ?", (cut_id, project_id))
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
            return True
    return False


def set_cut_active_version(project_id: str, cut_id: str, asset_id: str) -> bool:
    aid = str(asset_id or "").strip()
    if not aid:
        return False
    now = _db()._now()
    with _db().connect() as conn:
        cur = conn.execute(
            "UPDATE cuts SET output_asset_id = ?, updated_at = ? WHERE id = ? AND project_id = ?",
            (aid, now, cut_id, project_id),
        )
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
            return True
    return False


_CUT_FILENAME_RE = re.compile(r"^v(\d+)(?:_(.+?))?$", re.IGNORECASE)
_CUT_PREFIX_VER_RE = re.compile(r"^(.+?)[_\-\s]+v(\d+)(?:[_\-\s]+(.+?))?$", re.IGNORECASE)
_CUT_VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
_CUT_AUDIO_EXTS = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"}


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

    root = os.path.abspath(output_root or _db()._common().output_dir())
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
        _db()._safe_path_segment(proj_title, "Project"),
        _db()._safe_path_segment(ep_folder, "EP01"),
    )
    ep_dirs = _db()._candidate_episode_dirs(projects_root, proj_title, ep_code, ep_title)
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
    with _db().connect() as conn:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM cuts WHERE project_id = ? AND episode_id = ?",
            (project_id, episode_id),
        ).fetchone()[0]
        max_ver = max(max_ver, int(cnt or 0))

    safe_note = _db()._safe_path_segment(note, "") if str(note or "").strip() else ""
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
    with _db().connect() as conn:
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

    resolver = asset_resolver or _db()._find_or_register_asset_id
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


def parse_cut_version_group(filename: str) -> dict[str, Any]:
    """Group ``cut_v1.mp4`` / ``cut_v2.mp4`` / ``v1.mp4`` / arbitrary names by prefix."""
    stem = os.path.splitext(os.path.basename(str(filename or "")))[0].strip()
    if not stem:
        return {"group_key": "cut", "title": "成片", "version": 1, "note": ""}
    m_bare = _CUT_FILENAME_RE.match(stem)
    if m_bare:
        return {
            "group_key": "v",
            "title": "成片",
            "version": max(1, int(m_bare.group(1))),
            "note": str(m_bare.group(2) or "").strip(),
        }
    m_pref = _CUT_PREFIX_VER_RE.match(stem)
    if m_pref:
        prefix = str(m_pref.group(1) or "").strip()
        return {
            "group_key": prefix.lower(),
            "title": prefix,
            "version": max(1, int(m_pref.group(2))),
            "note": str(m_pref.group(3) or "").strip(),
        }
    return {"group_key": stem.lower(), "title": stem, "version": 1, "note": ""}


def scan_episode_cuts_directory(
    project_id: str,
    episode_id: str,
    *,
    output_root: str | None = None,
    asset_resolver: Any | None = None,
) -> dict[str, Any]:
    """List all video/audio files under an episode's Cuts directory, grouping prefixed versions."""
    if not episode_id:
        raise KeyError("episode_not_found")
    canonical_cuts, cuts_dirs, meta = _episode_cuts_dirs(
        project_id, episode_id, output_root=output_root
    )
    with _db().connect() as conn:
        existing_cut_aids = {
            str(r["output_asset_id"])
            for r in conn.execute(
                "SELECT output_asset_id FROM cuts WHERE project_id = ? AND episode_id = ? AND output_asset_id != ''",
                (project_id, episode_id),
            ).fetchall()
        }
        existing_audio_roles: dict[str, str] = {}
        for r in conn.execute(
            "SELECT asset_id, role FROM episode_audio_cues "
            "WHERE project_id = ? AND episode_id = ? AND scope_type = 'episode' AND asset_id != ''",
            (project_id, episode_id),
        ).fetchall():
            existing_audio_roles[str(r["asset_id"])] = str(r["role"] or "bgm")

    def _guess_audio_role(rel_or_name: str) -> str:
        low = rel_or_name.lower()
        if any(k in low for k in ("dialogue", "voice", "dub", "台词", "配音", "旁白")):
            return "dialogue"
        if any(k in low for k in ("sfx", "音效", "effect", "foley")):
            return "sfx"
        if any(k in low for k in ("bgm", "music", "theme", "配乐", "背景音乐", "aria")):
            return "bgm"
        return "bgm"

    resolver = asset_resolver or _db()._find_or_register_asset_id
    seen_files: set[str] = set()
    groups_map: dict[str, dict[str, Any]] = {}
    audio_files: list[dict[str, Any]] = []

    def _local_aid(abs_file: str) -> str:
        import hashlib

        digest = hashlib.sha1(os.path.normcase(abs_file).encode("utf-8")).hexdigest()[:16]
        return f"local_{digest}"

    for cdir in cuts_dirs:
        if not os.path.isdir(cdir):
            continue
        for root_dir, _dirs, names in os.walk(cdir):
            for name in sorted(names):
                full = os.path.join(root_dir, name)
                abs_full = os.path.abspath(full)
                fkey = os.path.normcase(abs_full)
                if fkey in seen_files or not os.path.isfile(full):
                    continue
                ext = os.path.splitext(name)[1].lower()
                is_video = ext in _CUT_VIDEO_EXTS
                is_audio = ext in _CUT_AUDIO_EXTS
                if not is_video and not is_audio:
                    continue
                seen_files.add(fkey)
                aid = str(resolver(abs_full) or "").strip() or _local_aid(abs_full)
                size_bytes = 0
                try:
                    size_bytes = os.path.getsize(full)
                except OSError:
                    pass
                if is_video:
                    parsed = parse_cut_version_group(name)
                    gkey = parsed["group_key"]
                    grp = groups_map.setdefault(
                        gkey,
                        {
                            "group_key": gkey,
                            "title": parsed["title"],
                            "versions": [],
                        },
                    )
                    grp["versions"].append(
                        {
                            "asset_id": aid,
                            "filename": name,
                            "path": abs_full,
                            "version": parsed["version"],
                            "note": parsed["note"],
                            "size_bytes": size_bytes,
                            "thumb_url": f"/waxa/media/thumb?id={quote(aid)}&w=320",
                            "already_cut": aid in existing_cut_aids,
                        }
                    )
                else:
                    stem = os.path.splitext(name)[0].strip()
                    ex_role = existing_audio_roles.get(aid, "")
                    audio_files.append(
                        {
                            "asset_id": aid,
                            "filename": name,
                            "title": stem or name,
                            "path": abs_full,
                            "size_bytes": size_bytes,
                            "url": _db().view_url(abs_full),
                            "suggested_role": ex_role or _guess_audio_role(full),
                            "existing_role": ex_role,
                            "already_bgm": bool(ex_role),
                            "already_audio": bool(ex_role),
                        }
                    )

    video_groups: list[dict[str, Any]] = []
    for grp in groups_map.values():
        grp["versions"].sort(key=lambda v: (v["version"], v["filename"].lower()))
        latest = grp["versions"][-1]
        grp["latest"] = latest
        grp["already_cut"] = any(v["already_cut"] for v in grp["versions"])
        video_groups.append(grp)
    video_groups.sort(key=lambda g: g["title"].lower())
    audio_files.sort(key=lambda a: a["filename"].lower())

    return {
        "ok": True,
        "cuts_dir": canonical_cuts,
        "ep_code": meta["ep_code"],
        "video_groups": video_groups,
        "audio_files": audio_files,
    }


def confirm_scanned_cuts(
    project_id: str,
    episode_id: str,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Confirm scanned Cuts-directory videos as cuts (linking version groups) and audios as episode BGM."""
    if not episode_id:
        raise KeyError("episode_not_found")
    now = _db()._now()
    imported_cuts = 0
    imported_bgm = 0
    path_records: dict[str, str] = {}
    pending_version_groups: list[tuple[list[str], str]] = []
    for item in items or []:
        for k, v in (item.get("paths") or {}).items():
            if str(k).strip() and str(v).strip():
                path_records[str(k).strip()] = str(v).strip()
        if item.get("asset_id") and item.get("path"):
            path_records[str(item["asset_id"]).strip()] = str(item["path"]).strip()

    with _db().connect() as conn:
        ep = conn.execute(
            "SELECT id, code FROM episodes WHERE id = ? AND project_id = ? AND lifecycle != 'archived'",
            (episode_id, project_id),
        ).fetchone()
        if not ep:
            raise KeyError("episode_not_found")
        ep_code = str(ep["code"] or "")
        existing_cut_aids = {
            str(r["output_asset_id"])
            for r in conn.execute(
                "SELECT output_asset_id FROM cuts WHERE project_id = ? AND episode_id = ? AND output_asset_id != ''",
                (project_id, episode_id),
            ).fetchall()
        }
        existing_audio_pairs = {
            (str(r["asset_id"]), str(r["role"] or "bgm"))
            for r in conn.execute(
                "SELECT asset_id, role FROM episode_audio_cues "
                "WHERE project_id = ? AND episode_id = ? AND scope_type = 'episode' AND asset_id != ''",
                (project_id, episode_id),
            ).fetchall()
        }

        for item in items or []:
            role = str(item.get("role") or "").strip().lower()
            if role == "cut":
                raw_aids = [str(a).strip() for a in (item.get("asset_ids") or []) if str(a).strip()]
                main_aid = str(item.get("asset_id") or (raw_aids[-1] if raw_aids else "")).strip()
                if not main_aid:
                    continue
                if main_aid not in raw_aids:
                    raw_aids.append(main_aid)
                if len(raw_aids) >= 2:
                    pending_version_groups.append((raw_aids, main_aid))
                if any(a in existing_cut_aids for a in raw_aids):
                    continue
                raw_title = str(item.get("title") or "成片").strip()[:80]
                ver_suffix = f" v{len(raw_aids)}" if len(raw_aids) >= 2 else ""
                cut_title = f"{ep_code} · {raw_title}{ver_suffix}" if ep_code else f"{raw_title}{ver_suffix}"
                ver_entries = item.get("versions") if isinstance(item.get("versions"), list) else None
                if not ver_entries:
                    ver_entries = [
                        {"asset_id": aid_v, "version": i_v, "label": f"v{i_v}"}
                        for i_v, aid_v in enumerate(raw_aids, 1)
                    ]
                created_cut = _insert_cut_in_tx(
                    conn, project_id, episode_id, cut_title, main_aid, 0.0, now,
                )
                conn.execute(
                    "UPDATE cuts SET versions_json = ? WHERE id = ?",
                    (json.dumps(ver_entries, ensure_ascii=False), created_cut["id"]),
                )
                existing_cut_aids.update(raw_aids)
                imported_cuts += 1
            elif role in ("bgm", "dialogue", "sfx"):
                aid = str(item.get("asset_id") or "").strip()
                if not aid or (aid, role) in existing_audio_pairs:
                    continue
                title = str(item.get("title") or role.upper()).strip()[:120]
                cid = _db()._new_id("ac")
                conn.execute(
                    "INSERT INTO episode_audio_cues "
                    "(id, project_id, episode_id, scope_type, scope_key, role, studio_asset_id, asset_id, title, volume, notes, created_at) "
                    "VALUES (?, ?, ?, 'episode', ?, ?, '', ?, ?, 1.0, '', ?)",
                    (cid, project_id, episode_id, episode_id, role, aid, title, now),
                )
                existing_audio_pairs.add((aid, role))
                imported_bgm += 1

    if path_records:
        _db()._record_asset_paths(path_records)
    for version_ids, main_aid in pending_version_groups:
        try:
            _db()._sync_library_version_group(version_ids, main_asset_id=main_aid)
        except Exception:  # noqa: BLE001
            pass

    return {
        "ok": True,
        "imported_cuts": imported_cuts,
        "imported_bgm": imported_bgm,
        "imported_audio": imported_bgm,
    }



# ------------------------------------------------------------------ node integration helpers






def _insert_cut_in_tx(
    conn: sqlite3.Connection, project_id: str, episode_id: str | None, title: str,
    asset_id: str, duration_sec: float, now: str,
) -> dict[str, Any]:
    cid = _db()._new_id("cut")
    conn.execute(
        """INSERT INTO cuts (id, project_id, episode_id, title, stage, output_asset_id, duration_sec, notes, created_at, updated_at)
               VALUES (?, ?, ?, ?, 'editing', ?, ?, '', ?, ?)""",
        (cid, project_id, episode_id, title[:120], asset_id, duration_sec, now, now),
    )
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return {"id": cid, "title": title, "output_asset_id": asset_id, "duration_sec": duration_sec}


def record_cut(project_id: str, episode_id: str | None, title: str, asset_id: str, duration_sec: float) -> dict[str, Any]:
    now = _db()._now()
    with _db().connect() as conn:
        result = _insert_cut_in_tx(conn, project_id, episode_id, title, asset_id, duration_sec, now)
    _db()._persist_asset_ids([asset_id])
    return result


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

    now = _db()._now()
    cid = _db()._new_id("ac")
    with _db().connect() as conn:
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

    _db()._persist_asset_ids([asset_id])
    media = _db().resolve_media_map([asset_id]).get(asset_id) if asset_id else None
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
    with _db().connect() as conn:
        cur = conn.execute(
            "DELETE FROM episode_audio_cues WHERE id = ? AND project_id = ?",
            (cue_id, project_id),
        )
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (_db()._now(), project_id))
            return True
    return False
