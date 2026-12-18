"""Waxa Studio — Storyboard Script Import, Production Plans, Documents & Inspirations."""

from __future__ import annotations

import csv
import io as _io
import json
import re
import sqlite3
from typing import Any


def _db() -> Any:
    try:
        from . import studio_db
    except ImportError:  # standalone top-level import
        import studio_db  # type: ignore
    return studio_db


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
                        cur_act = _db()._norm_act_label(act_raw)
                    if scn_raw:
                        cur_scn = _db()._norm_scene_label(scn_raw)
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
                    cur_act = _db()._norm_act_label(row["act"])
                if row.get("scene"):
                    cur_scn = _db()._norm_scene_label(row["scene"])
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
                    cur_act = _db()._norm_act_label(row["act"])
                if row.get("scene"):
                    cur_scn = _db()._norm_scene_label(row["scene"])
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
                    cur_act = _db()._norm_act_label(m_num.group(1)) if m_num else _db()._norm_act_label(heading)
            elif re.search(r"(scn|scene|场景)\s*\d+", heading, re.I):
                m_scn = re.search(r"(?:scn|scene|场景)\s*(\d+)", heading, re.I)
                cur_scn = _db()._norm_scene_label(m_scn.group(1)) if m_scn else _db()._norm_scene_label(heading)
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

    now = _db()._now()
    created: list[dict[str, Any]] = []
    with _db().connect() as conn:
        if not conn.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone():
            raise KeyError("project_not_found")
        if not conn.execute(
            "SELECT 1 FROM episodes WHERE id = ? AND project_id = ?", (episode_id, project_id)
        ).fetchone():
            raise KeyError("episode_not_found")
        sa_rows = conn.execute(
            "SELECT id, name FROM studio_assets WHERE project_id = ? AND lifecycle != 'archived'",
            (project_id,),
        ).fetchall()
        sa_by_id = {str(r["id"]): str(r["id"]) for r in sa_rows}
        sa_by_name = {str(r["name"]).strip().lower(): str(r["id"]) for r in sa_rows if r["name"]}

        for item in items:
            shot = _db()._insert_shot_in_tx(
                conn,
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
                now,
            )
            matched_refs: list[str] = []
            for token in item.get("refs") or []:
                rid = sa_by_id.get(token) or sa_by_name.get(token.lower())
                if rid and rid not in matched_refs:
                    matched_refs.append(rid)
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
    proj = _db().get_project_full(project_id)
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
            act_order[act_lbl] = _db()._parse_act_num(act_lbl) or (len(act_order) + 1)
        if (act_lbl, scn_lbl) not in scene_order:
            same_act_count = sum(1 for a_k, _ in scene_order if a_k == act_lbl)
            scene_order[(act_lbl, scn_lbl)] = _db()._parse_scene_num(scn_lbl) or (same_act_count + 1)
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


def _insert_document_in_tx(
    conn: Any, project_id: str, payload: dict[str, Any], did: str, now: str
) -> dict[str, Any]:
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


def create_document(project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    now = _db()._now()
    did = _db()._new_id("doc")
    with _db().connect() as conn:
        result = _insert_document_in_tx(conn, project_id, payload, did, now)
    return result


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
    now = _db()._now()
    fields.append("updated_at = ?")
    params.extend([now, document_id, project_id])
    with _db().connect() as conn:
        cur = conn.execute(
            f"UPDATE studio_documents SET {', '.join(fields)} WHERE id = ? AND project_id = ?",
            params,
        )
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
            return True
    return False


def delete_document(project_id: str, document_id: str) -> bool:
    with _db().connect() as conn:
        cur = conn.execute(
            "DELETE FROM studio_documents WHERE id = ? AND project_id = ?",
            (document_id, project_id),
        )
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (_db()._now(), project_id))
            return True
    return False


def create_document_slot(project_id: str, document_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    now = _db()._now()
    sid = _db()._new_id("slot")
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

    with _db().connect() as conn:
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
    _db()._persist_asset_ids([asset_id])
    media = _db().resolve_media_map([asset_id]).get(asset_id) if asset_id else None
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
    now = _db()._now()
    fields.append("updated_at = ?")
    params.extend([now, slot_id, project_id])
    updated = False
    with _db().connect() as conn:
        cur = conn.execute(
            f"UPDATE document_slots SET {', '.join(fields)} WHERE id = ? AND project_id = ?",
            params,
        )
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
            updated = True
    if updated and "asset_id" in payload:
        _db()._persist_asset_ids([str(payload.get("asset_id") or "").strip()])
    return updated


def delete_document_slot(project_id: str, slot_id: str) -> bool:
    with _db().connect() as conn:
        cur = conn.execute(
            "DELETE FROM document_slots WHERE id = ? AND project_id = ?",
            (slot_id, project_id),
        )
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (_db()._now(), project_id))
            return True
    return False


def promote_document_to_storyboard(project_id: str, document_id: str, episode_id: str) -> dict[str, Any]:
    """Optional bridge: push a document's media slots (or script text) into an episode storyboard."""
    proj = _db().get_project_full(project_id)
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
            shot = _db().create_shot(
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
                with _db().connect() as conn:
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
    proj = _db().get_project_full(project_id)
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
    with _db().connect() as conn:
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
    now = _db()._now()
    iid = _db()._new_id("insp")
    with _db().connect() as conn:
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
    with _db().connect() as conn:
        cur = conn.execute("DELETE FROM studio_inspirations WHERE id = ?", (iid,))
        conn.commit()
        return cur.rowcount > 0


def promote_inspiration_to_project(
    inspiration_id: str,
    project_id: str = "",
    new_project_title: str = "",
) -> dict[str, Any]:
    iid = str(inspiration_id or "").strip()
    now = _db()._now()
    doc: dict[str, Any] = {}
    with _db().connect() as conn:
        row = conn.execute("SELECT * FROM studio_inspirations WHERE id = ?", (iid,)).fetchone()
        if not row:
            raise KeyError("inspiration_not_found")
        insp = _inspiration_row_to_dict(row)
        pid = str(project_id or "").strip()
        if pid:
            if not conn.execute("SELECT 1 FROM projects WHERE id = ?", (pid,)).fetchone():
                raise KeyError("project_not_found")
        else:
            title = str(new_project_title or "").strip() or (insp["prompt"][:24] or "灵感新项目")
            proj = _db()._create_project_in_tx(conn, {"title": title}, now)
            pid = proj["id"]
        doc_title = (insp["prompt"].splitlines()[0][:36] if insp["prompt"] else "") or insp["intent_label"] or "灵感创作"
        did = _db()._new_id("doc")
        doc = _insert_document_in_tx(
            conn,
            pid,
            {
                "title": doc_title,
                "kind": "script" if insp["intent"] == "script" else "note",
                "content": insp["prompt"],
            },
            did,
            now,
        )
        conn.execute(
            "UPDATE studio_inspirations SET project_id = ?, status = 'promoted', updated_at = ? WHERE id = ?",
            (pid, now, iid),
        )
    return {"ok": True, "project_id": pid, "document": doc}
