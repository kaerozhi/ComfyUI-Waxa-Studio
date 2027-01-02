"""Waxa Studio — NLE Exporter (FCP7 XMEML, CMX3600 EDL, Jianying Draft) & Cut Builder.

Exports reference exact local media paths resolved from ComfyUI's asset library.
Generated export files are written to ``output/waxa_studio/`` (or directly into
JianyingPro's local draft root on Windows when present).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

OUTPUT_SUBDIR = "waxa_studio"
_INVALID_WINDOWS_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def _safe_export_name(raw: str, fallback: str = "WaxaExport", max_length: int = 48) -> str:
    """Return one collision-safe, cross-platform filename component.

    Windows rejects control characters and ``<>:"/\\|?*``; trailing dots/spaces
    disappear in Explorer and reserved device names (CON, NUL, COM1, ...)
    cannot be used as a directory or file stem at all.  Applying the rules
    here, rather than only replacing ``/`` and ``:``, keeps the Jianying
    exporter and the EDL filename valid for arbitrary project titles.
    """

    value = _INVALID_WINDOWS_NAME.sub("_", str(raw or ""))
    value = re.sub(r"\s+", " ", value).strip(" .")
    value = value[: max(1, int(max_length))].rstrip(" .")
    if not value or value in {".", ".."}:
        value = fallback
    stem = value.split(".", 1)[0].strip().upper()
    if stem in _WINDOWS_RESERVED_NAMES:
        value = f"_{value}"
    return value[: max(1, int(max_length))].rstrip(" .") or fallback


def _reserve_new_directory(parent: Path, base_name: str, max_attempts: int = 9999) -> tuple[Path, str]:
    """Create a brand-new child directory without ever replacing an existing draft."""

    parent.mkdir(parents=True, exist_ok=True)
    base = _safe_export_name(base_name, "WaxaDraft")
    for attempt in range(1, max_attempts + 1):
        name = base if attempt == 1 else f"{base}-{attempt}"
        candidate = parent / name
        try:
            candidate.mkdir(exist_ok=False)
        except FileExistsError:
            continue
        return candidate, name
    raise OSError(f"could not reserve a unique export directory for {base}")


def _db():
    try:
        from . import studio_db
    except ImportError:
        import studio_db  # type: ignore

    return studio_db


def _common():
    try:
        from . import waxa_common
    except ImportError:
        import waxa_common  # type: ignore

    return waxa_common


def _path_to_file_url(p: Path) -> str:
    posix = p.resolve().as_posix()
    encoded = urllib.parse.quote(posix, safe="/:")
    return f"file://localhost/{encoded}"


def _export_dir() -> Path:
    out_dir = Path(_common().output_dir()) / OUTPUT_SUBDIR / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def _collect_episode_clips(
    project_id: str, episode_id: str, act: str = "", scene: str = ""
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    proj = _db().get_project_full(project_id)
    if not proj:
        raise ValueError("项目不存在。")
    episodes = proj.get("episodes") or []
    ep = next((e for e in episodes if e["id"] == episode_id), None)
    if not ep:
        ep = episodes[0] if episodes else {"id": episode_id, "code": "EP01", "title": proj["title"]}

    act_filter = str(act or "").strip()
    scene_filter = str(scene or "").strip()
    shots = [
        s for s in (proj.get("shots") or [])
        if s.get("episode_id") == ep["id"] and s.get("lifecycle", "active") != "archived"
    ]
    if act_filter:
        shots = [s for s in shots if (s.get("act") or "第一幕").strip() == act_filter]
    if scene_filter:
        shots = [s for s in shots if (s.get("scene") or "SCN 1").strip() == scene_filter]
    shots.sort(key=lambda x: int(x.get("timeline_order") or 0))

    clips: list[dict[str, Any]] = []
    cursor_sec = 0.0
    prev_lt_key: tuple[str, str, str] | None = None
    for idx, s in enumerate(shots, start=1):
        full_dur = max(0.5, float(s.get("seconds") or 5.0))
        trim_in = max(0.0, float(s.get("trim_in_sec") or 0.0))
        lt_gid = str(s.get("long_take_group_id") or "").strip()
        cur_act = str(s.get("act") or "第一幕")
        cur_scene = str(s.get("scene") or "SCN 1")
        cur_lt_key = (cur_act, cur_scene, lt_gid) if lt_gid else None
        is_lt_continuation = bool(cur_lt_key and cur_lt_key == prev_lt_key)
        overlap_frames = 0
        if is_lt_continuation:
            overlap_frames = max(0, int(s.get("splice_overlap_frames") if s.get("splice_overlap_frames") is not None else 22))
            if overlap_frames > 0:
                # Default 24fps (MiniMax H3 standard); keeps NLE <in> aligned with overlap frames
                trim_in = max(trim_in, overlap_frames / 24.0)
        prev_lt_key = cur_lt_key
        raw_out = float(s.get("trim_out_sec") or 0.0)
        trim_out = raw_out if raw_out > trim_in else full_dur
        eff_dur = max(0.04, trim_out - trim_in)
        media = s.get("media") or {}
        raw_path = str(media.get("path") or "")
        abs_path = Path(raw_path).resolve() if raw_path and os.path.isfile(raw_path) else None
        clips.append({
            "index": idx,
            "id": s["id"],
            "act": cur_act,
            "scene": cur_scene,
            "asset_id": s.get("asset_id") or "",
            "long_take_group_id": lt_gid,
            "is_long_take_continuation": is_lt_continuation,
            "splice_overlap_frames": overlap_frames,
            "name": f"{ep.get('code', 'EP01')}_S{idx:02d}_{str(s.get('title') or 'Shot')[:24]}",
            "title": s.get("title") or f"Shot {idx}",
            "start_sec": cursor_sec,
            "duration_sec": eff_dur,
            "full_duration_sec": max(full_dur, trim_out),
            "trim_in_sec": trim_in,
            "trim_out_sec": trim_out,
            "abs_path": abs_path,
            "kind": media.get("kind") or "video",
        })
        cursor_sec += eff_dur
    return proj, ep, clips


def _collect_episode_audio_cues(
    proj: dict[str, Any], ep: dict[str, Any], vclips: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    total_dur = sum(c["duration_sec"] for c in vclips)
    if total_dur <= 0:
        return []
    result: list[dict[str, Any]] = []
    for cue in proj.get("audio_cues") or []:
        if cue.get("episode_id") != ep["id"]:
            continue
        media = cue.get("media") or {}
        raw_path = str(media.get("path") or "")
        if not raw_path or not os.path.isfile(raw_path):
            continue
        scope_type = str(cue.get("scope_type") or "episode").lower()
        scope_key = str(cue.get("scope_key") or "")
        start_sec = 0.0
        dur_sec = total_dur
        if scope_type == "act":
            matched = [c for c in vclips if c.get("act") == scope_key]
            if not matched:
                continue
            start_sec = matched[0]["start_sec"]
            dur_sec = (matched[-1]["start_sec"] + matched[-1]["duration_sec"]) - start_sec
        elif scope_type == "scene":
            matched = [
                c for c in vclips
                if f"{c.get('act')}||{c.get('scene')}" == scope_key or c.get("scene") == scope_key
            ]
            if not matched:
                continue
            start_sec = matched[0]["start_sec"]
            dur_sec = (matched[-1]["start_sec"] + matched[-1]["duration_sec"]) - start_sec
        elif scope_type == "shot":
            matched = [c for c in vclips if c.get("id") == scope_key]
            if not matched:
                continue
            start_sec = matched[0]["start_sec"]
            dur_sec = matched[0]["duration_sec"]
        if dur_sec <= 0:
            continue
        result.append({
            "id": cue["id"],
            "role": str(cue.get("role") or "bgm").lower(),
            "title": str(cue.get("title") or Path(raw_path).stem),
            "start_sec": start_sec,
            "duration_sec": dur_sec,
            "volume": float(cue.get("volume") if cue.get("volume") is not None else 1.0),
            "abs_path": Path(raw_path).resolve(),
        })
    return result


def _probe_has_audio(path: str) -> bool:
    """Cached probe: whether the media file carries an audio stream.

    Falls back to ``False`` when ffprobe is unavailable or the file cannot be
    parsed; an unprobed clip simply contributes no paired audio clip.
    """
    cache = getattr(_probe_has_audio, "_cache", None)
    if cache is None:
        cache = {}
        _probe_has_audio._cache = cache
    cached = cache.get(path)
    if cached is not None:
        return cached
    has = False
    try:
        from . import stitch  # type: ignore
    except ImportError:
        try:
            import stitch  # type: ignore
        except ImportError:
            stitch = None
    if stitch is not None:
        info = stitch._probe_ffprobe(path)
        has = bool(info and info.get("has_audio"))
    cache[path] = has
    return has


_ASPECT_DIMS = {
    "16:9": (1920, 1080),
    "9:16": (1080, 1920),
    "4:3": (1440, 1080),
    "3:4": (1080, 1440),
    "1:1": (1080, 1080),
}


def _project_dims(project: dict[str, Any]) -> tuple[int, int, str]:
    ratio = str(project.get("aspect_ratio") or "16:9").strip()
    if ratio not in _ASPECT_DIMS:
        ratio = "16:9"
    w, h = _ASPECT_DIMS[ratio]
    return w, h, ratio


def export_fcp7_xmeml(
    project_id: str, episode_id: str, fps: int = 24, act: str = "", scene: str = ""
) -> dict[str, Any]:
    proj, ep, vclips = _collect_episode_clips(project_id, episode_id, act=act, scene=scene)
    if not vclips:
        return {"ok": False, "error": "当前范围暂无分镜可导出。"}

    act_filter = str(act or "").strip()
    scene_filter = str(scene or "").strip()
    scope_label = ""
    if act_filter and scene_filter:
        scope_label = f"{act_filter} · {scene_filter}"
    elif act_filter:
        scope_label = act_filter
    elif scene_filter:
        scope_label = scene_filter

    total_frames = sum(int(round(c["duration_sec"] * fps)) for c in vclips)
    xmeml = ET.Element("xmeml", version="5")
    seq = ET.SubElement(xmeml, "sequence", id=f"seq_{ep['id']}")
    seq_name = f"{proj['title']} - {ep['title']}"
    if scope_label:
        seq_name = f"{seq_name} - {scope_label}"
    ET.SubElement(seq, "name").text = seq_name
    ET.SubElement(seq, "duration").text = str(total_frames)
    rate = ET.SubElement(seq, "rate")
    ET.SubElement(rate, "timebase").text = str(fps)
    ET.SubElement(rate, "ntsc").text = "FALSE"

    tc = ET.SubElement(seq, "timecode")
    tc_rate = ET.SubElement(tc, "rate")
    ET.SubElement(tc_rate, "timebase").text = str(fps)
    ET.SubElement(tc_rate, "ntsc").text = "FALSE"
    ET.SubElement(tc, "string").text = "01:00:00:00"
    ET.SubElement(tc, "frame").text = str(3600 * fps)
    ET.SubElement(tc, "displayformat").text = "NDF"

    w, h, _ = _project_dims(proj)
    media = ET.SubElement(seq, "media")
    video = ET.SubElement(media, "video")
    vfmt = ET.SubElement(video, "format")
    vsc = ET.SubElement(vfmt, "samplecharacteristics")
    ET.SubElement(vsc, "width").text = str(w)
    ET.SubElement(vsc, "height").text = str(h)
    ET.SubElement(vsc, "pixelaspectratio").text = "square"
    vtrack = ET.SubElement(video, "track")

    cursor_f = 0
    linked_files = 0
    embedded_audio: list[dict[str, Any]] = []
    for c in vclips:
        in_f = max(0, int(round(c["trim_in_sec"] * fps)))
        out_f = max(in_f + 1, int(round(c["trim_out_sec"] * fps)))
        dur_f = out_f - in_f
        full_f = max(out_f, int(round(c["full_duration_sec"] * fps)))
        ci = ET.SubElement(vtrack, "clipitem", id=f"clip_{c['id']}")
        ET.SubElement(ci, "name").text = c["name"]
        ET.SubElement(ci, "duration").text = str(full_f)
        cr = ET.SubElement(ci, "rate")
        ET.SubElement(cr, "timebase").text = str(fps)
        ET.SubElement(cr, "ntsc").text = "FALSE"
        ET.SubElement(ci, "start").text = str(cursor_f)
        ET.SubElement(ci, "end").text = str(cursor_f + dur_f)
        ET.SubElement(ci, "in").text = str(in_f)
        ET.SubElement(ci, "out").text = str(out_f)

        if c["abs_path"]:
            linked_files += 1
            has_audio = _probe_has_audio(str(c["abs_path"]))
            f_el = ET.SubElement(ci, "file", id=f"file_{c['id']}")
            ET.SubElement(f_el, "name").text = c["abs_path"].name
            ET.SubElement(f_el, "pathurl").text = _path_to_file_url(c["abs_path"])
            fr = ET.SubElement(f_el, "rate")
            ET.SubElement(fr, "timebase").text = str(fps)
            ET.SubElement(fr, "ntsc").text = "FALSE"
            ET.SubElement(f_el, "duration").text = str(full_f)
            fm = ET.SubElement(f_el, "media")
            fv = ET.SubElement(fm, "video")
            ET.SubElement(fv, "duration").text = str(full_f)
            if has_audio:
                fa = ET.SubElement(fm, "audio")
                ET.SubElement(fa, "channelcount").text = "2"
                embedded_audio.append({
                    "clip_id": f"aclip_{c['id']}",
                    "file_id": f"file_{c['id']}",
                    "name": c["name"],
                    "abs_path": c["abs_path"],
                    "start": cursor_f,
                    "end": cursor_f + dur_f,
                    "in": in_f,
                    "out": out_f,
                    "duration": full_f,
                })
        cursor_f += dur_f

    acues = _collect_episode_audio_cues(proj, ep, vclips)
    if embedded_audio or acues:
        audio_el = ET.SubElement(media, "audio")
        afmt = ET.SubElement(audio_el, "format")
        asc = ET.SubElement(afmt, "samplecharacteristics")
        ET.SubElement(asc, "depth").text = "16"
        ET.SubElement(asc, "samplerate").text = "48000"

    if embedded_audio:
        etrack = ET.SubElement(audio_el, "track")
        for e in embedded_audio:
            aci = ET.SubElement(etrack, "clipitem", id=e["clip_id"])
            ET.SubElement(aci, "name").text = e["name"]
            ET.SubElement(aci, "duration").text = str(e["duration"])
            acr = ET.SubElement(aci, "rate")
            ET.SubElement(acr, "timebase").text = str(fps)
            ET.SubElement(acr, "ntsc").text = "FALSE"
            ET.SubElement(aci, "start").text = str(e["start"])
            ET.SubElement(aci, "end").text = str(e["end"])
            ET.SubElement(aci, "in").text = str(e["in"])
            ET.SubElement(aci, "out").text = str(e["out"])
            af = ET.SubElement(aci, "file", id=e["file_id"])
            ET.SubElement(af, "name").text = e["abs_path"].name
            ET.SubElement(af, "pathurl").text = _path_to_file_url(e["abs_path"])
            afr = ET.SubElement(af, "rate")
            ET.SubElement(afr, "timebase").text = str(fps)
            ET.SubElement(afr, "ntsc").text = "FALSE"
            ET.SubElement(af, "duration").text = str(e["duration"])
            afm = ET.SubElement(af, "media")
            afa = ET.SubElement(afm, "audio")
            ET.SubElement(afa, "channelcount").text = "2"
            st = ET.SubElement(aci, "sourcetrack")
            ET.SubElement(st, "mediatype").text = "audio"
            ET.SubElement(st, "trackindex").text = "1"

    if acues:
        by_role: dict[str, list[dict[str, Any]]] = {}
        for cue in acues:
            by_role.setdefault(cue["role"], []).append(cue)
        for role_name in ("dialogue", "sfx", "bgm"):
            role_cues = by_role.get(role_name) or []
            if not role_cues:
                continue
            atrack = ET.SubElement(audio_el, "track")
            for cue in role_cues:
                st_f = max(0, int(round(cue["start_sec"] * fps)))
                du_f = max(1, int(round(cue["duration_sec"] * fps)))
                aci = ET.SubElement(atrack, "clipitem", id=f"aclip_{cue['id']}")
                ET.SubElement(aci, "name").text = f"[{role_name.upper()}] {cue['title']}"
                ET.SubElement(aci, "duration").text = str(du_f)
                acr = ET.SubElement(aci, "rate")
                ET.SubElement(acr, "timebase").text = str(fps)
                ET.SubElement(acr, "ntsc").text = "FALSE"
                ET.SubElement(aci, "start").text = str(st_f)
                ET.SubElement(aci, "end").text = str(st_f + du_f)
                ET.SubElement(aci, "in").text = "0"
                ET.SubElement(aci, "out").text = str(du_f)
                af = ET.SubElement(aci, "file", id=f"afile_{cue['id']}")
                ET.SubElement(af, "name").text = cue["abs_path"].name
                ET.SubElement(af, "pathurl").text = _path_to_file_url(cue["abs_path"])
                afr = ET.SubElement(af, "rate")
                ET.SubElement(afr, "timebase").text = str(fps)
                ET.SubElement(afr, "ntsc").text = "FALSE"
                ET.SubElement(af, "duration").text = str(du_f)
                afm = ET.SubElement(af, "media")
                afa = ET.SubElement(afm, "audio")
                ET.SubElement(afa, "channelcount").text = "2"

    out_dir = _export_dir()
    safe_code = (ep.get("code") or "EP01").replace("/", "_").replace("\\", "_")
    scope_seg = _safe_export_name(scope_label, "") if scope_label else ""
    stamp = time.strftime("%Y%m%d_%H%M%S")
    name_parts = [safe_code, scope_seg, stamp, "resolve_premiere.xml"]
    filename = "_".join(p for p in name_parts if p)
    out_file = out_dir / filename
    ET.indent(xmeml, space="  ")
    xml_bytes = b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + ET.tostring(xmeml, encoding="utf-8")
    out_file.write_bytes(xml_bytes)

    return {
        "ok": True,
        "format": "fcp7_xml",
        "filename": filename,
        "subfolder": f"{OUTPUT_SUBDIR}/exports",
        "abs_path": str(out_file),
        "url": f"/view?filename={urllib.parse.quote(filename)}&subfolder={urllib.parse.quote(OUTPUT_SUBDIR + '/exports')}&type=output",
        "clip_count": len(vclips),
        "linked_files": linked_files,
        "hint": "在 DaVinci Resolve 中「文件 → 导入 → 时间线(XML)」，或在 Premiere Pro 中直接导入此 .xml 文件。",
    }


def export_cmx3600_edl(project_id: str, episode_id: str, fps: int = 24) -> dict[str, Any]:
    proj, ep, vclips = _collect_episode_clips(project_id, episode_id)
    if not vclips:
        return {"ok": False, "error": "当前剧集暂无分镜可导出。"}

    def _tc(sec: float) -> str:
        total_f = int(round(sec * fps))
        ff = total_f % fps
        s_tot = total_f // fps
        ss = s_tot % 60
        mm = (s_tot // 60) % 60
        hh = s_tot // 3600
        return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"

    lines = [
        f"TITLE: {proj['title']} - {ep['title']}",
        "FCM: NON-DROP FRAME",
        "",
    ]
    rec_cursor = 3600.0
    for idx, c in enumerate(vclips, start=1):
        dur = c["duration_sec"]
        reel = f"AX{idx:03d}"
        lines.append(
            f"{idx:03d}  {reel:<8} V     C        "
            f"{_tc(c['trim_in_sec'])} {_tc(c['trim_out_sec'])} {_tc(rec_cursor)} {_tc(rec_cursor + dur)}"
        )
        lines.append(f"* FROM CLIP NAME: {c['abs_path'].name if c['abs_path'] else c['title']}")
        lines.append("")
        rec_cursor += dur

    out_dir = _export_dir()
    safe_code = _safe_export_name(ep.get("code") or "EP01", "EP01", max_length=40)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    filename = f"{_safe_export_name(safe_code, 'EP01', 40)}_{stamp}_timeline.edl"
    out_file = out_dir / filename
    out_file.write_text("\n".join(lines), encoding="utf-8")

    return {
        "ok": True,
        "format": "edl",
        "filename": filename,
        "subfolder": f"{OUTPUT_SUBDIR}/exports",
        "abs_path": str(out_file),
        "url": f"/view?filename={urllib.parse.quote(filename)}&subfolder={urllib.parse.quote(OUTPUT_SUBDIR + '/exports')}&type=output",
        "clip_count": len(vclips),
        "hint": "通用 CMX 3600 EDL 已导出，可直接导入 Resolve / Premiere / Avid。",
    }


def export_jianying_draft(project_id: str, episode_id: str) -> dict[str, Any]:
    proj, ep, vclips = _collect_episode_clips(project_id, episode_id)
    if not vclips:
        return {"ok": False, "error": "当前剧集暂无分镜可导出。"}

    now_us = int(time.time() * 1_000_000)
    draft_id = uuid.uuid4().hex.upper()
    raw_name = f"{proj['title']}_{ep.get('code', 'EP01')}_{ep['title']}"
    draft_name = _safe_export_name(raw_name, "WaxaDraft", max_length=48)

    mat_videos = []
    v_segments = []
    cursor_us = 0
    linked = 0
    for c in vclips:
        dur_us = int(round(c["duration_sec"] * 1_000_000))
        in_us = int(round(c["trim_in_sec"] * 1_000_000))
        full_us = int(round(c["full_duration_sec"] * 1_000_000))
        if c["abs_path"]:
            linked += 1
            mid = uuid.uuid4().hex.upper()
            mat_videos.append({
                "id": mid,
                "type": "video" if c["kind"] == "video" else "photo",
                "path": str(c["abs_path"]),
                "material_name": c["abs_path"].name,
                "duration": full_us,
                "width": 1920,
                "height": 1080,
            })
            v_segments.append({
                "id": uuid.uuid4().hex.upper(),
                "material_id": mid,
                "source_timerange": {"start": in_us, "duration": dur_us},
                "target_timerange": {"start": cursor_us, "duration": dur_us},
                "speed": 1.0,
                "volume": 1.0,
                "visible": True,
            })
        cursor_us += dur_us

    mat_audios = []
    tracks: list[dict[str, Any]] = [
        {"id": uuid.uuid4().hex.upper(), "type": "video", "segments": v_segments}
    ]
    acues = _collect_episode_audio_cues(proj, ep, vclips)
    if acues:
        by_role: dict[str, list[dict[str, Any]]] = {}
        for cue in acues:
            by_role.setdefault(cue["role"], []).append(cue)
        for role_name in ("dialogue", "sfx", "bgm"):
            role_cues = by_role.get(role_name) or []
            if not role_cues:
                continue
            a_segments = []
            for cue in role_cues:
                st_us = int(round(cue["start_sec"] * 1_000_000))
                du_us = int(round(cue["duration_sec"] * 1_000_000))
                amid = uuid.uuid4().hex.upper()
                mat_audios.append({
                    "id": amid,
                    "type": "extract_music" if role_name == "bgm" else "sound",
                    "path": str(cue["abs_path"]),
                    "name": cue["title"],
                    "duration": du_us,
                })
                a_segments.append({
                    "id": uuid.uuid4().hex.upper(),
                    "material_id": amid,
                    "source_timerange": {"start": 0, "duration": du_us},
                    "target_timerange": {"start": st_us, "duration": du_us},
                    "speed": 1.0,
                    "volume": cue["volume"],
                    "visible": True,
                })
            tracks.append({"id": uuid.uuid4().hex.upper(), "type": "audio", "segments": a_segments})

    w, h, ratio = _project_dims(proj)
    draft_content = {
        "id": draft_id,
        "name": draft_name,
        "duration": cursor_us,
        "fps": 24.0,
        "canvas_config": {"width": w, "height": h, "ratio": ratio},
        "materials": {"videos": mat_videos, "audios": mat_audios, "texts": []},
        "tracks": tracks,
    }

    local_app = os.environ.get("LOCALAPPDATA", "")
    jy_root = Path(local_app) / "JianyingPro" / "User Data" / "Projects" / "com.lveditor.draft" if local_app else None
    exported_to_jy = False
    dest_dir: Path | None = None
    final_name = draft_name
    if jy_root and jy_root.exists():
        try:
            dest_dir, final_name = _reserve_new_directory(jy_root, draft_name)
            exported_to_jy = True
        except OSError:
            dest_dir = None
    if dest_dir is None:
        dest_dir, final_name = _reserve_new_directory(_export_dir(), f"{draft_name}_jianying")

    draft_content["name"] = final_name
    draft_meta = {
        "draft_id": draft_id,
        "draft_name": final_name,
        "draft_fold_path": str(dest_dir),
        "draft_root_path": str(dest_dir.parent),
        "tm_draft_create": now_us,
        "tm_draft_modified": now_us,
        "tm_duration": cursor_us,
    }
    try:
        content_text = json.dumps(draft_content, ensure_ascii=False, indent=2)
        meta_text = json.dumps(draft_meta, ensure_ascii=False, indent=2)
        content_tmp = dest_dir / ".draft_content.json.tmp"
        meta_tmp = dest_dir / ".draft_meta_info.json.tmp"
        content_tmp.write_text(content_text, encoding="utf-8")
        meta_tmp.write_text(meta_text, encoding="utf-8")
        os.replace(content_tmp, dest_dir / "draft_content.json")
        os.replace(meta_tmp, dest_dir / "draft_meta_info.json")
    except OSError as error:
        shutil.rmtree(dest_dir, ignore_errors=True)
        _common().log_exception("jianying_write", error)
        return {"ok": False, "error": "draft_write_failed", "message": "剪映草稿写入失败，请稍后重试。"}

    return {
        "ok": True,
        "format": "jianying",
        "draft_dir": str(dest_dir),
        "exported_to_jianying": exported_to_jy,
        "clip_count": len(vclips),
        "linked_files": linked,
        "hint": (
            f"已直接写入本机剪映草稿目录（{dest_dir}），打开剪映专业版即可在草稿箱看到！"
            if exported_to_jy
            else f"已生成剪映草稿文件夹（{dest_dir}），复制到剪映草稿目录即可打开。"
        ),
    }
