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


def _row_to_tool_dict(row: Any) -> dict[str, Any]:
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
    cover_path = str(d.get("cover_path") or "")
    has_cover = bool(cover_path and os.path.isfile(cover_path))
    return {
        **d,
        "enabled": bool(d.get("enabled")),
        "priority": int(d.get("priority") or 100),
        "slots": slots if isinstance(slots, dict) else {},
        "default_params": default_params if isinstance(default_params, dict) else {},
        "has_key": has_key,
        "key_hint": key_hint,
        "has_cover": has_cover,
        "cover_url": f"/waxa/tools/cover?id={d['id']}" if has_cover else "",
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
    return [_row_to_tool_dict(r) for r in rows]


def get_tool_cover_path(tool_id: str) -> str:
    tid = str(tool_id or "").strip()
    if not tid:
        return ""
    with _db().connect() as conn:
        row = conn.execute(
            "SELECT cover_path, file_path FROM tools_workflows WHERE id = ?",
            (tid,),
        ).fetchone()
    if not row:
        return ""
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
            conn.execute(
                """UPDATE tools_workflows
                   SET capability = ?, name = ?, base_model = ?, summary = ?, enabled = ?,
                       endpoint_url = ?, api_provider = ?, api_model = ?, api_key_enc = ?,
                       default_params_json = ?, cover_path = ?, updated_at = ?
                   WHERE id = ?""",
                (
                    cap,
                    name or ex["name"],
                    base_model,
                    summary,
                    enabled,
                    str(payload.get("endpoint_url") if "endpoint_url" in payload else ex["endpoint_url"]).strip(),
                    str(payload.get("api_provider") if "api_provider" in payload else ex["api_provider"]).strip(),
                    str(payload.get("api_model") if "api_model" in payload else ex["api_model"]).strip(),
                    api_key_val,
                    dparams,
                    str(payload.get("cover_path") if "cover_path" in payload else ex["cover_path"]).strip(),
                    now,
                    tid,
                ),
            )
            row = conn.execute("SELECT * FROM tools_workflows WHERE id = ?", (tid,)).fetchone()
            return _row_to_tool_dict(row)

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
               (id, capability, source_kind, name, file_path, file_format, base_model, cover_path,
                summary, slots_json, endpoint_url, api_provider, api_model, api_key_enc,
                default_params_json, priority, enabled, mtime_ns, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
            (
                new_id,
                cap,
                source_kind,
                name,
                str(payload.get("file_path") or "").strip(),
                "remote" if source_kind == "remote_api" else str(payload.get("file_format") or "api_json"),
                base_model,
                str(payload.get("cover_path") or "").strip(),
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
        return _row_to_tool_dict(row)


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
