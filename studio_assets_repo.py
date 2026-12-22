"""Waxa Studio — Studio Assets Repository (Character / Scene / Prop / Audio)."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from typing import Any


def _db() -> Any:
    try:
        from . import studio_db
    except ImportError:  # standalone top-level import
        import studio_db  # type: ignore
    return studio_db


# ------------------------------------------------------------------ studio assets (character / scene / prop)


def create_studio_asset(project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    now = _db()._now()
    aid = _db()._new_id("sa")
    kind = _db()._normalize_studio_asset_type(payload.get("type"), default="character")
    name = str(payload.get("name") or "未命名设定").strip()[:120]
    summary = str(payload.get("summary") or "").strip()[:500]
    prompt = str(payload.get("appearance_prompt") or "").strip()[:2000]
    active_asset_id = str(payload.get("active_asset_id") or "").strip()
    parent_id = str(payload.get("parent_id") or "").strip()
    episode_id = str(payload.get("episode_id") or "").strip()
    state_label = str(payload.get("state_label") or "默认").strip()[:40] or "默认"
    version_asset_ids: list[str] = []
    if active_asset_id:
        # Adding a grouped library asset brings its whole version set along;
        # otherwise the project asset would silently lose every other take.
        version_asset_ids = _db()._library_version_asset_ids(active_asset_id)
        if active_asset_id not in version_asset_ids:
            version_asset_ids.insert(0, active_asset_id)
    with _db().connect() as conn:
        if not _db()._project_exists(conn, project_id):
            raise KeyError("project_not_found")
        if parent_id:
            row = conn.execute(
                "SELECT 1 FROM studio_assets WHERE id = ? AND project_id = ?",
                (parent_id, project_id),
            ).fetchone()
            if not row:
                raise KeyError("studio_asset_not_found")
        if episode_id:
            if not _db()._episode_exists(conn, project_id, episode_id):
                raise KeyError("episode_not_found")
        conn.execute(
            """INSERT INTO studio_assets
               (id, project_id, type, name, summary, appearance_prompt, active_asset_id, parent_id, episode_id, lifecycle, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)""",
            (aid, project_id, kind, name, summary, prompt, active_asset_id, parent_id, episode_id, now, now),
        )
        for version_idx, version_asset_id in enumerate(version_asset_ids, start=1):
            avid = _db()._new_id("sav")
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
    _db()._persist_asset_ids(version_asset_ids)
    return {"id": aid, "type": kind, "name": name, "active_asset_id": active_asset_id, "episode_id": episode_id}


def add_studio_asset_version(
    studio_asset_id: str, asset_id: str, *, state_label: str = "默认", notes: str = ""
) -> dict[str, Any]:
    now = _db()._now()
    avid = _db()._new_id("sav")
    with _db().connect() as conn:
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
    _db()._persist_asset_ids([asset_id])
    return {"id": avid, "version": ver, "asset_id": asset_id}


def delete_studio_asset(project_id: str, studio_asset_id: str) -> bool:
    now = _db()._now()
    with _db().connect() as conn:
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


def _validate_transfer_target(
    conn: sqlite3.Connection, target_project_id: str, target_episode_id: str
) -> tuple[str, str]:
    t_pid = str(target_project_id or "").strip()
    t_eid = str(target_episode_id or "").strip()
    if not t_pid:
        raise ValueError("target_project_id_required")
    p_row = conn.execute("SELECT id FROM projects WHERE id = ?", (t_pid,)).fetchone()
    if not p_row:
        raise ValueError("target_project_not_found")
    if t_eid:
        e_row = conn.execute(
            "SELECT id FROM episodes WHERE id = ? AND project_id = ?", (t_eid, t_pid)
        ).fetchone()
        if not e_row:
            raise ValueError("target_episode_not_found")
    return t_pid, t_eid


def move_studio_asset(
    source_project_id: str,
    studio_asset_id: str,
    target_project_id: str,
    target_episode_id: str = "",
) -> dict[str, Any]:
    """Move a studio asset (and its child assets / versions / recipes) to another project or episode."""
    now = _db()._now()
    with _db().connect() as conn:
        t_pid, t_eid = _validate_transfer_target(conn, target_project_id, target_episode_id)
        src = conn.execute(
            "SELECT * FROM studio_assets WHERE id = ? AND project_id = ?",
            (studio_asset_id, source_project_id),
        ).fetchone()
        if not src:
            raise KeyError("studio_asset_not_found")
        if t_pid != source_project_id or t_eid != str(src["episode_id"] or ""):
            conn.execute(
                "UPDATE studio_assets SET default_child_id = '', updated_at = ? "
                "WHERE project_id = ? AND default_child_id = ?",
                (now, source_project_id, studio_asset_id),
            )
        conn.execute(
            "UPDATE studio_assets SET project_id = ?, episode_id = ?, parent_id = '', updated_at = ? "
            "WHERE id = ? AND project_id = ?",
            (t_pid, t_eid, now, studio_asset_id, source_project_id),
        )
        conn.execute(
            "UPDATE studio_assets SET project_id = ?, episode_id = ?, updated_at = ? "
            "WHERE parent_id = ? AND project_id = ?",
            (t_pid, t_eid, now, studio_asset_id, source_project_id),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, source_project_id))
        if t_pid != source_project_id:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, t_pid))
    return {"id": studio_asset_id, "project_id": t_pid, "episode_id": t_eid}


def _clone_single_studio_asset(
    conn: sqlite3.Connection,
    src: sqlite3.Row,
    *,
    target_project_id: str,
    target_episode_id: str,
    parent_id: str,
    now: str,
) -> str:
    new_id = _db()._new_id("sa")
    conn.execute(
        """INSERT INTO studio_assets
           (id, project_id, type, name, summary, appearance_prompt, active_asset_id, parent_id, episode_id, default_child_id, lifecycle, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', 'active', ?, ?)""",
        (
            new_id,
            target_project_id,
            src["type"],
            src["name"],
            src["summary"],
            src["appearance_prompt"],
            src["active_asset_id"],
            parent_id,
            target_episode_id,
            now,
            now,
        ),
    )
    vers = conn.execute(
        "SELECT * FROM studio_asset_versions WHERE studio_asset_id = ? ORDER BY created_at ASC",
        (src["id"],),
    ).fetchall()
    for v in vers:
        conn.execute(
            "INSERT INTO studio_asset_versions (id, studio_asset_id, state_label, version, asset_id, notes, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (_db()._new_id("sav"), new_id, v["state_label"], v["version"], v["asset_id"], v["notes"], now),
        )
    recipes = conn.execute(
        "SELECT * FROM studio_asset_lora_recipes WHERE studio_asset_id = ?",
        (src["id"],),
    ).fetchall()
    for rec in recipes:
        conn.execute(
            "INSERT INTO studio_asset_lora_recipes (id, studio_asset_id, base_model, loras_json, trigger_words, notes, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (_db()._new_id("lrec"), new_id, rec["base_model"], rec["loras_json"], rec["trigger_words"], rec["notes"], now),
        )
    return new_id


def copy_studio_asset(
    source_project_id: str,
    studio_asset_id: str,
    target_project_id: str,
    target_episode_id: str = "",
) -> dict[str, Any]:
    """Duplicate a studio asset (including versions, child assets, and LoRA recipes) into another project or episode."""
    now = _db()._now()
    with _db().connect() as conn:
        t_pid, t_eid = _validate_transfer_target(conn, target_project_id, target_episode_id)
        src = conn.execute(
            "SELECT * FROM studio_assets WHERE id = ? AND project_id = ?",
            (studio_asset_id, source_project_id),
        ).fetchone()
        if not src:
            raise KeyError("studio_asset_not_found")
        new_id = _clone_single_studio_asset(
            conn,
            src,
            target_project_id=t_pid,
            target_episode_id=t_eid,
            parent_id="",
            now=now,
        )
        children = conn.execute(
            "SELECT * FROM studio_assets WHERE parent_id = ? AND project_id = ?",
            (studio_asset_id, source_project_id),
        ).fetchall()
        old_default = str(src["default_child_id"] or "").strip() if "default_child_id" in src.keys() else ""
        new_default = ""
        for ch in children:
            new_ch_id = _clone_single_studio_asset(
                conn,
                ch,
                target_project_id=t_pid,
                target_episode_id=t_eid,
                parent_id=new_id,
                now=now,
            )
            if old_default and str(ch["id"]) == old_default:
                new_default = new_ch_id
        if new_default:
            conn.execute(
                "UPDATE studio_assets SET default_child_id = ? WHERE id = ?",
                (new_default, new_id),
            )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, t_pid))
    return {"id": new_id, "project_id": t_pid, "episode_id": t_eid}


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
    now = _db()._now()
    with _db().connect() as conn:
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
    now = _db()._now()
    with _db().connect() as conn:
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
    now = _db()._now()
    with _db().connect() as conn:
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
    with _db().connect() as conn:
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
        with _db().connect() as conn:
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
                covers = _db()._json_dict(row[0] if row else "{}")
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
        refs.update(_db().asset_ids_in_other_projects(exclude_project_id=pid))
    except Exception:  # noqa: BLE001 - best-effort safety check
        pass
    refs.discard("")
    if not refs:
        return []
    return _db()._expand_sibling_asset_ids(sorted(refs))


def update_studio_asset(project_id: str, studio_asset_id: str, payload: dict[str, Any]) -> bool:
    """Update a project asset's metadata, category, or active version."""
    now = _db()._now()
    with _db().connect() as conn:
        row = conn.execute(
            "SELECT * FROM studio_assets WHERE id = ? AND project_id = ?",
            (studio_asset_id, project_id),
        ).fetchone()
        if not row:
            return False
        kind = (
            _db()._normalize_studio_asset_type(payload["type"], default="character")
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
    now = _db()._now()
    with _db().connect() as conn:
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
            key=lambda r: (str(r["created_at"] or ""), _db()._version_sort_num(r["version"])),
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
    now = _db()._now()
    with _db().connect() as conn:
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
                        _db()._new_id("sav"),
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


def list_studio_asset_choices(
    project_choice: str, *, audio_only: bool = False, episode_id: str = ""
) -> list[str]:
    """Formatted project asset choices for WaxaLoadProjectAsset / WaxaLoadProjectAudio node dropdowns."""
    choices = ["<none>"]
    project_id = _db().parse_project_choice(project_choice)
    if not project_id:
        return choices
    ep_filter = "AND (episode_id = '' OR episode_id = ?)" if episode_id else "AND episode_id = ''"
    ep_params: tuple[Any, ...] = (episode_id,) if episode_id else ()
    try:
        with _db().connect() as conn:
            if audio_only:
                ph = ",".join("?" * len(_AUDIO_ASSET_TYPES))
                rows = conn.execute(
                    f"SELECT id, type, name FROM studio_assets WHERE project_id = ? AND lifecycle != 'archived' "
                    f"{ep_filter} AND type IN ({ph}) ORDER BY type ASC, created_at ASC",
                    (project_id, *ep_params, *_AUDIO_ASSET_TYPES),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT id, type, name FROM studio_assets WHERE project_id = ? AND lifecycle != 'archived' "
                    f"{ep_filter} ORDER BY type ASC, created_at ASC",
                    (project_id, *ep_params),
                ).fetchall()
        for r in rows:
            t = _db()._normalize_studio_asset_type(r["type"], default="style_ref")
            t_lbl = _STUDIO_TYPE_LABELS.get(t, t or "资产")
            choices.append(f"{t_lbl} · {r['name']} [{r['id']}]")
    except Exception:  # noqa: BLE001
        pass
    return choices


def list_studio_audio_choices(project_choice: str, *, episode_id: str = "") -> list[str]:
    """Formatted audio asset choices for WaxaLoadProjectAudio node dropdowns."""
    return list_studio_asset_choices(
        project_choice, audio_only=True, episode_id=episode_id
    )


ALL_ASSETS_CHOICE = "无项目（全部资产）"


def _is_all_assets_choice(project_choice: str) -> bool:
    return str(project_choice or "").strip() in {ALL_ASSETS_CHOICE, "__none__", "__all__"}


def _query_global_assets_structured(
    *, media_kind: str = "all", search: str = "", category: str = "", limit: int = 80
) -> list[dict[str, Any]]:
    """Query global ComfyUI assets for the '无项目（全部资产）' load-node scope."""
    try:
        try:
            from . import assets_query_read
        except ImportError:
            import assets_query_read  # type: ignore

        mk = str(media_kind or "all").strip().lower()
        q_params: dict[str, str] = {
            "sort": "newest",
            "limit": str(max(1, min(int(limit or 80), 200))),
        }
        if mk in ("image", "video", "audio"):
            q_params["type"] = mk
        if search:
            q_params["q"] = search
        if category:
            q_params["category"] = category
        data = assets_query_read._query_sync(q_params)
        items = data.get("assets") or data.get("items") or []
    except Exception:  # noqa: BLE001
        return []

    out: list[dict[str, Any]] = []
    for it in items:
        aid = str(it.get("id") or "").strip()
        if not aid:
            continue
        raw_cat = str(it.get("category") or "").strip()
        t = _db()._normalize_studio_asset_type(raw_cat, default="style_ref") if raw_cat else "style_ref"
        kind = str(it.get("kind") or "image").lower()
        preview_url = str(it.get("preview_url") or it.get("url") or "")
        out.append({
            "id": aid,
            "type": t,
            "type_label": _STUDIO_TYPE_LABELS.get(t, "资产库"),
            "name": str(it.get("title") or it.get("name") or aid),
            "active_asset_id": aid,
            "episode_id": "",
            "media": {
                "asset_id": aid,
                "kind": kind,
                "url": preview_url,
                "thumb_url": str(it.get("thumb_url") or preview_url),
                "name": str(it.get("name") or ""),
            },
        })
    return out


def list_studio_assets_structured(
    project_choice: str,
    *,
    media_kind: str = "all",
    episode_id: str = "",
    search: str = "",
    category: str = "",
    limit: int = 80,
) -> list[dict[str, Any]]:
    """Return structured studio assets with resolved media metadata for ComfyUI Load node panels."""
    if _is_all_assets_choice(project_choice):
        return _query_global_assets_structured(
            media_kind=media_kind, search=search, category=category, limit=limit
        )
    project_id = _db().parse_project_choice(project_choice)
    if not project_id:
        return []
    ep_filter = "AND (episode_id = '' OR episode_id = ?)" if episode_id else "AND episode_id = ''"
    ep_params: tuple[Any, ...] = (episode_id,) if episode_id else ()
    try:
        with _db().connect() as conn:
            rows = conn.execute(
                f"SELECT id, type, name, active_asset_id, episode_id FROM studio_assets "
                f"WHERE project_id = ? AND lifecycle != 'archived' {ep_filter} ORDER BY type ASC, created_at ASC",
                (project_id, *ep_params),
            ).fetchall()
    except Exception:  # noqa: BLE001
        return []
    aids = [str(r["active_asset_id"]) for r in rows if r["active_asset_id"]]
    media_map = _db().resolve_media_map(aids) if aids else {}
    out: list[dict[str, Any]] = []
    mk = str(media_kind or "all").strip().lower()
    for r in rows:
        t = _db()._normalize_studio_asset_type(r["type"], default="style_ref")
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
            "episode_id": str(r["episode_id"] or ""),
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
        project_id = _db().parse_project_choice(project_choice)
        with _db().connect() as conn:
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
        media = _db().resolve_media_map([text]).get(text, {})
        if media and media.get("path"):
            return {
                "studio_asset_id": "",
                "project_id": "",
                "type": str(media.get("category") or "style_ref"),
                "name": str(media.get("name") or text),
                "asset_id": text,
                "media": media,
            }
        return {}
    with _db().connect() as conn:
        row = conn.execute("SELECT * FROM studio_assets WHERE id = ?", (sa_id,)).fetchone()
    if not row:
        return {}
    aid = str(row["active_asset_id"] or "").strip()
    media = _db().resolve_media_map([aid]).get(aid, {}) if aid else {}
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
        with _db().connect() as conn:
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
        media_map = _db().resolve_media_map(list(aid_to_sa.keys()))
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

