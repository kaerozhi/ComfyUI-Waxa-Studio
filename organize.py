"""Template-driven output organizer for the Waxa asset tools.

Moving a file the instant it is saved breaks the preview the browser is about to
request, and it fights ComfyUI's own seeding. This module therefore organises
files that have been on disk for a while (default 2 minutes): the frontend runs a
scan on a timer, or the user presses "organise now".

Layout rules live in ``<user_dir>/waxa_organize.json`` so they survive restarts
without touching ComfyUI's settings file.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from aiohttp import web


def _common():
    try:
        from . import waxa_common
    except ImportError:  # standalone top-level import
        import waxa_common  # type: ignore
    return waxa_common


try:
    from .assets_query import read_generation_meta
except ImportError:  # standalone script / top-level test import
    from assets_query import read_generation_meta  # type: ignore

_ROUTES_REGISTERED = False
_AUTO_TASK: asyncio.Task[None] | None = None
_LAST_SEED = 0.0
_ORGANIZE_LOCK = threading.Lock()

CONFIG_FILENAME = "waxa_organize.json"
AUTO_INTERVAL_SECONDS = 5 * 60
SEED_MIN_INTERVAL_SECONDS = 10 * 60
DEFAULT_TEMPLATE = (
    "<base model>/<date:yyyy-MM-dd>/"
    "<finetuned model name>-<title:optional>-<000x>"
)
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff")
VIDEO_EXTENSIONS = (".mp4", ".webm", ".mov", ".mkv", ".m4v")
MEDIA_EXTENSIONS = IMAGE_EXTENSIONS + VIDEO_EXTENSIONS
# Folders this pack writes into; the organiser leaves them alone.
OWN_OUTPUT_DIRS = ("waxa_montage", "waxa_stitch")
TOKEN_RE = re.compile(r"<([^<>]+)>")
# A sequence token is either zero-padded digits ("000"), an explicit width
# with an optional "x" suffix ("000x"), or a bare "x" (width 1).
SEQ_RE = re.compile(r"^(?:0+[xX]?|[xX])$")
INVALID_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')
SEQ_SENTINEL = "__WAXA_SEQ__"

_DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "template": DEFAULT_TEMPLATE,
    "protected": [],
    "root_only": False,
    "min_age_minutes": 2,
}


def _user_dir() -> str:
    import folder_paths

    return folder_paths.get_user_directory()


def _output_dir() -> str:
    import folder_paths

    return folder_paths.get_output_directory()


def _config_path() -> str:
    return os.path.join(_user_dir(), CONFIG_FILENAME)


def _load_config() -> dict[str, Any]:
    config = dict(_DEFAULT_CONFIG)
    path = _config_path()
    if not os.path.exists(path):
        return config
    try:
        with open(path, "r", encoding="utf-8") as handle:
            stored = json.load(handle)
    except (OSError, ValueError):
        return config
    if isinstance(stored, dict):
        for key in (
            "enabled",
            "template",
            "protected",
            "root_only",
            "min_age_minutes",
        ):
            if key in stored:
                config[key] = stored[key]
    if not isinstance(config.get("template"), str) or not config["template"].strip():
        config["template"] = DEFAULT_TEMPLATE
    if not isinstance(config.get("protected"), list):
        config["protected"] = []
    try:
        config["min_age_minutes"] = max(0, int(config.get("min_age_minutes") or 0))
    except (TypeError, ValueError):
        config["min_age_minutes"] = 2
    config["enabled"] = bool(config.get("enabled"))
    config["root_only"] = bool(config.get("root_only"))
    return config


def _save_config(payload: dict[str, Any]) -> dict[str, Any]:
    config = _load_config()
    if "enabled" in payload:
        config["enabled"] = bool(payload["enabled"])
    if isinstance(payload.get("template"), str) and payload["template"].strip():
        config["template"] = payload["template"].strip()
    if isinstance(payload.get("protected"), list):
        config["protected"] = [
            str(item).strip() for item in payload["protected"] if str(item).strip()
        ]
    if "root_only" in payload:
        config["root_only"] = bool(payload["root_only"])
    if payload.get("min_age_minutes") is not None:
        try:
            config["min_age_minutes"] = max(0, int(payload["min_age_minutes"]))
        except (TypeError, ValueError):
            pass
    path = _config_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(config, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return config


# --------------------------------------------------------------------------- metadata


def _read_file_meta(path: str) -> dict[str, Any]:
    return read_generation_meta(path)


def _model_fields(meta: dict[str, Any]) -> tuple[str, str]:
    """Return (base model folder, finetuned checkpoint name)."""
    for resource in meta.get("resources") or []:
        if resource.get("type") in {"checkpoint", "unet"}:
            name = str(resource.get("name") or "")
            parts = re.split(r"[\\/]", name)
            base = parts[0] if len(parts) > 1 else ""
            stem = os.path.splitext(parts[-1])[0]
            return base.strip() or "Unknown", stem.strip() or "Unknown"
    return "Unknown", "Unknown"


def _format_date(moment: datetime, pattern: str) -> str:
    replacements = [
        ("yyyy", f"{moment.year:04d}"),
        ("MM", f"{moment.month:02d}"),
        ("dd", f"{moment.day:02d}"),
        ("HH", f"{moment.hour:02d}"),
        ("mm", f"{moment.minute:02d}"),
        ("ss", f"{moment.second:02d}"),
    ]
    formatted = pattern or "yyyy-MM-dd"
    for token, value in replacements:
        formatted = formatted.replace(token, value)
    return re.sub(INVALID_CHARS, "", formatted)


def _clean_segment(value: str) -> str:
    value = INVALID_CHARS.sub("", value)
    value = value.strip().strip(".- ")
    value = re.sub(r"-{2,}", "-", value)
    value = re.sub(r" {2,}", " ", value)
    # Collapsing runs can leave a lone separator at an edge (e.g. an empty
    # optional title at the end of the template), so trim once more.
    return value.strip(".- ")


def _sequence_spec(template: str) -> tuple[str, int]:
    for match in TOKEN_RE.finditer(template):
        token = match.group(1).strip()
        if SEQ_RE.match(token):
            width = token.count("0") + (1 if token.lower().endswith("x") else 0)
            return match.group(0), max(1, width)
    return "", 0


def _render(template: str, meta: dict[str, Any], mtime: datetime) -> tuple[str, int]:
    base_model, finetuned = _model_fields(meta)
    params = meta.get("params") or {}
    loras = [r for r in meta.get("resources") or [] if r.get("type") == "lora"]
    seq_token, seq_width = _sequence_spec(template)

    def replace(match: re.Match[str]) -> str:
        token = match.group(1).strip()
        name, _, argument = token.partition(":")
        name = name.strip().lower()
        optional = argument.strip().lower() == "optional"
        if optional:
            argument = ""
        if SEQ_RE.match(token):
            return SEQ_SENTINEL
        if name == "date":
            value = _format_date(mtime, argument)
        elif name in {"base model", "base", "base_model"}:
            value = base_model
        elif name in {
            "finetuned model name",
            "finetuned",
            "model name",
            "model",
            "checkpoint",
        }:
            value = finetuned
        elif name == "title":
            value = meta.get("title") or ""
        elif name == "lora":
            value = os.path.splitext(os.path.basename(str(loras[0].get("name", ""))))[0] if loras else ""
        elif name == "seed":
            value = str(params.get("seed", "")) if params.get("seed") is not None else ""
        elif name == "width":
            value = str(params.get("width", "") or "")
        elif name == "height":
            value = str(params.get("height", "") or "")
        elif name == "prompt":
            limit = int(argument) if argument.isdigit() else 40
            value = (meta.get("prompt") or "")[:limit]
        else:
            return match.group(0)  # unknown token stays literal for the user
        return "" if optional and not value else _clean_segment(value)

    rendered = TOKEN_RE.sub(replace, template)
    rendered = rendered.replace("\\", "/")
    segments = []
    for part in rendered.split("/"):
        part = _clean_segment(part)
        if part and part not in {".", ".."}:
            segments.append(part)
    return "/".join(segments), seq_width


def _is_protected(path: str, protected: list[str]) -> bool:
    target = os.path.normcase(os.path.abspath(path))
    for raw in protected:
        if not raw:
            continue
        candidate = raw
        if not os.path.isabs(candidate):
            candidate = os.path.join(_output_dir(), candidate)
        candidate = os.path.normcase(os.path.abspath(candidate))
        if target == candidate or target.startswith(candidate.rstrip(os.sep) + os.sep):
            return True
    return False


def _is_own_output(path: str) -> bool:
    """Skip files this pack wrote itself (montage sheets, stitched videos).

    They are already where they belong, and re-filing them under a template
    would bury them one subfolder deeper on every pass.
    """
    root = os.path.abspath(_output_dir())
    source = os.path.abspath(path)
    for name in OWN_OUTPUT_DIRS:
        if _inside(os.path.join(root, name), source):
            return True
    return False


def _inside(root: str, path: str) -> bool:
    try:
        return os.path.commonpath([root, path]) == root
    except ValueError:  # different drives
        return False


def _plan(path: str, config: dict[str, Any]) -> dict[str, Any] | None:
    """Return ``{target, seq_width, root}`` for a file, or a skip reason."""
    root = os.path.abspath(_output_dir())
    source = os.path.abspath(path)
    if not _inside(root, source):
        return {"skip": "outside_output"}
    if config.get("root_only") and os.path.normcase(
        os.path.dirname(source)
    ) != os.path.normcase(root):
        return {"skip": "subfolder"}
    if os.path.splitext(source)[1].lower() not in MEDIA_EXTENSIONS:
        return {"skip": "not_image"}
    if _is_protected(source, config.get("protected") or []):
        return {"skip": "protected"}
    if _is_own_output(source):
        return {"skip": "own_output"}
    meta = _read_file_meta(source)
    mtime = datetime.fromtimestamp(os.path.getmtime(source))
    relative, seq_width = _render(config["template"], meta, mtime)
    if not relative:
        return {"skip": "empty_template"}
    head, _, tail = relative.rpartition("/")
    if not tail:
        return {"skip": "empty_name"}
    directory = os.path.join(root, *head.split("/")) if head else root
    stem = os.path.splitext(tail)[0]
    extension = os.path.splitext(source)[1]
    if SEQ_SENTINEL in stem:
        prefix, _, suffix = stem.partition(SEQ_SENTINEL)
    else:
        prefix, suffix = stem, ""
    return {
        "root": root,
        "directory": directory,
        "prefix": prefix,
        "suffix": suffix,
        "extension": extension,
        "seq_width": seq_width,
        "source": source,
    }


def _target_taken(candidate: str, reserved: set[str] | None) -> bool:
    if os.path.exists(candidate):
        return True
    return bool(reserved) and os.path.normcase(candidate) in reserved


def _next_target(plan: dict[str, Any], reserved: set[str] | None = None) -> str:
    directory = plan["directory"]
    prefix = plan["prefix"]
    suffix = plan["suffix"]
    extension = plan["extension"]
    width = plan["seq_width"]
    if not width:
        candidate = os.path.join(directory, f"{prefix}{suffix}{extension}")
        if not _target_taken(candidate, reserved):
            return candidate
        counter = 2
        while True:
            candidate = os.path.join(
                directory, f"{prefix}{suffix}-{counter}{extension}"
            )
            if not _target_taken(candidate, reserved):
                return candidate
            counter += 1

    pattern = re.compile(
        r"^" + re.escape(prefix) + r"(\d+)" + re.escape(suffix) + r"$",
        re.IGNORECASE,
    )
    highest = 0
    if os.path.isdir(directory):
        for entry in os.scandir(directory):
            match = pattern.match(os.path.splitext(entry.name)[0])
            if match:
                highest = max(highest, int(match.group(1)))
    number = highest + 1
    while True:
        name = f"{prefix}{number:0{width}d}{suffix}{extension}"
        candidate = os.path.join(directory, name)
        if not _target_taken(candidate, reserved):
            return candidate
        number += 1


def _organize_file(
    path: str,
    config: dict[str, Any],
    dry_run: bool = False,
    reserved: set[str] | None = None,
) -> dict[str, Any]:
    plan = _plan(path, config)
    if plan is None or plan.get("skip"):
        return {"moved": False, "reason": (plan or {}).get("skip", "skipped")}
    source = plan["source"]
    width = plan["seq_width"]
    prefix = plan["prefix"]
    suffix = plan["suffix"]
    # A second scan must not renumber files that already follow the template.
    if os.path.normcase(os.path.dirname(source)) == os.path.normcase(plan["directory"]):
        stem = os.path.splitext(os.path.basename(source))[0]
        if width:
            organised = re.fullmatch(
                re.escape(prefix) + r"\d+" + re.escape(suffix), stem, re.IGNORECASE
            )
        else:
            # Without a sequence token the collision suffix is appended at
            # the very end ("title-2"); accept it so a second scan does not
            # keep incrementing an already-organised file.
            organised = re.fullmatch(
                re.escape(prefix) + re.escape(suffix) + r"(?:-\d+)?",
                stem,
                re.IGNORECASE,
            )
        if organised:
            return {"moved": False, "reason": "already_organized"}
    target = _next_target(plan, reserved)
    if os.path.normcase(target) == os.path.normcase(source):
        return {"moved": False, "reason": "same_path"}
    root = plan["root"]
    if not _inside(root, target):
        return {"moved": False, "reason": "outside_output"}
    if dry_run:
        return {
            "moved": False,
            "dry_run": True,
            "from": os.path.relpath(source, root),
            "to": os.path.relpath(target, root),
        }
    operation_id = ""
    log_db = ""
    try:
        try:
            from . import waxa_ops
        except ImportError:
            import waxa_ops  # type: ignore

        try:
            from . import studio_db
        except ImportError:
            import studio_db  # type: ignore

        operation_id = waxa_ops.new_operation_id("organize")
        log_db = studio_db.db_path()
        waxa_ops.try_log_event(
            log_db,
            operation_id,
            "organize",
            "planned",
            source=source,
            target=target,
        )
    except Exception:  # noqa: BLE001 - audit setup must not block a move
        operation_id = ""

    os.makedirs(os.path.dirname(target), exist_ok=True)
    try:
        shutil.move(source, target)
    except Exception as error:
        if operation_id:
            waxa_ops.try_log_event(
                log_db,
                operation_id,
                "organize",
                "failed",
                source=source,
                target=target,
                error=str(error),
            )
        raise
    # Keep the asset row in step with the file. Only when that is impossible does
    # the (throttled) full rescan run.
    retarget_error = ""
    try:
        retargeted, retarget_error = _retarget_content(source, target)
        if not retargeted:
            _reseed_output()
    except Exception as error:
        rollback_error = ""
        try:
            shutil.move(target, source)
        except Exception as rollback_exc:  # noqa: BLE001
            rollback_error = str(rollback_exc)
        if operation_id:
            waxa_ops.try_log_event(
                log_db,
                operation_id,
                "organize",
                "rolled_back",
                source=source,
                target=target,
                error=str(error),
                rollback_error=rollback_error,
            )
        raise OSError(f"organize retarget failed: {error}") from error
    if operation_id:
        waxa_ops.try_log_event(
            log_db,
            operation_id,
            "organize",
            "completed",
            source=source,
            target=target,
            retargeted=retargeted,
            retarget_error=retarget_error,
        )
    return {
        "moved": True,
        "from": os.path.relpath(source, root),
        "to": os.path.relpath(target, root),
    }


def _scan_blocking(config: dict[str, Any], limit: int = 200, dry_run: bool = False) -> dict[str, Any]:
    with _ORGANIZE_LOCK:
        return _scan_blocking_locked(config, limit=limit, dry_run=dry_run)


def _scan_blocking_locked(config: dict[str, Any], limit: int = 200, dry_run: bool = False) -> dict[str, Any]:
    root = os.path.abspath(_output_dir())
    min_age = float(config.get("min_age_minutes") or 0) * 60
    cutoff = time.time() - min_age
    candidates: list[tuple[float, str]] = []
    visited = 0
    for base, dirs, files in os.walk(root):
        if config.get("root_only"):
            # Only files directly in the output root; every subfolder is a
            # protected folder in this mode.
            dirs[:] = []
        if _is_protected(base, config.get("protected") or []):
            dirs[:] = []
            continue
        is_root = os.path.normcase(os.path.abspath(base)) == os.path.normcase(root)
        dirs[:] = [
            d
            for d in dirs
            if not d.startswith(".") and not (is_root and d in OWN_OUTPUT_DIRS)
        ]
        for name in files:
            if os.path.splitext(name)[1].lower() not in MEDIA_EXTENSIONS:
                continue
            path = os.path.join(base, name)
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            visited += 1
            if mtime <= cutoff:
                candidates.append((mtime, path))
    candidates.sort(reverse=True)
    moves: list[dict[str, Any]] = []
    skipped = 0
    reserved: set[str] = set()
    for _, path in candidates:
        if len(moves) >= limit:
            break
        try:
            result = _organize_file(path, config, dry_run=dry_run, reserved=reserved)
        except OSError:
            # Another writer (or a second scan) got to the file first; retry on
            # the next pass rather than failing the whole batch.
            skipped += 1
            continue
        if result.get("moved") or result.get("dry_run"):
            moves.append(result)
            if dry_run and result.get("to"):
                reserved.add(
                    os.path.normcase(os.path.join(root, result["to"]))
                )
        else:
            skipped += 1
    return {
        "dry_run": dry_run,
        "visited": visited,
        "candidates": len(candidates),
        "moved": 0 if dry_run else len(moves),
        "skipped": skipped,
        "moves": moves[:50],
    }


# --------------------------------------------------------------------------- reseed


def _retarget_content(old_abs: str, new_abs: str) -> tuple[bool, str]:
    """Point the existing asset row at the moved file instead of rescanning output.

    A move keeps the bytes, so the row only needs a new ``path`` (and the display
    name, which is not a unique token). Rewriting it leaves ratings, tags and
    user metadata untouched, and avoids the full output walk — that walk makes
    every open ComfyUI tab drop its asset list and reload, which on a six-figure
    library is a multi-second gray screen.

    Returns ``(ok, error)``. ``ok=False`` means the DB could not be touched
    (older ComfyUI, no row at the old path, schema change) and the caller falls
    back to the throttled rescan; ``error`` carries the real exception only for
    runtime failures, not for the expected missing-import path.
    """
    try:
        from sqlalchemy import false, select

        from app.assets.database.models import AssetContent
        from app.database.db import create_session
    except Exception:  # noqa: BLE001 - older ComfyUI without the asset system
        return False, ""
    old = os.path.abspath(old_abs)
    new = os.path.abspath(new_abs)
    try:
        with create_session() as session:
            taken = session.scalars(
                select(AssetContent.id).where(
                    AssetContent.path == new, AssetContent.is_missing == false()
                )
            ).first()
            row = session.scalars(
                select(AssetContent).where(
                    AssetContent.path == old, AssetContent.is_missing == false()
                )
            ).first()
            # A live row already sitting on the new path means someone else owns
            # it; a scan is the only thing that can decide which one survives.
            if row is None or taken is not None:
                return False, ""
            row.path = new
            for record in row.records:
                record.name = os.path.basename(new)
            session.commit()
        return True, ""
    except Exception as error:  # noqa: BLE001 - never break the organise pass
        _common().log_exception("retarget_content", error)
        return False, "路径更新失败，已跳过"


def _reseed_output() -> bool:
    """Tell ComfyUI's asset seeder that output paths changed.

    Only a fallback now: normally ``_retarget_content`` updates the moved row
    directly. This walk is throttled because it is expensive on a large library.
    """
    global _LAST_SEED
    # Only a running PromptServer owns a live asset seeder.  Standalone mode
    # and unit tests can import the ComfyUI package from disk without having
    # initialised its database, so starting a scan here would walk the user's
    # real output directory in the background.
    try:
        from server import PromptServer

        if getattr(PromptServer, "instance", None) is None:
            return False
    except Exception:  # noqa: BLE001 - no ComfyUI runtime
        return False
    now = time.time()
    if now - _LAST_SEED < SEED_MIN_INTERVAL_SECONDS:
        return False
    try:
        from app.assets.seeder import asset_seeder
    except Exception:  # noqa: BLE001 - older ComfyUI without the asset system
        return False
    try:
        # start() returns False when a scan is already running (it does not
        # raise ScanInProgressError); that running scan will pick up the moved
        # paths, so the throttle timestamp is updated either way.
        started = asset_seeder.start(roots=("output",))
    except Exception as error:  # noqa: BLE001 - never break the organise pass
        print(f"[waxa-tools] asset reseed skipped: {error}")
        return False
    _LAST_SEED = now
    return bool(started)


# --------------------------------------------------------------------------- routes


def _resolve_output_file(subfolder: str, filename: str) -> str | None:
    """Join an output-relative path and reject traversal outside the output root.

    Returns the absolute path, or ``None`` when the input is empty or escapes
    the output directory. ``None`` is distinct from "file missing" so the route
    can answer 400 (bad path) instead of 404 (not found).
    """
    if not filename or os.path.isabs(filename) or ".." in Path(filename).parts:
        return None
    root = os.path.abspath(_output_dir())
    target = os.path.abspath(os.path.join(root, subfolder or "", filename))
    if not _inside(root, target):
        return None
    return target


async def get_config(_request: web.Request) -> web.Response:
    config = _load_config()
    config["default_template"] = DEFAULT_TEMPLATE
    return web.json_response(config, headers={"Cache-Control": "no-store"})


async def save_config(request: web.Request) -> web.Response:
    try:
        payload = await request.json()
    except ValueError:
        return web.json_response({"error": "invalid_json"}, status=400)
    if not isinstance(payload, dict):
        return web.json_response({"error": "invalid_payload"}, status=400)
    template = payload.get("template")
    if isinstance(template, str) and (".." in template or template.strip() == ""):
        return web.json_response({"error": "invalid_template"}, status=400)
    config = _save_config(payload)
    return web.json_response(config, headers={"Cache-Control": "no-store"})


def _organize_one_locked(path: str, config: dict[str, Any], dry_run: bool) -> dict[str, Any]:
    with _ORGANIZE_LOCK:
        return _organize_file(path, config, dry_run=dry_run)


async def _read_json_dict(request: web.Request) -> dict[str, Any] | None:
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        return None
    return payload if isinstance(payload, dict) else None


async def preview(request: web.Request) -> web.Response:
    payload = await _read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    subfolder = str(payload.get("subfolder") or "")
    filename = str(payload.get("filename") or "")
    path = _resolve_output_file(subfolder, filename)
    if path is None:
        return web.json_response({"error": "invalid_path"}, status=400)
    if not os.path.isfile(path):
        return web.json_response({"error": "file_not_found"}, status=404)
    result = await asyncio.to_thread(_organize_one_locked, path, _load_config(), True)
    return web.json_response(result)


async def run_now(request: web.Request) -> web.Response:
    payload = await _read_json_dict(request)
    if payload is None:
        payload = {}
    dry_run = bool(payload.get("dry_run"))
    limit = 200
    try:
        limit = max(1, min(2000, int(payload.get("limit") or 200)))
    except (TypeError, ValueError):
        pass
    result = await asyncio.to_thread(_scan_blocking, _load_config(), limit, dry_run)
    return web.json_response(result)


async def organize_one(request: web.Request) -> web.Response:
    """Organise a single already-saved output file (used by the executed hook)."""
    payload = await _read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    config = _load_config()
    if not config["enabled"]:
        return web.json_response({"moved": False, "reason": "disabled"})
    subfolder = str(payload.get("subfolder") or "")
    filename = str(payload.get("filename") or "")
    if not filename:
        return web.json_response({"error": "filename_required"}, status=400)
    path = _resolve_output_file(subfolder, filename)
    if path is None:
        return web.json_response({"error": "invalid_path"}, status=400)
    if not os.path.isfile(path):
        return web.json_response({"error": "file_not_found"}, status=404)
    result = await asyncio.to_thread(_organize_one_locked, path, config, False)
    return web.json_response(result)


async def _auto_loop() -> None:
    """Background organiser: runs whether or not a browser has the page open."""
    await asyncio.sleep(60)
    while True:
        try:
            config = _load_config()
            if config.get("enabled"):
                result = await asyncio.to_thread(_scan_blocking, config, 100, False)
                if result.get("moved"):
                    print(
                        f"[waxa-tools] auto-organise moved {result['moved']} file(s)"
                    )
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - a bad file must not kill the loop
            print(f"[waxa-tools] auto-organise failed: {error}")
        await asyncio.sleep(AUTO_INTERVAL_SECONDS)


def register_routes() -> None:
    global _ROUTES_REGISTERED, _AUTO_TASK
    if _ROUTES_REGISTERED or os.environ.get("WAXA_DISABLE_ROUTES") == "1":
        return
    try:
        from server import PromptServer
    except Exception as error:  # noqa: BLE001 - only reached outside ComfyUI
        print(f"[waxa-tools] organise routes not registered: {error}")
        return
    instance = getattr(PromptServer, "instance", None)
    routes = getattr(instance, "routes", None) if instance else None
    if routes is None:
        return
    routes.get("/waxa/organize/config")(get_config)
    routes.post("/waxa/organize/config")(save_config)
    routes.post("/waxa/organize/preview")(preview)
    routes.post("/waxa/organize/run")(run_now)
    routes.post("/waxa/organize/file")(organize_one)
    _ROUTES_REGISTERED = True
    loop = getattr(instance, "loop", None)
    if loop is not None and (_AUTO_TASK is None or _AUTO_TASK.done()):
        try:
            _AUTO_TASK = loop.create_task(_auto_loop())
        except Exception as error:  # noqa: BLE001 - manual buttons still work
            print(f"[waxa-tools] auto-organise loop not started: {error}")


register_routes()

__all__ = ["register_routes"]
