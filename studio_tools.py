"""Waxa Studio — Tools Registry (Workflow Scanner, Remote APIs & Priority Management)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import zlib
from typing import Any


def _db() -> Any:
    try:
        from . import studio_db
    except ImportError:  # standalone top-level import
        import studio_db  # type: ignore
    return studio_db


CAPABILITIES: list[dict[str, str]] = [
    {"id": "image_gen", "label": "图片生成", "short": "生图"},
    {"id": "image_edit", "label": "图片编辑", "short": "修图"},
    {"id": "video_gen", "label": "视频生成", "short": "生视频"},
    {"id": "video_edit", "label": "视频编辑", "short": "编视频"},
    {"id": "audio_gen", "label": "音频生成", "short": "音频"},
]

CAPABILITY_IDS = {c["id"] for c in CAPABILITIES}

_FOLDER_CAPABILITY_ALIASES: dict[str, str] = {
    "图片生成": "image_gen",
    "image_gen": "image_gen",
    "txt2img": "image_gen",
    "图片编辑": "image_edit",
    "image_edit": "image_edit",
    "img2img": "image_edit",
    "inpaint": "image_edit",
    "视频生成": "video_gen",
    "video_gen": "video_gen",
    "t2v": "video_gen",
    "i2v": "video_gen",
    "视频编辑": "video_edit",
    "video_edit": "video_edit",
    "v2v": "video_edit",
    "音频生成": "audio_gen",
    "audio_gen": "audio_gen",
    "audio": "audio_gen",
    "bgm": "audio_gen",
}

_BASE_MODEL_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bmoss\b|moss[-_]|pornmass|pornmoss", re.IGNORECASE), "Moss"),
    (re.compile(r"\bkrea[-_ ]?2\b|krea2", re.IGNORECASE), "Krea2"),
    (re.compile(r"\bflux\b|flux[._-]?1|flux[._-]?2", re.IGNORECASE), "Flux"),
    (re.compile(r"\bwan[-_ ]?2\.?\d?\b|wan2", re.IGNORECASE), "Wan"),
    (re.compile(r"\bsdxl\b|illustrious|pony|noobai", re.IGNORECASE), "SDXL"),
    (re.compile(r"\bltx\b|ltx[-_ ]?video", re.IGNORECASE), "LTX"),
    (re.compile(r"\bhunyuan\b", re.IGNORECASE), "Hunyuan"),
    (re.compile(r"\bqwen\b|qwen[-_ ]?image", re.IGNORECASE), "Qwen"),
    (re.compile(r"\bseedance\b", re.IGNORECASE), "Seedance"),
    (re.compile(r"\bsuno\b", re.IGNORECASE), "Suno"),
    (re.compile(r"\bminimax\b|hailuo", re.IGNORECASE), "MiniMax"),
]


def normalize_capability(raw: str, default: str = "image_gen") -> str:
    val = str(raw or "").strip()
    if val in CAPABILITY_IDS:
        return val
    return _FOLDER_CAPABILITY_ALIASES.get(val.lower(), _FOLDER_CAPABILITY_ALIASES.get(val, default))


def infer_base_model(text: str) -> str:
    s = str(text or "").strip()
    if not s:
        return ""
    for pat, label in _BASE_MODEL_PATTERNS:
        if pat.search(s):
            return label
    # Fall back to folder/stem hint if a checkpoint path like "Moss\\foo.safetensors" is present
    parts = re.split(r"[\\/]+", s)
    if len(parts) > 1 and parts[0].strip():
        return parts[0].strip()[:32]
    stem = os.path.splitext(parts[-1])[0].strip()
    return stem[:32] if stem else ""


def _read_png_text_chunks(file_path: str) -> dict[str, str]:
    """Read PNG tEXt / iTXt / zTXt metadata chunks without external dependencies."""
    out: dict[str, str] = {}
    try:
        with open(file_path, "rb") as fh:
            sig = fh.read(8)
            if sig != b"\x89PNG\r\n\x1a\n":
                return out
            while True:
                hdr = fh.read(8)
                if len(hdr) < 8:
                    break
                length, ctype = struct.unpack(">I4s", hdr)
                data = fh.read(length)
                fh.read(4)  # CRC
                if ctype == b"IEND":
                    break
                if ctype == b"tEXt" and b"\x00" in data:
                    k, v = data.split(b"\x00", 1)
                    out[k.decode("latin-1", "ignore")] = v.decode("utf-8", "ignore")
                elif ctype == b"zTXt" and b"\x00" in data:
                    k, rest = data.split(b"\x00", 1)
                    if len(rest) >= 2 and rest[0] == 0:
                        try:
                            out[k.decode("latin-1", "ignore")] = zlib.decompress(rest[1:]).decode("utf-8", "ignore")
                        except Exception:  # noqa: BLE001
                            pass
                elif ctype == b"iTXt" and b"\x00" in data:
                    k, rest = data.split(b"\x00", 1)
                    if len(rest) >= 2:
                        comp_flag = rest[0]
                        parts = rest[2:].split(b"\x00", 2)
                        if len(parts) == 3:
                            raw_txt = parts[2]
                            if comp_flag == 1:
                                try:
                                    raw_txt = zlib.decompress(raw_txt)
                                except Exception:  # noqa: BLE001
                                    continue
                            out[k.decode("latin-1", "ignore")] = raw_txt.decode("utf-8", "ignore")
    except OSError:
        pass
    return out


def _inspect_api_graph(graph: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Extract base_model and key node slots from a ComfyUI API-format graph."""
    base_candidates: list[str] = []
    slots: dict[str, list[dict[str, str]]] = {
        "prompts": [],
        "samplers": [],
        "loras": [],
        "waxa_loads": [],
        "waxa_saves": [],
        "image_loads": [],
    }
    for nid, node in graph.items():
        if not isinstance(node, dict):
            continue
        ctype = str(node.get("class_type") or "")
        inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
        title = str((node.get("_meta") or {}).get("title") or ctype)
        entry = {"node_id": str(nid), "class_type": ctype, "title": title}
        low = ctype.lower()
        for key in ("ckpt_name", "unet_name", "model_name", "diffusion_model", "checkpoint"):
            if inputs.get(key):
                base_candidates.append(str(inputs[key]))
        if "cliptextencode" in low or ("text" in low and "prompt" in title.lower()):
            slots["prompts"].append(entry)
        elif "ksampler" in low or "sampler" in low:
            slots["samplers"].append(entry)
        elif "lora" in low:
            slots["loras"].append(entry)
        elif ctype.startswith("WaxaLoad"):
            slots["waxa_loads"].append(entry)
        elif ctype.startswith("WaxaSave"):
            slots["waxa_saves"].append(entry)
        elif ctype in ("LoadImage", "LoadVideo", "LoadAudio"):
            slots["image_loads"].append(entry)

    base_model = ""
    for cand in base_candidates:
        inferred = infer_base_model(cand)
        if inferred:
            base_model = inferred
            break
    compact_slots = {k: v for k, v in slots.items() if v}
    return base_model, compact_slots


def _inspect_ui_graph(wf: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Best-effort base_model & slot summary from a ComfyUI UI-format workflow."""
    nodes = wf.get("nodes") if isinstance(wf.get("nodes"), list) else []
    base_candidates: list[str] = []
    slots: dict[str, list[dict[str, str]]] = {
        "prompts": [],
        "loras": [],
        "waxa_loads": [],
        "waxa_saves": [],
    }
    for n in nodes:
        if not isinstance(n, dict):
            continue
        ntype = str(n.get("type") or "")
        title = str(n.get("title") or ntype)
        entry = {"node_id": str(n.get("id") or ""), "class_type": ntype, "title": title}
        low = ntype.lower()
        wvals = n.get("widgets_values") if isinstance(n.get("widgets_values"), list) else []
        if any(k in low for k in ("checkpoint", "unet", "diffusionmodel")) and wvals:
            base_candidates.append(str(wvals[0] or ""))
        if "cliptextencode" in low:
            slots["prompts"].append(entry)
        elif "lora" in low:
            slots["loras"].append(entry)
        elif ntype.startswith("WaxaLoad"):
            slots["waxa_loads"].append(entry)
        elif ntype.startswith("WaxaSave"):
            slots["waxa_saves"].append(entry)
    base_model = ""
    for cand in base_candidates:
        inferred = infer_base_model(cand)
        if inferred:
            base_model = inferred
            break
    return base_model, {k: v for k, v in slots.items() if v}


def parse_workflow_file(file_path: str) -> dict[str, Any] | None:
    """Parse a ``.json`` or workflow-embedded ``.png`` into metadata & slot summary."""
    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".png":
        chunks = _read_png_text_chunks(file_path)
        prompt_raw = chunks.get("prompt") or ""
        wf_raw = chunks.get("workflow") or ""
        if not prompt_raw and not wf_raw:
            return None
        if prompt_raw:
            try:
                pobj = json.loads(prompt_raw)
                if isinstance(pobj, dict):
                    base_model, slots = _inspect_api_graph(pobj)
                    return {
                        "file_format": "png_embedded",
                        "api_ready": True,
                        "base_model": base_model,
                        "slots": slots,
                        "cover_path": os.path.abspath(file_path),
                    }
            except json.JSONDecodeError:
                pass
        if wf_raw:
            try:
                wobj = json.loads(wf_raw)
                if isinstance(wobj, dict):
                    base_model, slots = _inspect_ui_graph(wobj)
                    return {
                        "file_format": "ui_json",
                        "api_ready": False,
                        "base_model": base_model,
                        "slots": slots,
                        "cover_path": os.path.abspath(file_path),
                    }
            except json.JSONDecodeError:
                pass
        return None

    if ext == ".json":
        try:
            with open(file_path, "r", encoding="utf-8") as fh:
                obj = json.load(fh)
        except Exception:  # noqa: BLE001
            return None
        if not isinstance(obj, dict) or not obj:
            return None
        if isinstance(obj.get("nodes"), list) and "links" in obj:
            base_model, slots = _inspect_ui_graph(obj)
            return {
                "file_format": "ui_json",
                "api_ready": False,
                "base_model": base_model,
                "slots": slots,
                "cover_path": "",
            }
        # API format JSON has numeric/string node IDs with {"class_type": ...}
        if any(isinstance(v, dict) and "class_type" in v for v in obj.values()):
            base_model, slots = _inspect_api_graph(obj)
            return {
                "file_format": "api_json",
                "api_ready": True,
                "base_model": base_model,
                "slots": slots,
                "cover_path": "",
            }
    return None


def _mask_key(raw: str) -> tuple[bool, str]:
    key = str(raw or "").strip()
    if not key:
        return False, ""
    if len(key) <= 6:
        return True, "*" * len(key)
    return True, f"{key[:3]}...{key[-3:]}"


def _resolve_latest_asset_covers(rows: list[Any]) -> dict[str, dict[str, Any]]:
    """Find the most recently generated image/video asset for workflows without an explicit cover."""
    need = [
        dict(r)
        for r in rows
        if not str(r["cover_asset_id"] or "").strip()
        and not (str(r["cover_path"] or "").strip() and os.path.isfile(str(r["cover_path"] or "")))
    ]
    if not need:
        return {}
    try:
        try:
            from . import assets_query  # type: ignore
        except ImportError:
            import assets_query  # type: ignore
        res = assets_query.query_assets(source="output", limit=200, sort="newest")
        items = res.get("items") or []
    except Exception:  # noqa: BLE001
        return {}
    media_items = [
        a for a in items
        if isinstance(a, dict)
        and str(a.get("kind") or "").lower() in ("image", "video")
        and (a.get("thumb_url") or a.get("url"))
    ]
    if not media_items:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for wf in need:
        wf_id = str(wf["id"])
        base = str(wf.get("base_model") or "").strip().lower()
        name = str(wf.get("name") or "").strip().lower()
        cap = str(wf.get("capability") or "").strip().lower()
        want_kind = "video" if cap in ("video_gen", "video_edit") else ("image" if cap in ("image_gen", "image_edit") else "")
        matched = None
        for a in media_items:
            if want_kind and str(a.get("kind") or "").lower() != want_kind:
                continue
            hay = " ".join([
                str(a.get("resources") or ""),
                str(a.get("name") or ""),
                " ".join(a.get("tags") or []) if isinstance(a.get("tags"), list) else str(a.get("tags") or ""),
                json.dumps(a.get("user_metadata") or {}, ensure_ascii=False) if isinstance(a.get("user_metadata"), dict) else "",
            ]).lower()
            if (base and base in hay) or (name and len(name) >= 3 and name in hay):
                matched = a
                break
        if matched:
            out[wf_id] = matched
    return out


def _row_to_tool_dict(
    row: Any,
    *,
    cover_media_map: dict[str, dict[str, Any]] | None = None,
    fallback_covers: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    d = dict(row)
    has_key, key_hint = _mask_key(d.pop("api_key_enc", ""))
    slots = {}
    default_params = {}
    try:
        slots = json.loads(d.pop("slots_json", "{}") or "{}")
    except Exception:  # noqa: BLE001
        slots = {}
    try:
        default_params = json.loads(d.pop("default_params_json", "{}") or "{}")
    except Exception:  # noqa: BLE001
        default_params = {}
    cover_asset_id = str(d.get("cover_asset_id") or "").strip()
    cover_path = str(d.get("cover_path") or "")
    has_file_cover = bool(cover_path and os.path.isfile(cover_path))
    cover_url = ""
    cover_kind = ""
    cover_is_auto = False
    if cover_asset_id and cover_media_map and cover_asset_id in cover_media_map:
        m = cover_media_map[cover_asset_id]
        if m and not m.get("missing"):
            cover_kind = str(m.get("kind") or "")
            cover_url = str(m.get("thumb_url") or m.get("url") or "") if cover_kind == "video" else str(m.get("url") or "")
    if not cover_url and has_file_cover:
        cover_url = f"/waxa/tools/cover?id={d['id']}"
        cover_kind = "image"
    if not cover_url and fallback_covers and d["id"] in fallback_covers:
        fm = fallback_covers[d["id"]]
        cover_kind = str(fm.get("kind") or "")
        cover_url = str(fm.get("thumb_url") or fm.get("url") or "") if cover_kind == "video" else str(fm.get("url") or "")
        cover_is_auto = bool(cover_url)
    has_cover = bool(cover_url)
    return {
        **d,
        "enabled": bool(d.get("enabled")),
        "priority": int(d.get("priority") or 100),
        "slots": slots if isinstance(slots, dict) else {},
        "default_params": default_params if isinstance(default_params, dict) else {},
        "has_key": has_key,
        "key_hint": key_hint,
        "cover_asset_id": cover_asset_id,
        "has_cover": has_cover,
        "cover_url": cover_url,
        "cover_kind": cover_kind,
        "cover_is_auto": cover_is_auto,
    }


def get_tools_settings() -> dict[str, Any]:
    defaults = {
        "workflow_root": "",
        "lora_root": "",
        "auto_scan_on_start": "1",
        "last_scan_at": "",
    }
    with _db().connect() as conn:
        for r in conn.execute("SELECT key, value FROM tools_settings").fetchall():
            defaults[str(r["key"])] = str(r["value"] or "")
    return {
        "workflow_root": defaults["workflow_root"],
        "lora_root": defaults["lora_root"],
        "auto_scan_on_start": defaults["auto_scan_on_start"] != "0",
        "last_scan_at": defaults["last_scan_at"],
    }


def save_tools_settings(payload: dict[str, Any]) -> dict[str, Any]:
    updates: dict[str, str] = {}
    if "workflow_root" in payload:
        updates["workflow_root"] = str(payload.get("workflow_root") or "").strip()
    if "lora_root" in payload:
        updates["lora_root"] = str(payload.get("lora_root") or "").strip()
    if "auto_scan_on_start" in payload:
        updates["auto_scan_on_start"] = "1" if payload.get("auto_scan_on_start") else "0"
    if updates:
        with _db().connect() as conn:
            for k, v in updates.items():
                conn.execute(
                    "INSERT INTO tools_settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, v),
                )
    return get_tools_settings()


def list_tools_workflows(
    *,
    capability: str = "",
    include_disabled: bool = True,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if capability and capability != "all":
        clauses.append("capability = ?")
        params.append(normalize_capability(capability))
    if not include_disabled:
        clauses.append("enabled = 1")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _db().connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM tools_workflows {where} "
            "ORDER BY capability ASC, priority ASC, created_at ASC",
            params,
        ).fetchall()
    cover_ids = list({str(r["cover_asset_id"] or "").strip() for r in rows if str(r["cover_asset_id"] or "").strip()})
    cover_media_map = _db().resolve_media_map(cover_ids) if cover_ids else {}
    fallback_covers = _resolve_latest_asset_covers(rows)
    return [
        _row_to_tool_dict(r, cover_media_map=cover_media_map, fallback_covers=fallback_covers)
        for r in rows
    ]


def get_tool_cover_path(tool_id: str) -> str:
    tid = str(tool_id or "").strip()
    if not tid:
        return ""
    with _db().connect() as conn:
        row = conn.execute(
            "SELECT cover_asset_id, cover_path, file_path FROM tools_workflows WHERE id = ?",
            (tid,),
        ).fetchone()
    if not row:
        return ""
    cid = str(row["cover_asset_id"] or "").strip()
    if cid:
        m = _db().resolve_media_map([cid]).get(cid)
        if m and not m.get("missing"):
            p = str(m.get("path") or "")
            if p and os.path.isfile(p) and os.path.splitext(p)[1].lower() in (".png", ".jpg", ".jpeg", ".webp"):
                return p
    for p in (row["cover_path"], row["file_path"]):
        if p and os.path.splitext(str(p))[1].lower() in (".png", ".jpg", ".jpeg", ".webp"):
            if os.path.isfile(str(p)):
                return str(p)
    return ""


def scan_workflows_directory(root_dir: str | None = None) -> dict[str, Any]:
    """Scan ``workflow_root`` subfolders for ``.json`` and workflow-embedded ``.png`` files."""
    cfg = get_tools_settings()
    target_root = str(root_dir if root_dir is not None else cfg["workflow_root"] or "").strip()
    if not target_root or not os.path.isdir(target_root):
        return {
            "ok": False,
            "error": "workflow_root_missing",
            "workflow_root": target_root,
            "scanned": 0,
            "added": 0,
            "updated": 0,
            "removed": 0,
        }

    found_by_path: dict[str, dict[str, Any]] = {}
    for entry_name in sorted(os.listdir(target_root)):
        sub = os.path.join(target_root, entry_name)
        if not os.path.isdir(sub):
            continue
        cap = _FOLDER_CAPABILITY_ALIASES.get(entry_name) or _FOLDER_CAPABILITY_ALIASES.get(entry_name.lower())
        if not cap:
            continue
        for rdir, _dirs, files in os.walk(sub):
            for fname in sorted(files):
                ext = os.path.splitext(fname)[1].lower()
                if ext not in (".json", ".png"):
                    continue
                full = os.path.abspath(os.path.join(rdir, fname))
                parsed = parse_workflow_file(full)
                if not parsed:
                    continue
                try:
                    mtime_ns = os.stat(full).st_mtime_ns
                except OSError:
                    mtime_ns = 0
                norm_key = os.path.normcase(full)
                found_by_path[norm_key] = {
                    "capability": cap,
                    "name": os.path.splitext(fname)[0].strip()[:120],
                    "file_path": full,
                    "file_format": parsed["file_format"],
                    "base_model": parsed["base_model"],
                    "cover_path": parsed["cover_path"],
                    "slots": parsed["slots"],
                    "mtime_ns": mtime_ns,
                }

    now = _db()._now()
    added = 0
    updated = 0
    removed = 0
    with _db().connect() as conn:
        existing_rows = conn.execute(
            "SELECT * FROM tools_workflows WHERE source_kind = 'comfyui'"
        ).fetchall()
        existing_by_path = {
            os.path.normcase(os.path.abspath(str(r["file_path"]))): dict(r)
            for r in existing_rows
            if r["file_path"]
        }
        max_prio_by_cap: dict[str, int] = {}
        for r in conn.execute(
            "SELECT capability, COALESCE(MAX(priority), 0) AS mp FROM tools_workflows GROUP BY capability"
        ).fetchall():
            max_prio_by_cap[str(r["capability"])] = int(r["mp"] or 0)

        for norm_key, item in found_by_path.items():
            ex = existing_by_path.get(norm_key)
            if ex is None:
                cap = item["capability"]
                prio = max_prio_by_cap.get(cap, 0) + 10
                max_prio_by_cap[cap] = prio
                wid = "wf_" + hashlib.sha1(norm_key.encode("utf-8")).hexdigest()[:12]
                conn.execute(
                    """INSERT INTO tools_workflows
                       (id, capability, source_kind, name, file_path, file_format, base_model, cover_path,
                        summary, slots_json, priority, enabled, mtime_ns, created_at, updated_at)
                       VALUES (?, ?, 'comfyui', ?, ?, ?, ?, ?, '', ?, ?, 1, ?, ?, ?)""",
                    (
                        wid,
                        cap,
                        item["name"],
                        item["file_path"],
                        item["file_format"],
                        item["base_model"],
                        item["cover_path"],
                        json.dumps(item["slots"], ensure_ascii=False),
                        prio,
                        item["mtime_ns"],
                        now,
                        now,
                    ),
                )
                added += 1
            else:
                if int(ex.get("mtime_ns") or 0) != item["mtime_ns"] or ex.get("capability") != item["capability"]:
                    base_model = item["base_model"] or str(ex.get("base_model") or "")
                    cover_path = str(ex.get("cover_path") or "") or item["cover_path"]
                    conn.execute(
                        """UPDATE tools_workflows
                           SET capability = ?, file_format = ?, base_model = ?, cover_path = ?,
                               slots_json = ?, mtime_ns = ?, updated_at = ?
                           WHERE id = ?""",
                        (
                            item["capability"],
                            item["file_format"],
                            base_model,
                            cover_path,
                            json.dumps(item["slots"], ensure_ascii=False),
                            item["mtime_ns"],
                            now,
                            ex["id"],
                        ),
                    )
                    updated += 1

        for norm_key, ex in existing_by_path.items():
            if norm_key not in found_by_path and not os.path.isfile(str(ex["file_path"])):
                conn.execute("DELETE FROM tools_workflows WHERE id = ?", (ex["id"],))
                removed += 1

        conn.execute(
            "INSERT INTO tools_settings (key, value) VALUES ('last_scan_at', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (now,),
        )

    return {
        "ok": True,
        "workflow_root": target_root,
        "scanned": len(found_by_path),
        "added": added,
        "updated": updated,
        "removed": removed,
        "last_scan_at": now,
    }


def save_tool_entry(payload: dict[str, Any]) -> dict[str, Any]:
    """Create a Remote API / External App or update an existing tool/workflow entry."""
    now = _db()._now()
    tid = str(payload.get("id") or "").strip()
    cap = normalize_capability(str(payload.get("capability") or "image_gen"))
    name = str(payload.get("name") or "").strip()[:120]
    base_model = str(payload.get("base_model") or "").strip()[:60]
    summary = str(payload.get("summary") or "").strip()[:500]
    enabled = 1 if payload.get("enabled", True) else 0
    default_params = payload.get("default_params") if isinstance(payload.get("default_params"), dict) else None

    with _db().connect() as conn:
        existing = conn.execute("SELECT * FROM tools_workflows WHERE id = ?", (tid,)).fetchone() if tid else None
        if existing:
            ex = dict(existing)
            new_key = str(payload.get("api_key") or "").strip()
            api_key_val = new_key if new_key else str(ex.get("api_key_enc") or "")
            dparams = (
                json.dumps(default_params, ensure_ascii=False)
                if default_params is not None
                else str(ex.get("default_params_json") or "{}")
            )
            cap_val = (
                normalize_capability(str(payload.get("capability") or "image_gen"))
                if "capability" in payload
                else str(ex.get("capability") or "image_gen")
            )
            name_val = str(payload.get("name") or "").strip()[:120] if "name" in payload else str(ex.get("name") or "")
            base_val = str(payload.get("base_model") or "").strip()[:60] if "base_model" in payload else str(ex.get("base_model") or "")
            sum_val = str(payload.get("summary") or "").strip()[:500] if "summary" in payload else str(ex.get("summary") or "")
            enabled_val = (1 if payload.get("enabled") else 0) if "enabled" in payload else int(ex.get("enabled") if ex.get("enabled") is not None else 1)
            conn.execute(
                """UPDATE tools_workflows
                   SET capability = ?, name = ?, base_model = ?, summary = ?, enabled = ?,
                       endpoint_url = ?, api_provider = ?, api_model = ?, api_key_enc = ?,
                       default_params_json = ?, cover_path = ?, cover_asset_id = ?, updated_at = ?
                   WHERE id = ?""",
                (
                    cap_val,
                    name_val or ex["name"],
                    base_val,
                    sum_val,
                    enabled_val,
                    str(payload.get("endpoint_url") if "endpoint_url" in payload else ex["endpoint_url"]).strip(),
                    str(payload.get("api_provider") if "api_provider" in payload else ex["api_provider"]).strip(),
                    str(payload.get("api_model") if "api_model" in payload else ex["api_model"]).strip(),
                    api_key_val,
                    dparams,
                    str(payload.get("cover_path") if "cover_path" in payload else ex["cover_path"]).strip(),
                    str(payload.get("cover_asset_id") if "cover_asset_id" in payload else ex.get("cover_asset_id") or "").strip(),
                    now,
                    tid,
                ),
            )
            row = conn.execute("SELECT * FROM tools_workflows WHERE id = ?", (tid,)).fetchone()
            cid = str(row["cover_asset_id"] or "").strip() if row else ""
            cmm = _db().resolve_media_map([cid]) if cid else {}
            return _row_to_tool_dict(row, cover_media_map=cmm)

        if not name:
            raise ValueError("name_required")
        source_kind = str(payload.get("source_kind") or "remote_api").strip()
        if source_kind not in ("remote_api", "external_app", "comfyui"):
            source_kind = "remote_api"
        new_id = _db()._new_id("api" if source_kind == "remote_api" else "wf")
        mp = conn.execute(
            "SELECT COALESCE(MAX(priority), 0) FROM tools_workflows WHERE capability = ?",
            (cap,),
        ).fetchone()[0]
        prio = int(mp or 0) + 10
        conn.execute(
            """INSERT INTO tools_workflows
               (id, capability, source_kind, name, file_path, file_format, base_model, cover_path, cover_asset_id,
                summary, slots_json, endpoint_url, api_provider, api_model, api_key_enc,
                default_params_json, priority, enabled, mtime_ns, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
            (
                new_id,
                cap,
                source_kind,
                name,
                str(payload.get("file_path") or "").strip(),
                "remote" if source_kind == "remote_api" else str(payload.get("file_format") or "api_json"),
                base_model,
                str(payload.get("cover_path") or "").strip(),
                str(payload.get("cover_asset_id") or "").strip(),
                summary,
                str(payload.get("endpoint_url") or "").strip(),
                str(payload.get("api_provider") or "").strip(),
                str(payload.get("api_model") or "").strip(),
                str(payload.get("api_key") or "").strip(),
                json.dumps(default_params or {}, ensure_ascii=False),
                prio,
                enabled,
                now,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM tools_workflows WHERE id = ?", (new_id,)).fetchone()
        cid = str(row["cover_asset_id"] or "").strip() if row else ""
        cmm = _db().resolve_media_map([cid]) if cid else {}
        return _row_to_tool_dict(row, cover_media_map=cmm)


def reorder_tools(capability: str, ordered_ids: list[str]) -> bool:
    cap = normalize_capability(capability)
    clean_ids = [str(i).strip() for i in (ordered_ids or []) if str(i).strip()]
    if not clean_ids:
        return False
    now = _db()._now()
    with _db().connect() as conn:
        for idx, tid in enumerate(clean_ids, start=1):
            conn.execute(
                "UPDATE tools_workflows SET priority = ?, updated_at = ? WHERE id = ? AND capability = ?",
                (idx * 10, now, tid, cap),
            )
    return True


def delete_tool_entry(tool_id: str) -> bool:
    tid = str(tool_id or "").strip()
    if not tid:
        return False
    with _db().connect() as conn:
        cur = conn.execute("DELETE FROM tools_workflows WHERE id = ?", (tid,))
        return cur.rowcount > 0


def startup_auto_scan() -> dict[str, Any] | None:
    """Scan configured workflow directory on startup when enabled."""
    try:
        cfg = get_tools_settings()
        if cfg.get("auto_scan_on_start") and cfg.get("workflow_root") and os.path.isdir(cfg["workflow_root"]):
            return scan_workflows_directory(cfg["workflow_root"])
    except Exception:  # noqa: BLE001
        pass
    return None


# ------------------------------------------------------------------ Phase 2: LoRA Scanner, Scope Bindings & Character Recipes

LORA_CATEGORIES: list[dict[str, Any]] = [
    {"id": "action", "label": "Action · 动作辅助增强"},
    {"id": "art", "label": "Art · 绘画艺术风格"},
    {"id": "characters", "label": "Characters · 角色"},
    {"id": "edit", "label": "Edit · 编辑增强"},
    {"id": "nsfw", "label": "NSFW · 身体与成人"},
    {"id": "realistic", "label": "Realistic · 写实风格"},
    {"id": "semi_realistic", "label": "Semi-Realistic · 半写实风格"},
    {"id": "turbo", "label": "Turbo · 加速 LoRA"},
]

_LORA_CAT_ALIASES: dict[str, str] = {
    "action": "action",
    "动作": "action",
    "动作辅助": "action",
    "动作辅助增强": "action",
    "pose": "action",
    "art": "art",
    "绘画艺术风格": "art",
    "绘画": "art",
    "艺术": "art",
    "动漫": "art",
    "anime": "art",
    "插画": "art",
    "illustration": "art",
    "传统绘画": "art",
    "characters": "characters",
    "character": "characters",
    "char": "characters",
    "角色": "characters",
    "edit": "edit",
    "编辑": "edit",
    "编辑增强": "edit",
    "nsfw": "nsfw",
    "body": "nsfw",
    "人体": "nsfw",
    "人体增强": "nsfw",
    "身体": "nsfw",
    "realistic": "realistic",
    "写实": "realistic",
    "写实风格": "realistic",
    "semi-realistic": "semi_realistic",
    "semi_realistic": "semi_realistic",
    "semi": "semi_realistic",
    "半写实": "semi_realistic",
    "半写实风格": "semi_realistic",
    "3dcg": "semi_realistic",
    "3d": "semi_realistic",
    "cg": "semi_realistic",
    "turbo": "turbo",
    "加速": "turbo",
    "加速lora": "turbo",
    "accel": "turbo",
    "lightning": "turbo",
    "lcm": "turbo",
}


def _read_safetensors_meta(file_path: str) -> dict[str, Any]:
    """Read only the JSON header of a ``.safetensors`` file without loading tensor data."""
    if os.path.splitext(file_path)[1].lower() != ".safetensors":
        return {}
    try:
        with open(file_path, "rb") as fh:
            hdr_len = struct.unpack("<Q", fh.read(8))[0]
            if hdr_len <= 0 or hdr_len > 8 * 1024 * 1024:
                return {}
            raw = fh.read(hdr_len)
        obj = json.loads(raw.decode("utf-8", "ignore"))
        meta = obj.get("__metadata__") if isinstance(obj, dict) else None
        return meta if isinstance(meta, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


_LORA_COVER_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif")


def _find_lora_cover_path(file_path: str, meta_preview_url: str = "") -> str:
    stem = os.path.splitext(file_path)[0]
    for suffix in (
        *_LORA_COVER_EXTS,
        *[f".preview{ext}" for ext in (".png", ".jpg", ".jpeg", ".webp")],
    ):
        cand = stem + suffix
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    pv = str(meta_preview_url or "").strip()
    if pv and not pv.startswith(("http://", "https://")) and os.path.isfile(pv):
        return os.path.abspath(pv)
    return ""


def _read_sidecar_lora_info(file_path: str) -> tuple[str, str, dict[str, Any]]:
    """Check sibling ``.metadata.json``, ``.civitai.info`` or ``.json`` for baseModel, trainedWords & metadata."""
    stem = os.path.splitext(file_path)[0]
    base_res = ""
    trig_res = ""
    extra: dict[str, Any] = {}
    for suffix in (".metadata.json", ".civitai.info", ".json"):
        cand = stem + suffix
        if not os.path.isfile(cand):
            continue
        try:
            with open(cand, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                continue
            civ = data.get("civitai") if isinstance(data.get("civitai"), dict) else {}
            raw_base = str(
                data.get("baseModel") or data.get("base_model") or civ.get("baseModel") or ""
            ).strip()
            if raw_base.lower() in ("unknown", "none", "null", "-"):
                raw_base = ""
            if raw_base and not base_res:
                base_res = infer_base_model(raw_base) or raw_base
            words = (
                data.get("trainedWords")
                or data.get("trigger_words")
                or civ.get("trainedWords")
                or []
            )
            if isinstance(words, list):
                t = ", ".join(str(w).strip() for w in words if str(w).strip())
            else:
                t = str(words or "").strip()
            if t and not trig_res:
                trig_res = t
            if not extra:
                desc = str(data.get("modelDescription") or data.get("description") or "").strip()
                if desc:
                    desc = re.sub(r"<[^>]+>", " ", desc)
                    desc = re.sub(r"\s+", " ", desc).strip()[:400]
                tags = data.get("tags") if isinstance(data.get("tags"), list) else []
                extra = {
                    "model_name": str(data.get("model_name") or data.get("file_name") or "").strip(),
                    "notes": str(data.get("notes") or "").strip()[:300],
                    "description": desc,
                    "tags": [str(tg).strip() for tg in tags if str(tg).strip()][:12],
                    "preview_url": str(data.get("preview_url") or "").strip(),
                    "usage_tips": str(data.get("usage_tips") or "").strip()[:200],
                }
                extra = {k: v for k, v in extra.items() if v}
        except Exception:  # noqa: BLE001
            continue
    return base_res, trig_res, extra


def _classify_lora_relpath(rel_path: str) -> tuple[str, str]:
    parts = [p.strip() for p in re.split(r"[\\/]+", rel_path) if p.strip()]
    cat = "other"
    for seg in parts[:-1]:
        low = seg.lower().replace(" ", "")
        if seg in _LORA_CAT_ALIASES:
            cat = _LORA_CAT_ALIASES[seg]
        elif seg.lower() in _LORA_CAT_ALIASES:
            cat = _LORA_CAT_ALIASES[seg.lower()]
        elif low in _LORA_CAT_ALIASES:
            cat = _LORA_CAT_ALIASES[low]
    return cat, ""


def _parse_lora_roots(raw_value: str | None) -> list[str]:
    raw = str(raw_value or "").strip()
    if not raw:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[\r\n;]+", raw):
        p = part.strip().strip('"').strip("'").strip()
        if not p:
            continue
        abs_p = os.path.abspath(p)
        nk = os.path.normcase(abs_p)
        if nk not in seen and os.path.isdir(abs_p):
            seen.add(nk)
            out.append(abs_p)
    return out


def _default_lora_root() -> str:
    try:
        import folder_paths  # type: ignore

        paths = folder_paths.get_folder_paths("loras")
        valid = [os.path.abspath(p) for p in (paths or []) if p and os.path.isdir(p)]
        if valid:
            return "\n".join(valid)
    except Exception:  # noqa: BLE001
        pass
    return ""


def scan_loras_directory(lora_root: str | None = None) -> dict[str, Any]:
    """Scan one or more LoRA root directories into ``tools_loras`` with cover & metadata."""
    cfg = get_tools_settings()
    raw_root = str(lora_root if lora_root is not None else cfg.get("lora_root") or "").strip()
    if not raw_root:
        raw_root = _default_lora_root()
    roots = _parse_lora_roots(raw_root)
    if not roots:
        return {
            "ok": False,
            "error": "lora_root_missing",
            "lora_root": raw_root,
            "scanned": 0,
            "added": 0,
            "updated": 0,
            "removed": 0,
        }

    multi_root = len(roots) > 1
    found: dict[str, dict[str, Any]] = {}
    for abs_root in roots:
        root_tag = os.path.basename(abs_root.rstrip("\\/")) or abs_root
        for rdir, _dirs, files in os.walk(abs_root):
            for fname in sorted(files):
                if os.path.splitext(fname)[1].lower() not in (".safetensors", ".ckpt", ".pt"):
                    continue
                full = os.path.abspath(os.path.join(rdir, fname))
                rel = os.path.relpath(full, abs_root).replace("\\", "/")
                cat, sub = _classify_lora_relpath(rel)
                rel_disp = f"[{root_tag}]/{rel}" if multi_root else rel
                try:
                    mtime_ns = os.stat(full).st_mtime_ns
                except OSError:
                    mtime_ns = 0
                found[os.path.normcase(full)] = {
                    "name": os.path.splitext(fname)[0].strip()[:120],
                    "file_path": full,
                    "rel_path": rel_disp,
                    "raw_rel_path": rel,
                    "category": cat,
                    "sub_category": sub,
                    "mtime_ns": mtime_ns,
                }

    now = _db()._now()
    added = 0
    updated = 0
    removed = 0
    with _db().connect() as conn:
        existing_by_path = {
            os.path.normcase(os.path.abspath(str(r["file_path"]))): dict(r)
            for r in conn.execute("SELECT * FROM tools_loras").fetchall()
            if r["file_path"]
        }
        for norm_key, item in found.items():
            side_base, trig, extra_meta = _read_sidecar_lora_info(item["file_path"])
            cover_path = _find_lora_cover_path(
                item["file_path"],
                str(extra_meta.get("preview_url") or ""),
            )
            meta_json_str = json.dumps(extra_meta, ensure_ascii=False)
            ex = existing_by_path.get(norm_key)
            if (
                ex is not None
                and int(ex.get("mtime_ns") or 0) == item["mtime_ns"]
                and ex.get("category") == item["category"]
                and ex.get("sub_category") == item["sub_category"]
                and str(ex.get("rel_path") or "") == item["rel_path"]
                and str(ex.get("cover_path") or "") == cover_path
                and str(ex.get("meta_json") or "{}") == meta_json_str
            ):
                continue
            meta = _read_safetensors_meta(item["file_path"])
            meta_base = infer_base_model(
                str(meta.get("ss_base_model_version") or meta.get("modelspec.architecture") or "")
            )
            base_model = side_base or meta_base or infer_base_model(item["raw_rel_path"])
            if ex is None:
                lid = "lora_" + hashlib.sha1(norm_key.encode("utf-8")).hexdigest()[:12]
                conn.execute(
                    """INSERT INTO tools_loras
                       (id, name, file_path, rel_path, category, sub_category, base_model, trigger_words, cover_path, meta_json, mtime_ns, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        lid,
                        item["name"],
                        item["file_path"],
                        item["rel_path"],
                        item["category"],
                        item["sub_category"],
                        base_model,
                        trig,
                        cover_path,
                        meta_json_str,
                        item["mtime_ns"],
                        now,
                    ),
                )
                added += 1
            else:
                conn.execute(
                    """UPDATE tools_loras
                       SET name = ?, rel_path = ?, category = ?, sub_category = ?,
                           base_model = ?, trigger_words = ?, cover_path = ?, meta_json = ?, mtime_ns = ?, updated_at = ?
                       WHERE id = ?""",
                    (
                        item["name"],
                        item["rel_path"],
                        item["category"],
                        item["sub_category"],
                        base_model or str(ex.get("base_model") or ""),
                        trig or str(ex.get("trigger_words") or ""),
                        cover_path,
                        meta_json_str,
                        item["mtime_ns"],
                        now,
                        ex["id"],
                    ),
                )
                updated += 1
        for norm_key, ex in existing_by_path.items():
            if norm_key not in found and not os.path.isfile(str(ex["file_path"])):
                conn.execute("DELETE FROM tools_loras WHERE id = ?", (ex["id"],))
                removed += 1

    return {
        "ok": True,
        "lora_root": "\n".join(roots),
        "roots": roots,
        "scanned": len(found),
        "added": added,
        "updated": updated,
        "removed": removed,
    }


def _row_to_lora_dict(row: Any) -> dict[str, Any]:
    d = dict(row)
    cover_path = str(d.get("cover_path") or "").strip()
    has_cover = bool(cover_path and os.path.isfile(cover_path))
    ext = os.path.splitext(cover_path)[1].lower()
    cover_kind = "video" if ext in (".mp4", ".webm", ".mov", ".mkv") else ("image" if has_cover else "")
    meta_obj = {}
    try:
        parsed = json.loads(d.pop("meta_json", "{}") or "{}")
        if isinstance(parsed, dict):
            meta_obj = parsed
    except Exception:  # noqa: BLE001
        meta_obj = {}
    return {
        **d,
        "meta": meta_obj,
        "has_cover": has_cover,
        "cover_kind": cover_kind,
        "cover_url": f"/waxa/tools/lora_cover?id={d['id']}" if has_cover else "",
    }


def get_lora_cover_path(lora_id: str) -> str:
    lid = str(lora_id or "").strip()
    if not lid:
        return ""
    with _db().connect() as conn:
        row = conn.execute(
            "SELECT cover_path, file_path FROM tools_loras WHERE id = ?",
            (lid,),
        ).fetchone()
    if not row:
        return ""
    cp = str(row["cover_path"] or "").strip()
    if cp and os.path.isfile(cp):
        return cp
    fp = str(row["file_path"] or "").strip()
    return _find_lora_cover_path(fp) if fp else ""


def list_tools_loras(
    *,
    category: str = "",
    sub_category: str = "",
    base_model: str = "",
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if category and category != "all":
        raw_cat = str(category).strip()
        norm_cat = _LORA_CAT_ALIASES.get(raw_cat.lower().replace(" ", ""), _LORA_CAT_ALIASES.get(raw_cat.lower(), raw_cat))
        clauses.append("category = ?")
        params.append(norm_cat)
    if sub_category and sub_category != "all":
        clauses.append("sub_category = ?")
        params.append(str(sub_category).strip())
    if base_model and base_model != "all":
        clauses.append("LOWER(base_model) = LOWER(?)")
        params.append(str(base_model).strip())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _db().connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM tools_loras {where} ORDER BY category ASC, sub_category ASC, name ASC",
            params,
        ).fetchall()
    return [_row_to_lora_dict(r) for r in rows]


def _json_arr(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    try:
        val = json.loads(raw or "[]")
        return val if isinstance(val, list) else []
    except Exception:  # noqa: BLE001
        return []


def get_scope_bindings(scope_type: str, scope_id: str = "") -> dict[str, dict[str, Any]]:
    st = str(scope_type or "global").strip().lower()
    sid = "" if st == "global" else str(scope_id or "").strip()
    out: dict[str, dict[str, Any]] = {}
    with _db().connect() as conn:
        rows = conn.execute(
            "SELECT * FROM tools_bindings WHERE scope_type = ? AND scope_id = ?",
            (st, sid),
        ).fetchall()
    for r in rows:
        d = dict(r)
        out[str(d["capability"])] = {
            "scope_type": st,
            "scope_id": sid,
            "capability": str(d["capability"]),
            "workflow_id": str(d.get("workflow_id") or ""),
            "accel_loras": _json_arr(d.get("accel_loras_json")),
            "style_loras": _json_arr(d.get("style_loras_json")),
            "func_loras": _json_arr(d.get("func_loras_json")),
            "updated_at": str(d.get("updated_at") or ""),
        }
    return out


def save_scope_binding(payload: dict[str, Any]) -> dict[str, Any]:
    st = str(payload.get("scope_type") or "global").strip().lower()
    if st not in ("global", "project", "episode"):
        raise ValueError("invalid_scope_type")
    sid = "" if st == "global" else str(payload.get("scope_id") or "").strip()
    if st != "global" and not sid:
        raise ValueError("scope_id_required")
    cap = normalize_capability(str(payload.get("capability") or "image_gen"))
    wf_id = str(payload.get("workflow_id") or "").strip()
    accel = _json_arr(payload.get("accel_loras"))
    style = _json_arr(payload.get("style_loras"))
    func = _json_arr(payload.get("func_loras"))
    now = _db()._now()
    with _db().connect() as conn:
        conn.execute(
            """INSERT INTO tools_bindings
               (scope_type, scope_id, capability, workflow_id, accel_loras_json, style_loras_json, func_loras_json, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(scope_type, scope_id, capability) DO UPDATE SET
                   workflow_id = excluded.workflow_id,
                   accel_loras_json = excluded.accel_loras_json,
                   style_loras_json = excluded.style_loras_json,
                   func_loras_json = excluded.func_loras_json,
                   updated_at = excluded.updated_at""",
            (
                st,
                sid,
                cap,
                wf_id,
                json.dumps(accel, ensure_ascii=False),
                json.dumps(style, ensure_ascii=False),
                json.dumps(func, ensure_ascii=False),
                now,
            ),
        )
    return get_scope_bindings(st, sid).get(cap, {})


def _is_character_lora_path(raw_name: str, lora_row: dict[str, Any] | None = None) -> bool:
    if lora_row and str(lora_row.get("category") or "") == "characters":
        return True
    parts = [p.strip().lower() for p in re.split(r"[\\/]+", str(raw_name or "")) if p.strip()]
    return any(seg in ("characters", "character", "char", "角色") for seg in parts[:-1])


def extract_character_recipes_from_asset(
    studio_asset_id: str,
    *,
    save: bool = False,
    overwrite: bool = False,
) -> list[dict[str, Any]]:
    """Extract character LoRA recipes automatically from ComfyUI generation metadata of an asset."""
    sa_id = str(studio_asset_id or "").strip()
    if not sa_id:
        return []
    with _db().connect() as conn:
        sa_row = conn.execute(
            "SELECT id, active_asset_id FROM studio_assets WHERE id = ?",
            (sa_id,),
        ).fetchone()
        if not sa_row:
            return []
        ver_rows = conn.execute(
            "SELECT asset_id FROM studio_asset_versions WHERE studio_asset_id = ? ORDER BY version DESC",
            (sa_id,),
        ).fetchall()
        lora_rows = [dict(r) for r in conn.execute("SELECT * FROM tools_loras").fetchall()]

    cand_asset_ids: list[str] = []
    for aid in [sa_row["active_asset_id"], *[r["asset_id"] for r in ver_rows]]:
        s = str(aid or "").strip()
        if s and s not in cand_asset_ids:
            cand_asset_ids.append(s)
    if not cand_asset_ids:
        return []

    by_rel: dict[str, dict[str, Any]] = {}
    by_stem: dict[str, dict[str, Any]] = {}
    for lr in lora_rows:
        rel_n = str(lr.get("rel_path") or "").replace("\\", "/").lower()
        if rel_n:
            by_rel[rel_n] = lr
        stem_n = os.path.splitext(os.path.basename(str(lr.get("file_path") or lr.get("name") or "")))[0].lower()
        if stem_n and stem_n not in by_stem:
            by_stem[stem_n] = lr

    try:
        try:
            from . import assets_query  # type: ignore
        except ImportError:
            import assets_query  # type: ignore
    except Exception:  # noqa: BLE001
        return []

    extracted_by_bm: dict[str, dict[str, Any]] = {}
    for aid in cand_asset_ids:
        try:
            meta = assets_query._meta_sync(aid, light=False)
        except Exception:  # noqa: BLE001
            meta = None
        if not isinstance(meta, dict):
            continue
        resources = meta.get("resources") or []
        if not isinstance(resources, list):
            continue

        ckpt_bm = ""
        for res in resources:
            if isinstance(res, dict) and res.get("type") == "checkpoint":
                ckpt_bm = infer_base_model(str(res.get("name") or ""))
                if ckpt_bm:
                    break

        char_loras: list[dict[str, Any]] = []
        trig_parts: list[str] = []
        inferred_bm = ckpt_bm
        for res in resources:
            if not isinstance(res, dict) or res.get("type") != "lora":
                continue
            raw_name = str(res.get("name") or "").strip()
            if not raw_name:
                continue
            norm_rel = raw_name.replace("\\", "/").lstrip("/").lower()
            stem = os.path.splitext(os.path.basename(norm_rel))[0]
            matched = by_rel.get(norm_rel) or by_stem.get(stem)
            if not _is_character_lora_path(raw_name, matched):
                continue
            lora_bm = (
                str((matched or {}).get("base_model") or "").strip()
                or infer_base_model(raw_name)
                or ckpt_bm
            )
            if not inferred_bm and lora_bm:
                inferred_bm = lora_bm
            w_val = res.get("weight")
            try:
                weight = float(w_val) if w_val is not None else 1.0
            except (TypeError, ValueError):
                weight = 1.0
            char_loras.append({
                "lora_id": str((matched or {}).get("id") or ""),
                "name": str((matched or {}).get("name") or stem),
                "rel_path": str((matched or {}).get("rel_path") or raw_name.replace("\\", "/")),
                "base_model": lora_bm or inferred_bm,
                "model_weight": weight,
            })
            tw = str((matched or {}).get("trigger_words") or "").strip()
            if tw and tw not in trig_parts:
                trig_parts.append(tw)

        if not char_loras or not inferred_bm:
            continue
        bm_key = inferred_bm.lower()
        if bm_key not in extracted_by_bm:
            extracted_by_bm[bm_key] = {
                "studio_asset_id": sa_id,
                "base_model": inferred_bm,
                "loras": char_loras,
                "trigger_words": ", ".join(trig_parts),
                "notes": "从设定图生成信息自动提取",
                "source": "auto_extracted",
                "source_asset_id": aid,
            }

    results = list(extracted_by_bm.values())
    if save and results:
        existing_bms = {r["base_model"].strip().lower() for r in list_asset_lora_recipes(sa_id)}
        saved_out: list[dict[str, Any]] = []
        for rec in results:
            if not overwrite and rec["base_model"].strip().lower() in existing_bms:
                continue
            saved_out.append(save_asset_lora_recipe(rec))
        return saved_out
    return results


def list_asset_lora_recipes(studio_asset_id: str) -> list[dict[str, Any]]:
    aid = str(studio_asset_id or "").strip()
    if not aid:
        return []
    with _db().connect() as conn:
        rows = conn.execute(
            "SELECT * FROM studio_asset_lora_recipes WHERE studio_asset_id = ? ORDER BY base_model ASC",
            (aid,),
        ).fetchall()
    return [
        {
            "id": str(r["id"]),
            "studio_asset_id": str(r["studio_asset_id"]),
            "base_model": str(r["base_model"]),
            "loras": _json_arr(r["loras_json"]),
            "trigger_words": str(r["trigger_words"] or ""),
            "notes": str(r["notes"] or ""),
            "updated_at": str(r["updated_at"] or ""),
        }
        for r in rows
    ]


def save_asset_lora_recipe(payload: dict[str, Any]) -> dict[str, Any]:
    sa_id = str(payload.get("studio_asset_id") or "").strip()
    base_model = str(payload.get("base_model") or "").strip()
    if not sa_id or not base_model:
        raise ValueError("studio_asset_id_and_base_model_required")
    loras = _json_arr(payload.get("loras"))
    trig = str(payload.get("trigger_words") or "").strip()[:500]
    notes = str(payload.get("notes") or "").strip()[:500]
    now = _db()._now()
    rid = _db()._new_id("lrec")
    with _db().connect() as conn:
        conn.execute(
            """INSERT INTO studio_asset_lora_recipes
               (id, studio_asset_id, base_model, loras_json, trigger_words, notes, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(studio_asset_id, base_model) DO UPDATE SET
                   loras_json = excluded.loras_json,
                   trigger_words = excluded.trigger_words,
                   notes = excluded.notes,
                   updated_at = excluded.updated_at""",
            (rid, sa_id, base_model, json.dumps(loras, ensure_ascii=False), trig, notes, now),
        )
        row = conn.execute(
            "SELECT * FROM studio_asset_lora_recipes WHERE studio_asset_id = ? AND base_model = ?",
            (sa_id, base_model),
        ).fetchone()
    return {
        "id": str(row["id"]),
        "studio_asset_id": str(row["studio_asset_id"]),
        "base_model": str(row["base_model"]),
        "loras": _json_arr(row["loras_json"]),
        "trigger_words": str(row["trigger_words"] or ""),
        "notes": str(row["notes"] or ""),
        "updated_at": str(row["updated_at"] or ""),
    }


def delete_asset_lora_recipe(recipe_id: str) -> bool:
    rid = str(recipe_id or "").strip()
    if not rid:
        return False
    with _db().connect() as conn:
        cur = conn.execute("DELETE FROM studio_asset_lora_recipes WHERE id = ?", (rid,))
        return cur.rowcount > 0


def resolve_effective_tools(
    capability: str,
    *,
    project_id: str = "",
    episode_id: str = "",
    studio_asset_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Resolve effective workflow, priority fallback list, LoRAs (Episode > Project > Global), and base-model-matched character recipes."""
    cap = normalize_capability(capability)
    candidates = list_tools_workflows(capability=cap, include_disabled=False)
    by_id = {w["id"]: w for w in candidates}

    global_b = get_scope_bindings("global", "").get(cap, {})
    proj_b = get_scope_bindings("project", project_id).get(cap, {}) if project_id else {}
    ep_b = get_scope_bindings("episode", episode_id).get(cap, {}) if episode_id else {}

    # Workflow inheritance: Episode > Project > Global > highest-priority enabled workflow
    chosen_wf_id = ""
    wf_source = "priority_default"
    for src_name, b in (("episode", ep_b), ("project", proj_b), ("global", global_b)):
        wid = str(b.get("workflow_id") or "").strip()
        if wid and wid in by_id:
            chosen_wf_id = wid
            wf_source = src_name
            break
    if not chosen_wf_id and candidates:
        chosen_wf_id = candidates[0]["id"]

    selected_wf = by_id.get(chosen_wf_id)
    ordered_candidates = (
        [selected_wf, *[w for w in candidates if w["id"] != chosen_wf_id]]
        if selected_wf
        else candidates
    )

    def _inherit_list(field: str) -> tuple[list[Any], str]:
        for src_name, b in (("episode", ep_b), ("project", proj_b), ("global", global_b)):
            val = b.get(field)
            if isinstance(val, list) and len(val) > 0:
                return val, src_name
        return [], "none"

    accel_loras, accel_src = _inherit_list("accel_loras")
    style_loras, style_src = _inherit_list("style_loras")
    func_loras, func_src = _inherit_list("func_loras")

    base_model = str((selected_wf or {}).get("base_model") or "").strip()
    character_recipes: list[dict[str, Any]] = []
    if studio_asset_ids and base_model:
        for sa_id in dict.fromkeys(str(i).strip() for i in studio_asset_ids if str(i).strip()):
            matched_manual = [
                rec
                for rec in list_asset_lora_recipes(sa_id)
                if rec["base_model"].strip().lower() == base_model.lower()
            ]
            if matched_manual:
                character_recipes.extend(matched_manual)
            else:
                for auto_rec in extract_character_recipes_from_asset(sa_id, save=False):
                    if auto_rec["base_model"].strip().lower() == base_model.lower():
                        character_recipes.append(auto_rec)

    return {
        "ok": True,
        "capability": cap,
        "project_id": project_id,
        "episode_id": episode_id,
        "selected_workflow": selected_wf,
        "workflow_source": wf_source,
        "priority_candidates": ordered_candidates,
        "default_loras": {
            "accel": accel_loras,
            "accel_source": accel_src,
            "style": style_loras,
            "style_source": style_src,
            "function": func_loras,
            "function_source": func_src,
        },
        "character_recipes": character_recipes,
    }
