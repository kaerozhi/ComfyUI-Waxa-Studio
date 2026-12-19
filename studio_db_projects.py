"""Waxa Studio — Project / Episode CRUD, choices & node save-target resolution."""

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


def list_projects(include_archived: bool = False) -> list[dict[str, Any]]:
    lifecycle_clause = "" if include_archived else "WHERE p.lifecycle != 'archived'"
    ep_active = "" if include_archived else " AND e.lifecycle != 'archived'"
    shot_active = "" if include_archived else " AND s.lifecycle != 'archived'"
    asset_active = "" if include_archived else " AND a.lifecycle != 'archived'"
    with _db().connect() as conn:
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
    media = _db().resolve_media_map(cover_ids)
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
            "tags": _db()._json_list(r["tags_json"]),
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

    pq = _db()._projects_query()
    with _db().connect() as conn:
        return pq.get_project_summary(conn, project_id)


def _create_project_in_tx(conn: sqlite3.Connection, payload: dict[str, Any], now: str) -> dict[str, Any]:
    pid = _db()._new_id("proj")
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
    conn.execute(
        """INSERT INTO projects
           (id, title, slug, category, genre, style, description, tags_json, cover_asset_id, aspect_ratio, lifecycle, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)""",
        (pid, title, _db()._slugify(title), category, genre, style, description, json.dumps(tags, ensure_ascii=False), cover_id, aspect, now, now),
    )
    ep_id = _db()._new_id("ep")
    conn.execute(
        """INSERT INTO episodes
           (id, project_id, code, kind, sort_order, title, synopsis, lifecycle, created_at, updated_at)
           VALUES (?, ?, 'EP01', 'episode', 1, ?, '', 'active', ?, ?)""",
        (ep_id, pid, first_episode_title, now, now),
    )
    return {"id": pid, "title": title, "cover_asset_id": cover_id}


def create_project(payload: dict[str, Any]) -> dict[str, Any]:
    now = _db()._now()
    with _db().connect() as conn:
        proj = _create_project_in_tx(conn, payload, now)
    if proj["cover_asset_id"]:
        _db()._persist_asset_ids([proj["cover_asset_id"]])
    return get_project_full(proj["id"]) or proj


def update_project(project_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    now = _db()._now()
    with _db().connect() as conn:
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
            (title or "未命名项目", _db()._slugify(title or "未命名项目"), category, genre, style, description, tags_json, cover_id, aspect, lifecycle, now, project_id),
        )
    if cover_id:
        _db()._persist_asset_ids([cover_id])
    return get_project_full(project_id)


def delete_project(project_id: str) -> bool:
    with _db().connect() as conn:
        cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        return cur.rowcount > 0


def get_project_full(
    project_id: str, include_archived: bool = False, episode_id: str = ""
) -> dict[str, Any] | None:
    with _db().connect() as conn:
        proj = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            return None
        revision = _db()._projects_query().project_revision(conn, project_id)
        signature = _db()._projects_query().project_signature(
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
                        _db()._version_sort_num(row.get("version")),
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
        cdict = _db()._json_dict(e["covers_json"] if "covers_json" in e.keys() else "{}")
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
    cut_versions_raw: dict[str, list[dict[str, Any]]] = {}
    for c in cuts:
        if c["output_asset_id"]:
            all_media_ids.append(c["output_asset_id"])
        raw_vjson = c["versions_json"] if "versions_json" in c.keys() else "[]"
        vlist = _db()._json_list(raw_vjson)
        norm_vlist: list[dict[str, Any]] = []
        for idx_v, v in enumerate(vlist, 1):
            if not isinstance(v, dict):
                continue
            vaid = str(v.get("asset_id") or "").strip()
            if not vaid:
                continue
            all_media_ids.append(vaid)
            norm_vlist.append({
                "asset_id": vaid,
                "version": int(v.get("version") or idx_v),
                "label": str(v.get("label") or f"v{int(v.get('version') or idx_v)}"),
                "filename": str(v.get("filename") or ""),
            })
        if not norm_vlist and c["output_asset_id"]:
            norm_vlist.append({"asset_id": str(c["output_asset_id"]), "version": 1, "label": "v1", "filename": ""})
        cut_versions_raw[str(c["id"])] = norm_vlist
    for cue in audio_cues:
        aid = str(cue["asset_id"] or "") or sa_active_by_id.get(str(cue["studio_asset_id"] or ""), "")
        if aid:
            all_media_ids.append(aid)
    for sl_list in doc_slots_by_doc.values():
        for sl in sl_list:
            if sl.get("asset_id"):
                all_media_ids.append(str(sl["asset_id"]))

    media = _db().resolve_media_map(all_media_ids)
    shot_aids = [s["asset_id"] for s in shots if s["asset_id"]]
    studio_lib_ids: list[str] = []
    for a in assets:
        if a["active_asset_id"]:
            studio_lib_ids.append(str(a["active_asset_id"]))
        for av in av_by_asset.get(a["id"], []):
            if av.get("asset_id"):
                studio_lib_ids.append(str(av["asset_id"]))
    lib_versions = _db().resolve_library_versions(shot_aids + studio_lib_ids)
    shot_attrs = _db().get_asset_attrs_map(shot_aids)

    return {
        "id": proj["id"],
        "title": proj["title"],
        "slug": proj["slug"],
        "category": proj["category"],
        "genre": proj["genre"],
        "style": proj["style"],
        "description": proj["description"],
        "tags": _db()._json_list(proj["tags_json"]),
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
                "acts": _db()._json_dict(e["acts_json"]),
                "timeline": _db()._json_dict(e["timeline_json"]),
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
                "finalized": bool(s["finalized"]) if "finalized" in s.keys() else False,
                "prompt": s["prompt"] or shot_attrs.get(s["asset_id"] or "", {}).get("description", ""),
                "description": shot_attrs.get(s["asset_id"] or "", {}).get("description", "") or s["prompt"] or "",
                "feedback": str(s["feedback"] or "") if "feedback" in s.keys() else "",
                "tags": shot_attrs.get(s["asset_id"] or "", {}).get("tags", []),
                "dialogue_sfx": s["dialogue_sfx"],
                "active_version_id": s["active_version_id"],
                "asset_id": s["asset_id"],
                "long_take_group_id": str(s["long_take_group_id"] or "") if "long_take_group_id" in s.keys() else "",
                "splice_overlap_frames": int(s["splice_overlap_frames"] or 1) if "splice_overlap_frames" in s.keys() else 1,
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
                "episode_id": (a["episode_id"] if "episode_id" in a.keys() else "") or "",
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
                "versions": [
                    {**v, "media": media.get(v["asset_id"])}
                    for v in cut_versions_raw.get(str(c["id"]), [])
                ],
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
                "tags": _db()._json_list(d["tags_json"]),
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
                        "ref_asset_ids": _db()._json_list(sl["ref_asset_ids_json"]),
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


def create_episode(project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    now = _db()._now()
    eid = _db()._new_id("ep")
    with _db().connect() as conn:
        if not _db()._project_exists(conn, project_id):
            raise KeyError("project_not_found")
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
    now = _db()._now()
    with _db().connect() as conn:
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
    now = _db()._now()
    with _db().connect() as conn:
        row = conn.execute(
            "SELECT * FROM episodes WHERE id = ? AND project_id = ?",
            (episode_id, project_id),
        ).fetchone()
        if not row:
            return False
        pub_title = str(payload["publish_title"]).strip()[:200] if "publish_title" in payload else (row["publish_title"] if "publish_title" in row.keys() else "")
        pub_desc = str(payload["publish_desc"]).strip()[:4000] if "publish_desc" in payload else (row["publish_desc"] if "publish_desc" in row.keys() else "")
        pub_tags = str(payload["publish_tags"]).strip()[:500] if "publish_tags" in payload else (row["publish_tags"] if "publish_tags" in row.keys() else "")
        covers = _db()._json_dict(row["covers_json"] if "covers_json" in row.keys() else "{}")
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
    now = _db()._now()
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

    with _db().connect() as conn:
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
        pub_id = _db()._new_id("pub")
        conn.execute(
            """INSERT INTO episode_publications
               (id, project_id, episode_id, platform, url, views, likes, favorites, comments, notes, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (pub_id, project_id, episode_id, platform, url, views, likes, favorites, comments, notes, now, now),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return {"id": pub_id, "platform": platform, "updated_at": now}


def delete_episode_publication(project_id: str, episode_id: str, publication_id: str) -> bool:
    now = _db()._now()
    with _db().connect() as conn:
        cur = conn.execute(
            "DELETE FROM episode_publications WHERE id = ? AND project_id = ? AND episode_id = ?",
            (publication_id, project_id, episode_id),
        )
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
            return True
    return False


def delete_episode(project_id: str, episode_id: str) -> bool:
    now = _db()._now()
    with _db().connect() as conn:
        cur = conn.execute("DELETE FROM episodes WHERE id = ? AND project_id = ?", (episode_id, project_id))
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
            return True
    return False


def list_project_choices() -> list[str]:
    """Formatted choices for ComfyUI Save-to-Project node dropdowns."""
    choices = ["<none>"]
    try:
        with _db().connect() as conn:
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
        with _db().connect() as conn:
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
    with _db().connect() as conn:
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
        with _db().connect() as conn:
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
    with _db().connect() as conn:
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
        with _db().connect() as conn:
            row = conn.execute("SELECT id, title FROM projects WHERE id = ?", (pid,)).fetchone()
            if row:
                return str(row["id"]), str(row["title"])
    if re.search(r"\[proj_[a-f0-9]+\]$", text):
        return "", ""
    created = create_project({"title": text})
    return str(created["id"]), str(created["title"])


def _resolve_or_create_episode_for_node(project_id: str, episode_choice: str) -> dict[str, str]:
    text = str(episode_choice or "").strip()
    with _db().connect() as conn:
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

    with _db().connect() as conn:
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
                act_label = _db()._norm_act_label(act_raw)
            else:
                act_label = (active_shots[-1]["act"] or "第一幕") if active_shots else "第一幕"

            act_shots = [s for s in active_shots if (s["act"] or "第一幕") == act_label]

            if scene_raw:
                scene_label = _db()._norm_scene_label(scene_raw)
            else:
                scene_label = (act_shots[-1]["scene"] or "SCN 1") if act_shots else "SCN 1"

            matching = [s for s in act_shots if (s["scene"] or "SCN 1") == scene_label]
            if not matching and scene_raw:
                target_scene_num = _db()._parse_scene_num(scene_label) or 1
                max_scene_num = max(
                    (_db()._parse_scene_num(s["scene"] or "SCN 1") or 1 for s in act_shots),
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

    act_num = _db()._parse_act_num(act_label) or 1
    scene_num = _db()._parse_scene_num(scene_label) or 1

    ep_folder = (
        ep_title
        if (ep_code and ep_code in ep_title)
        else (f"{ep_code}_{ep_title}" if ep_code and ep_title else (ep_title or ep_code))
    )
    rel_dir = os.path.join(
        "Projects",
        _db()._safe_path_segment(project_title, "Project"),
        _db()._safe_path_segment(ep_folder, "EP01"),
    )
    safe_title = _db()._safe_path_segment(clean_title, "") if clean_title else ""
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
