"""Waxa Studio — Shots, versions, groups, long-takes, placement & act/scene labels."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from typing import Any


def _db() -> Any:
    try:
        from . import studio_db
    except ImportError:  # standalone top-level import
        import studio_db  # type: ignore
    return studio_db


def _insert_shot_in_tx(
    conn: sqlite3.Connection, project_id: str, episode_id: str, payload: dict[str, Any], now: str
) -> dict[str, Any]:
    """Insert one shot inside an open transaction. Callers own existence checks and commit."""
    sid = _db()._new_id("shot")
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
    feedback = str(payload.get("feedback") or "").strip()[:4000]
    dialogue_sfx = str(payload.get("dialogue_sfx") or "").strip()[:1000]
    asset_id = str(payload.get("asset_id") or "").strip()
    long_take_group_id = str(payload.get("long_take_group_id") or "").strip()[:40]
    raw_overlap = payload.get("splice_overlap_frames")
    splice_overlap_frames = max(0, min(120, int(raw_overlap if raw_overlap is not None else 22)))
    active_vid = ""
    conn.execute(
        """INSERT INTO shots
               (id, project_id, episode_id, timeline_order, code, act, scene, title, shot_size, camera_move,
                seconds, trim_in_sec, trim_out_sec, prompt, feedback, dialogue_sfx, active_version_id, asset_id,
                long_take_group_id, splice_overlap_frames, lifecycle, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)""",
        (
            sid, project_id, episode_id, order, code, act, scene, title, shot_size, camera_move,
            seconds, trim_in, trim_out, prompt, feedback, dialogue_sfx, active_vid, asset_id,
            long_take_group_id, splice_overlap_frames, now, now,
        ),
    )
    if asset_id:
        vid = _db()._new_id("sv")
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
    return {"id": sid, "code": code, "title": title, "active_version_id": active_vid, "asset_id": asset_id, "prompt": prompt}


def create_shot(project_id: str, episode_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    now = _db()._now()
    with _db().connect() as conn:
        if not _db()._project_exists(conn, project_id):
            raise KeyError("project_not_found")
        if not _db()._episode_exists(conn, project_id, episode_id):
            raise KeyError("episode_not_found")
        result = _insert_shot_in_tx(conn, project_id, episode_id, payload, now)
    asset_id = result["asset_id"]
    if asset_id and ("title" in payload or "prompt" in payload or "description" in payload or "tags" in payload):
        raw_tags = payload.get("tags")
        parsed_tags: list[str] | None = None
        if isinstance(raw_tags, list):
            parsed_tags = [str(t).strip() for t in raw_tags if str(t).strip()]
        elif isinstance(raw_tags, str):
            parsed_tags = [t.strip() for t in re.split(r"[,，]+", raw_tags) if t.strip()]
        is_generic_title = not result["title"] or result["title"].startswith(("Clip ", "镜头 ", "空镜"))
        _db().sync_asset_attrs(
            asset_id,
            title=result["title"] if ("title" in payload and not is_generic_title) else None,
            description=result["prompt"] if (("prompt" in payload or "description" in payload) and result["prompt"]) else None,
            tags=parsed_tags,
        )
    _db()._persist_asset_ids([asset_id])
    return result


def update_shot(project_id: str, shot_id: str, payload: dict[str, Any]) -> bool:
    now = _db()._now()
    with _db().connect() as conn:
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
            "finalized": (
                (1 if bool(payload["finalized"]) else 0)
                if "finalized" in payload
                else (int(row["finalized"] or 0) if "finalized" in row.keys() else 0)
            ),
            "prompt": (
                str(payload["prompt"]).strip()[:4000]
                if "prompt" in payload
                else (str(payload["description"]).strip()[:4000] if "description" in payload else row["prompt"])
            ),
            "feedback": (
                str(payload["feedback"]).strip()[:4000]
                if "feedback" in payload
                else (str(row["feedback"] or "") if "feedback" in row.keys() else "")
            ),
            "dialogue_sfx": str(payload["dialogue_sfx"]).strip()[:1000] if "dialogue_sfx" in payload else row["dialogue_sfx"],
            "asset_id": str(payload["asset_id"]).strip() if "asset_id" in payload else row["asset_id"],
            "active_version_id": str(payload["active_version_id"]).strip() if "active_version_id" in payload else row["active_version_id"],
            "long_take_group_id": (
                str(payload["long_take_group_id"]).strip()[:40]
                if "long_take_group_id" in payload
                else (str(row["long_take_group_id"] or "") if "long_take_group_id" in row.keys() else "")
            ),
            "splice_overlap_frames": (
                max(0, min(120, int(payload["splice_overlap_frames"] if payload["splice_overlap_frames"] is not None else 22)))
                if "splice_overlap_frames" in payload
                else (int(row["splice_overlap_frames"]) if ("splice_overlap_frames" in row.keys() and row["splice_overlap_frames"] is not None) else 22)
            ),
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
                      trim_in_sec=?, trim_out_sec=?, finalized=?, prompt=?, feedback=?, dialogue_sfx=?, active_version_id=?, asset_id=?,
                      long_take_group_id=?, splice_overlap_frames=?, updated_at=?
                WHERE id=?""",
            (
                fields["code"], fields["act"], fields["scene"], fields["title"], fields["shot_size"], fields["camera_move"],
                fields["seconds"], fields["trim_in_sec"], fields["trim_out_sec"], fields["finalized"], fields["prompt"],
                fields["feedback"], fields["dialogue_sfx"], fields["active_version_id"], fields["asset_id"],
                fields["long_take_group_id"], fields["splice_overlap_frames"], now, shot_id,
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
        _db().sync_asset_attrs(
            target_aid,
            title=fields["title"] if "title" in payload else None,
            description=fields["prompt"] if ("prompt" in payload or "description" in payload) else None,
            tags=parsed_tags,
        )
    ver_aids: list[str] = []
    if "active_version_id" in payload or "asset_id" in payload:
        with _db().connect() as conn:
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
    _db()._persist_asset_ids([target_aid, *ver_aids])
    return True


def _add_shot_version_in_tx(
    conn: sqlite3.Connection,
    shot_id: str,
    asset_id: str,
    *,
    project_id: str = "",
    feedback: str = "",
    workflow_name: str = "",
    now: str = "",
) -> dict[str, Any]:
    """Insert a shot version inside an open transaction; callers own commit and side effects."""
    vid = _db()._new_id("sv")
    if project_id:
        srow = conn.execute(
            "SELECT project_id, asset_id FROM shots WHERE id = ? AND project_id = ?",
            (shot_id, project_id),
        ).fetchone()
    else:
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
    return {"id": vid, "version": ver, "asset_id": asset_id, "ver_aids": ver_aids, "project_id": srow["project_id"]}


def add_shot_version(
    shot_id: str,
    asset_id: str,
    *,
    project_id: str = "",
    feedback: str = "",
    workflow_name: str = "",
) -> dict[str, Any]:
    now = _db()._now()
    with _db().connect() as conn:
        result = _add_shot_version_in_tx(
            conn, shot_id, asset_id,
            project_id=project_id, feedback=feedback, workflow_name=workflow_name, now=now,
        )
    ver_aids = result["ver_aids"]
    if len(ver_aids) >= 2:
        _sync_library_version_group(ver_aids, main_asset_id=asset_id)
    _db()._persist_asset_ids([asset_id, *ver_aids])
    return {"id": result["id"], "version": result["version"], "asset_id": asset_id}


def reorder_shots(project_id: str, episode_id: str, shot_ids: list[str]) -> None:
    now = _db()._now()
    with _db().connect() as conn:
        for order, sid in enumerate(shot_ids, start=1):
            conn.execute(
                "UPDATE shots SET timeline_order = ?, updated_at = ? WHERE id = ? AND project_id = ? AND episode_id = ?",
                (order, now, str(sid), project_id, episode_id),
            )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))


def delete_shot(project_id: str, shot_id: str) -> bool:
    now = _db()._now()
    with _db().connect() as conn:
        cur = conn.execute("DELETE FROM shots WHERE id = ? AND project_id = ?", (shot_id, project_id))
        if cur.rowcount > 0:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
            return True
    return False


def delete_shots_batch(project_id: str, shot_ids: list[str]) -> int:
    clean = list(dict.fromkeys(str(i).strip() for i in shot_ids if str(i or "").strip()))
    if not clean:
        return 0
    now = _db()._now()
    removed = 0
    with _db().connect() as conn:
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


def _split_at_shot_conn(
    conn: sqlite3.Connection,
    project_id: str,
    episode_id: str,
    after_shot_id: str,
    level: str,
    now: str,
) -> None:
    """Connection-internal split: open a new ACT/SCN after ``after_shot_id``."""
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
    _cleanup_singleton_long_takes(conn, episode_id, now)


def split_at_shot(
    project_id: str, episode_id: str, after_shot_id: str, level: str = "scene"
) -> None:
    """Split into a new ACT or SCN immediately after ``after_shot_id``."""
    now = _db()._now()
    with _db().connect() as conn:
        _split_at_shot_conn(conn, project_id, episode_id, after_shot_id, level, now)
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))


def _cleanup_singleton_long_takes(conn: sqlite3.Connection, episode_id: str, now: str) -> None:
    """Clear ``long_take_group_id`` on any group that has fewer than 2 active shots in the same ACT/SCN."""
    rows = conn.execute(
        "SELECT id, act, scene, long_take_group_id FROM shots "
        "WHERE episode_id = ? AND lifecycle != 'archived' AND long_take_group_id != '' "
        "ORDER BY timeline_order ASC, created_at ASC",
        (episode_id,),
    ).fetchall()
    if not rows:
        return
    counts: dict[tuple[str, str, str], list[str]] = {}
    for r in rows:
        key = (str(r["long_take_group_id"]), str(r["act"] or "第一幕"), str(r["scene"] or "SCN 1"))
        counts.setdefault(key, []).append(str(r["id"]))
    for (_gid, _act, _scn), ids in counts.items():
        if len(ids) < 2:
            ph = ",".join("?" * len(ids))
            conn.execute(
                f"UPDATE shots SET long_take_group_id = '', updated_at = ? WHERE id IN ({ph})",
                [now, *ids],
            )


def _shot_group_key(row: Any) -> tuple[str, str]:
    return (
        str(row["act"] or "第一幕").strip() or "第一幕",
        str(row["scene"] or "SCN 1").strip() or "SCN 1",
    )


def _group_match(row: Any, level: str, act: str, scene: str) -> bool:
    row_act, row_scene = _shot_group_key(row)
    target_act = str(act or "第一幕").strip() or "第一幕"
    if row_act != target_act:
        return False
    if level == "act":
        return True
    target_scene = str(scene or "SCN 1").strip() or "SCN 1"
    return row_scene == target_scene


def _is_pristine_placeholder(conn: sqlite3.Connection, row: Any) -> bool:
    """无资产、无版本、标题为默认通用名、文本字段为空的初始空占位分镜。"""
    if str(row["asset_id"] or "").strip() or str(row["active_version_id"] or "").strip():
        return False
    ver_count = conn.execute(
        "SELECT COUNT(*) AS c FROM shot_versions WHERE shot_id = ?", (row["id"],)
    ).fetchone()["c"]
    if ver_count:
        return False
    title = str(row["title"] or "").strip()
    if title and not title.startswith(("Clip ", "镜头 ", "空镜")):
        return False
    for field in ("prompt", "dialogue_sfx", "camera_move"):
        if str(row[field] or "").strip():
            return False
    if str(row["shot_size"] or "中景").strip() != "中景":
        return False
    return True


def _renumber_groups(conn: sqlite3.Connection, episode_id: str, now: str) -> None:
    """按 timeline_order 重新分配连续的幕/场景编号（第一幕 / SCN 1 …）。"""
    rows = conn.execute(
        "SELECT id, act, scene FROM shots WHERE episode_id = ? AND lifecycle != 'archived' "
        "ORDER BY timeline_order ASC, created_at ASC",
        (episode_id,),
    ).fetchall()
    act_no = 0
    scene_no = 0
    prev_act: str | None = None
    prev_scene: str | None = None
    for r in rows:
        cur_act, cur_scene = _shot_group_key(r)
        if cur_act != prev_act:
            act_no += 1
            scene_no = 1
            prev_act = cur_act
            prev_scene = cur_scene
        elif cur_scene != prev_scene:
            scene_no += 1
            prev_scene = cur_scene
        new_act = f"第{_to_cn_num(act_no)}幕"
        new_scene = f"SCN {scene_no}"
        if new_act != r["act"] or new_scene != r["scene"]:
            conn.execute(
                "UPDATE shots SET act = ?, scene = ?, updated_at = ? WHERE id = ?",
                (new_act, new_scene, now, r["id"]),
            )


def dissolve_group(
    project_id: str, episode_id: str, level: str, act: str, scene: str
) -> dict[str, Any]:
    """解散指定幕/场景：并入前一相邻组，随后自动连续重排编号。

    ``level`` 为 ``"scene"`` 时并入同幕上一场景；为 ``"act"`` 时并入上一幕，
    场景标签沿用前一幕最后一场景。首组没有前一组可并入时返回错误。
    """
    now = _db()._now()
    level = str(level or "scene").lower()
    with _db().connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM shots WHERE project_id = ? AND episode_id = ? "
                "ORDER BY timeline_order ASC, created_at ASC",
                (project_id, episode_id),
            ).fetchall()
        ]
        active = [r for r in rows if r["lifecycle"] != "archived"]
        if not active:
            return {"ok": False, "error": "episode_not_found"}

        if level == "act":
            act_groups: list[list[Any]] = []
            for r in active:
                group_act, _ = _shot_group_key(r)
                if act_groups and act_groups[-1][0] == group_act:
                    act_groups[-1][1].append(r["id"])
                else:
                    act_groups.append([group_act, [r["id"]]])
            target_idx = next(
                (i for i, g in enumerate(act_groups) if g[0] == str(act or "").strip()), -1
            )
            if target_idx < 0:
                return {"ok": False, "error": "group_not_found"}
            if target_idx == 0:
                return {"ok": False, "error": "no_previous_group"}
            prev_act = act_groups[target_idx - 1][0]
            prev_scene = next(
                (r["scene"] or "SCN 1") for r in reversed(active) if r["act"] == prev_act
            )
            target_ids = act_groups[target_idx][1]
            for sid in target_ids:
                conn.execute(
                    "UPDATE shots SET act = ?, scene = ?, updated_at = ? WHERE id = ?",
                    (prev_act, prev_scene, now, sid),
                )
        else:
            scene_groups: list[list[Any]] = []
            for r in active:
                key = _shot_group_key(r)
                if scene_groups and scene_groups[-1][0] == key[0] and scene_groups[-1][1] == key[1]:
                    scene_groups[-1][2].append(r["id"])
                else:
                    scene_groups.append([key[0], key[1], [r["id"]]])
            target_idx = next(
                (
                    i
                    for i, g in enumerate(scene_groups)
                    if g[0] == str(act or "").strip() and g[1] == str(scene or "").strip()
                ),
                -1,
            )
            if target_idx < 0:
                return {"ok": False, "error": "group_not_found"}
            if target_idx == 0:
                return {"ok": False, "error": "no_previous_group"}
            prev_act, prev_scene = scene_groups[target_idx - 1][0], scene_groups[target_idx - 1][1]
            target_ids = scene_groups[target_idx][2]
            for sid in target_ids:
                conn.execute(
                    "UPDATE shots SET act = ?, scene = ?, updated_at = ? WHERE id = ?",
                    (prev_act, prev_scene, now, sid),
                )

        _cleanup_singleton_long_takes(conn, episode_id, now)
        _renumber_groups(conn, episode_id, now)
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return {"ok": True}


def archive_group(
    project_id: str, episode_id: str, level: str, act: str, scene: str
) -> dict[str, int]:
    """组级归档：被改过的分镜归档；初始状态空占位直接删除（资产留库）。"""
    now = _db()._now()
    pristine_ids: list[str] = []
    archive_ids: list[str] = []
    with _db().connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM shots WHERE project_id = ? AND episode_id = ? AND lifecycle != 'archived' "
                "ORDER BY timeline_order ASC, created_at ASC",
                (project_id, episode_id),
            ).fetchall()
        ]
        for r in rows:
            if not _group_match(r, level, act, scene):
                continue
            if _is_pristine_placeholder(conn, r):
                pristine_ids.append(r["id"])
            else:
                archive_ids.append(r["id"])
        if archive_ids:
            ph = ",".join("?" * len(archive_ids))
            conn.execute(
                f"UPDATE shots SET lifecycle = 'archived', updated_at = ? WHERE id IN ({ph})",
                [now, *archive_ids],
            )
    deleted = delete_shots_batch(project_id, pristine_ids) if pristine_ids else 0
    return {"archived": len(archive_ids), "deleted": deleted}


def delete_group(
    project_id: str, episode_id: str, level: str, act: str, scene: str
) -> int:
    """组级删除：移除组内全部分镜（资产文件与资产库记录保留）。"""
    with _db().connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM shots WHERE project_id = ? AND episode_id = ?",
                (project_id, episode_id),
            ).fetchall()
        ]
        target_ids = [r["id"] for r in rows if _group_match(r, level, act, scene)]
    return delete_shots_batch(project_id, target_ids)


def link_long_take(
    project_id: str,
    episode_id: str,
    left_shot_id: str,
    right_shot_id: str,
    overlap_frames: int | None = None,
) -> dict[str, Any]:
    """Link two adjacent same-scene shots into a continuous long-take group (default 22-frame tail overlap)."""
    now = _db()._now()
    default_overlap = max(0, min(120, int(overlap_frames if overlap_frames is not None else 22)))
    with _db().connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, act, scene, long_take_group_id, splice_overlap_frames FROM shots "
                "WHERE project_id = ? AND episode_id = ? AND lifecycle != 'archived' "
                "ORDER BY timeline_order ASC, created_at ASC",
                (project_id, episode_id),
            ).fetchall()
        ]
        idx_l = next((i for i, r in enumerate(rows) if r["id"] == left_shot_id), -1)
        idx_r = next((i for i, r in enumerate(rows) if r["id"] == right_shot_id), -1)
        if idx_l < 0 or idx_r != idx_l + 1:
            raise ValueError("shots_must_be_adjacent")
        left, right = rows[idx_l], rows[idx_r]
        if (left["act"] or "第一幕") != (right["act"] or "第一幕") or (left["scene"] or "SCN 1") != (right["scene"] or "SCN 1"):
            raise ValueError("shots_must_be_in_same_scene")
        lgid = str(left.get("long_take_group_id") or "").strip()
        rgid = str(right.get("long_take_group_id") or "").strip()
        target_gid = lgid or rgid or _db()._new_id("lt")
        to_update = {left["id"], right["id"]}
        if rgid and rgid != target_gid:
            for r in rows:
                if str(r.get("long_take_group_id") or "") == rgid:
                    to_update.add(r["id"])
        if lgid and lgid != target_gid:
            for r in rows:
                if str(r.get("long_take_group_id") or "") == lgid:
                    to_update.add(r["id"])
        ph = ",".join("?" * len(to_update))
        conn.execute(
            f"UPDATE shots SET long_take_group_id = ?, updated_at = ? WHERE id IN ({ph})",
            [target_gid, now, *to_update],
        )
        # Upgrade legacy 1-frame default on newly linked continuation shot(s) to 22 frames (unless explicitly set)
        if overlap_frames is not None:
            conn.execute(
                "UPDATE shots SET splice_overlap_frames = ?, updated_at = ? WHERE id = ?",
                (default_overlap, now, right["id"]),
            )
        elif int(right.get("splice_overlap_frames") or 1) <= 1:
            conn.execute(
                "UPDATE shots SET splice_overlap_frames = ?, updated_at = ? WHERE id = ?",
                (22, now, right["id"]),
            )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return {"long_take_group_id": target_gid, "count": len(to_update), "splice_overlap_frames": default_overlap}


def extract_long_take_tail(
    project_id: str,
    episode_id: str,
    shot_id: str,
    overlap_frames: int | None = None,
) -> dict[str, Any]:
    """Extract the tail N frames (video + synced audio) from the preceding shot in a long-take group.

    Used by MiniMax H3 / Ref2VA continuation workflows so style, motion velocity,
    and audio carry seamlessly across shots (default 22 frames @ 24fps ≈ 0.92s).
    """
    import subprocess
    from pathlib import Path
    from urllib.parse import quote

    with _db().connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, act, scene, title, asset_id, active_version_id, long_take_group_id, splice_overlap_frames "
                "FROM shots WHERE project_id = ? AND episode_id = ? AND lifecycle != 'archived' "
                "ORDER BY timeline_order ASC, created_at ASC",
                (project_id, episode_id),
            ).fetchall()
        ]
        idx = next((i for i, r in enumerate(rows) if r["id"] == shot_id), -1)
        if idx < 0:
            raise ValueError("shot_not_found")
        cur = rows[idx]
        gid = str(cur.get("long_take_group_id") or "").strip()
        if not gid:
            raise ValueError("shot_not_in_long_take")
        if idx == 0 or str(rows[idx - 1].get("long_take_group_id") or "").strip() != gid:
            raise ValueError("no_preceding_long_take_shot")
        prev = rows[idx - 1]
        prev_asset_id = str(prev.get("asset_id") or "").strip()
        if not prev_asset_id and prev.get("active_version_id"):
            vrow = conn.execute(
                "SELECT asset_id FROM shot_versions WHERE id = ?",
                (prev["active_version_id"],),
            ).fetchone()
            if vrow and vrow["asset_id"]:
                prev_asset_id = str(vrow["asset_id"])

    if not prev_asset_id:
        raise ValueError("prev_shot_has_no_media")

    media_map = _db().resolve_media_map([prev_asset_id])
    prev_media = media_map.get(prev_asset_id) or {}
    src_path = str(prev_media.get("path") or "").strip()
    if not src_path or not os.path.isfile(src_path):
        raise ValueError("prev_shot_file_missing")

    frames = (
        max(1, min(120, int(overlap_frames)))
        if overlap_frames is not None
        else max(1, min(120, int(cur.get("splice_overlap_frames") or 22)))
    )

    try:
        from . import stitch as _stitch
    except ImportError:
        import stitch as _stitch  # type: ignore

    ffmpeg_bin = _stitch._exe("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg_unavailable")

    info = _stitch._probe_ffprobe(src_path) or {}
    fps = float(info.get("fps") or 24.0)
    if fps <= 1.0 or fps > 240.0:
        fps = 24.0
    duration = float(info.get("duration") or 0.0)
    tail_sec = frames / fps
    if duration > 0 and tail_sec >= duration:
        tail_sec = max(0.05, duration)

    src_p = Path(src_path).resolve()
    ref_dir = src_p.parent / "_long_take_refs"
    ref_dir.mkdir(parents=True, exist_ok=True)
    out_p = ref_dir / f"{src_p.stem}_tail{frames}f.mp4"

    cmd = [
        ffmpeg_bin,
        "-y",
        "-sseof",
        f"-{tail_sec:.4f}",
        "-i",
        str(src_p),
        "-t",
        f"{tail_sec + 0.02:.4f}",
        "-c:v",
        "libx264",
        "-crf",
        "16",
        "-preset",
        "fast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(out_p),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0 or not out_p.is_file() or out_p.stat().st_size <= 0:
        raise RuntimeError(f"ffmpeg_tail_extract_failed: {(proc.stderr or '')[-300:]}")

    # Register into ComfyUI asset DB so Agent / Load Waxa Video node can mount it immediately.
    new_asset_id = ""
    try:
        try:
            from . import waxa_output_watcher as _watcher
        except ImportError:
            import waxa_output_watcher as _watcher  # type: ignore

        db_path = _db()._common().assets_db_path()
        if db_path and os.path.isfile(db_path):
            _watcher.ingest_output_file(db_path, str(out_p), root_tag="output")
            con = _db()._common().open_assets_ro(db_path)
            try:
                r = con.execute(
                    "SELECT a.id FROM assets a JOIN asset_contents ac ON ac.id = a.content_id "
                    "WHERE ac.path = ? ORDER BY a.created_at DESC LIMIT 1",
                    (str(out_p),),
                ).fetchone()
                if r and r[0]:
                    new_asset_id = str(r[0])
            finally:
                con.close()
    except Exception:  # noqa: BLE001
        pass

    out_root = Path(_db()._common().output_dir()).resolve()
    view_url = ""
    try:
        rel = out_p.relative_to(out_root).as_posix()
        sub = os.path.dirname(rel)
        fn = os.path.basename(rel)
        view_url = f"/view?filename={quote(fn)}&subfolder={quote(sub)}&type=output"
    except ValueError:
        pass

    return {
        "ok": True,
        "path": str(out_p),
        "filename": out_p.name,
        "asset_id": new_asset_id,
        "url": view_url,
        "prev_shot_id": prev["id"],
        "prev_shot_title": prev.get("title") or "",
        "overlap_frames": frames,
        "fps": round(fps, 3),
        "duration_sec": round(tail_sec, 3),
        "has_audio": bool(info.get("has_audio")),
    }


def unlink_long_take(
    project_id: str, episode_id: str, left_shot_id: str, right_shot_id: str
) -> dict[str, Any]:
    """Split a continuous long-take group at the boundary between ``left_shot_id`` and ``right_shot_id``."""
    now = _db()._now()
    with _db().connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, act, scene, long_take_group_id FROM shots "
                "WHERE project_id = ? AND episode_id = ? AND lifecycle != 'archived' "
                "ORDER BY timeline_order ASC, created_at ASC",
                (project_id, episode_id),
            ).fetchall()
        ]
        idx_l = next((i for i, r in enumerate(rows) if r["id"] == left_shot_id), -1)
        idx_r = next((i for i, r in enumerate(rows) if r["id"] == right_shot_id), -1)
        if idx_l < 0 or idx_r != idx_l + 1:
            raise ValueError("shots_must_be_adjacent")
        gid = str(rows[idx_l].get("long_take_group_id") or "").strip()
        if not gid or gid != str(rows[idx_r].get("long_take_group_id") or "").strip():
            return {"ok": True, "changed": 0}
        left_ids = [r["id"] for r in rows[: idx_l + 1] if str(r.get("long_take_group_id") or "") == gid]
        right_ids = [r["id"] for r in rows[idx_r:] if str(r.get("long_take_group_id") or "") == gid]
        if len(left_ids) == 1:
            conn.execute("UPDATE shots SET long_take_group_id = '', updated_at = ? WHERE id = ?", (now, left_ids[0]))
        if len(right_ids) == 1:
            conn.execute("UPDATE shots SET long_take_group_id = '', updated_at = ? WHERE id = ?", (now, right_ids[0]))
        elif len(right_ids) >= 2:
            new_gid = _db()._new_id("lt")
            ph = ",".join("?" * len(right_ids))
            conn.execute(
                f"UPDATE shots SET long_take_group_id = ?, updated_at = ? WHERE id IN ({ph})",
                [new_gid, now, *right_ids],
            )
        _cleanup_singleton_long_takes(conn, episode_id, now)
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return {"ok": True, "left_count": len(left_ids), "right_count": len(right_ids)}


def archive_shots_batch(project_id: str, shot_ids: list[str], archived: bool = True) -> int:
    clean = list(dict.fromkeys(str(i).strip() for i in shot_ids if str(i or "").strip()))
    if not clean:
        return 0
    now = _db()._now()
    state_val = "archived" if archived else "active"
    changed = 0
    with _db().connect() as conn:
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


def finalize_shots_batch(project_id: str, shot_ids: list[str], finalized: bool = True) -> int:
    clean = list(dict.fromkeys(str(i).strip() for i in shot_ids if str(i or "").strip()))
    if not clean:
        return 0
    now = _db()._now()
    state_val = 1 if finalized else 0
    changed = 0
    with _db().connect() as conn:
        for offset in range(0, len(clean), 500):
            chunk = clean[offset : offset + 500]
            ph = ",".join("?" * len(chunk))
            cur = conn.execute(
                f"UPDATE shots SET finalized = ?, updated_at = ? "
                f"WHERE project_id = ? AND lifecycle != 'archived' AND id IN ({ph})",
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
    now = _db()._now()
    with _db().connect() as conn:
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
            vid = _db()._new_id("sv")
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
                vid = _db()._new_id("sv")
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
        db_path_str = _db()._common().assets_db_path()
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
            meta = _db()._json_dict(r["user_metadata"])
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
                        "meta": _db()._json_dict(r["user_metadata"]),
                        "created_at": str(r["created_at"] or ""),
                    }

        ordered = sorted(by_id.values(), key=lambda x: (x["created_at"], x["id"]))
        set_id = existing_sets[0] if existing_sets else f"vs-{uuid.uuid4().hex[:8]}"
        chosen_main = main_asset_id if main_asset_id in by_id else ordered[-1]["id"]
        sib_map = _db()._sibling_asset_ids(con, [item["id"] for item in ordered])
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
                    meta = _db()._json_dict(srow["user_metadata"]) if srow else {}
                meta["waxa_version"] = dict(ver_obj)
                con.execute(
                    "UPDATE assets SET user_metadata = ? WHERE id = ?",
                    (json.dumps(meta, ensure_ascii=False), target_id),
                )
        con.commit()
    except Exception as error:  # noqa: BLE001
        _db()._ops_log("version_group_sync", "failed", error=str(error), asset_ids=list(clean))
    finally:
        con.close()


def replace_shot_asset(project_id: str, shot_id: str, asset_id: str) -> dict[str, Any]:
    """Replace the asset referenced by a shot while keeping its timeline slot."""
    now = _db()._now()
    with _db().connect() as conn:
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
    after_shot_id: str = "",
    split_new_group: bool = True,
    split_level: str = "scene",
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
    now = _db()._now()
    dest_project_id = str(target_project_id or "").strip() or project_id
    dest_episode_id = str(target_episode_id or "").strip() or episode_id

    with _db().connect() as conn:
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
                new_sid = _db()._new_id("shot")
                new_vid = ""
                ver_rows = conn.execute(
                    "SELECT * FROM shot_versions WHERE shot_id = ? ORDER BY created_at ASC",
                    (src["id"],),
                ).fetchall()
                cloned_versions: list[tuple[str, Any]] = []
                first_ver_id = ""
                for ver in ver_rows:
                    new_ver_id = _db()._new_id("sv")
                    cloned_versions.append((new_ver_id, ver))
                    if not first_ver_id:
                        first_ver_id = new_ver_id
                    if src["active_version_id"] == ver["id"]:
                        new_vid = new_ver_id
                if ver_rows and not new_vid:
                    new_vid = first_ver_id
                if not ver_rows and src["asset_id"]:
                    new_vid = _db()._new_id("sv")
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
                            _db()._new_id("ac"),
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

        after_target = None
        if after_shot_id:
            after_target = next((r for r in target_pool if r["id"] == after_shot_id), None)

        if after_target:
            ref_act = after_target.get("act") or "第一幕"
            ref_scene = after_target.get("scene") or "SCN 1"
            for m in moving:
                m["act"] = ref_act
                m["scene"] = ref_scene
            insert_at = next(i for i, r in enumerate(target_pool) if r["id"] == after_shot_id) + 1
        else:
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

        if after_target and split_new_group:
            _split_at_shot_conn(
                conn,
                dest_project_id,
                dest_episode_id,
                after_shot_id,
                "act" if split_level == "act" else "scene",
                now,
            )
        for pid in {project_id, dest_project_id}:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, pid))
    return len(moving)
