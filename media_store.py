"""Waxa Studio — ComfyUI-Independent Local Media Store & Provider Registry (v0.8.0).

Allows Waxa Studio to run standalone without ComfyUI's ``assets.db`` or ``folder_paths``:
- Indexes local image/video/audio files into ``waxa_studio.db``'s ``asset_paths`` table
  using deterministic ``local_<sha1>`` IDs (zero file duplication).
- Resolves ``/view`` and ``/waxa/assets`` requests cleanly when running standalone.
- Manages pluggable generation providers (ComfyUI local/remote, external HTTP APIs).
"""

from __future__ import annotations

import hashlib
import os
import stat
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
AUDIO_EXTS = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"}
ALL_MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS | AUDIO_EXTS

_MIME_BY_EXT = {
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

# Standalone mode has no persistent asset index.  Keep one short-lived directory
# snapshot per media root so pagination, stats and filters do not walk the disk
# over and over.  ``force=True`` is used by the explicit Scan button.
_SCAN_CACHE_LOCK = threading.Lock()
_SCAN_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_SCAN_RECORDED: dict[tuple[str, str], set[str]] = {}
SCAN_CACHE_TTL_SECONDS = 2.0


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


def classify_media_kind(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    return "other"


def local_asset_id_for_path(path: str) -> str:
    norm = os.path.normcase(os.path.abspath(path))
    digest = hashlib.sha1(norm.encode("utf-8", errors="ignore")).hexdigest()[:12]
    return f"local_{digest}"


def register_local_file(path: str) -> dict[str, Any]:
    """Register any local media file in-place into Waxa Studio's ``asset_paths`` table.

    When ComfyUI core is available the file is also ingested into the shared asset
    DB so it appears in the global library; otherwise the deterministic local id
    stays the primary fallback.
    """
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(abs_path)
    local_id = local_asset_id_for_path(abs_path)
    mime = _MIME_BY_EXT.get(os.path.splitext(abs_path)[1].lower(), "application/octet-stream")
    _db()._record_asset_paths({local_id: abs_path})
    comfy_id = _common().register_output_file_id(abs_path, mime)
    primary = comfy_id or local_id
    if comfy_id:
        _db()._record_asset_paths({comfy_id: abs_path})
    return {
        "id": primary,
        "name": os.path.basename(abs_path),
        "path": abs_path,
        "kind": classify_media_kind(abs_path),
        "url": standalone_view_url(abs_path),
        "created_at": os.path.getmtime(abs_path),
    }


def standalone_view_url(path: str) -> str | None:
    """Build a ``/view`` URL relative to ``output_dir()`` for standalone mode."""
    target = os.path.abspath(path)
    out_root = _common().output_dir()
    try:
        if os.path.commonpath([os.path.normcase(out_root), os.path.normcase(target)]) == os.path.normcase(out_root):
            rel = os.path.relpath(target, out_root).replace("\\", "/")
            sub, _, fn = rel.rpartition("/")
            return f"/view?filename={quote(fn)}&subfolder={quote(sub)}&type=output"
    except ValueError:
        pass
    aid = local_asset_id_for_path(target)
    return f"/waxa/media/file?id={quote(aid)}"


def _norm_path(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _inside_root(root: str, target: str) -> bool:
    try:
        return os.path.commonpath([_norm_path(root), _norm_path(target)]) == _norm_path(root)
    except ValueError:
        return False


def _is_link_or_reparse(path: str, st: os.stat_result | None = None) -> bool:
    """True for symlinks, Windows junctions and other reparse-point entries."""

    try:
        if os.path.islink(path):
            return True
        if st is None:
            st = os.stat(path, follow_symlinks=False)
        flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        attrs = int(getattr(st, "st_file_attributes", 0) or 0)
        return bool(flag and attrs & flag)
    except OSError:
        return True


def resolve_local_path(root_dir: str, relative_path: str = "") -> str | None:
    """Resolve a user-supplied relative path below *root_dir*.

    Absolute/UNC paths, parent traversal and symlink/junction escapes all
    return ``None``.  The check uses ``realpath`` so a link inside the output
    directory cannot be used to enumerate an unrelated directory.
    """

    raw = str(relative_path or "").strip()
    if "\x00" in raw:
        return None
    normalized = raw.replace("\\", "/").strip("/")
    if os.path.isabs(raw) or normalized.startswith("//"):
        return None
    drive, _ = os.path.splitdrive(raw)
    if drive:
        return None
    parts = [part for part in normalized.split("/") if part]
    if any(part in {".", ".."} for part in parts):
        return None
    base = os.path.realpath(os.path.abspath(root_dir))
    target = os.path.realpath(os.path.join(base, *parts)) if parts else base
    if not _inside_root(base, target):
        return None
    return target if target == base else os.path.normpath(target)


def clear_scan_cache(root_dir: str | None = None) -> None:
    """Clear the local directory snapshot (tests and explicit rescans)."""

    with _SCAN_CACHE_LOCK:
        if root_dir is None:
            _SCAN_CACHE.clear()
            _SCAN_RECORDED.clear()
            return
        key = _norm_path(root_dir)
        _SCAN_CACHE.pop(key, None)


def _scan_snapshot(base: str, *, force: bool = False) -> list[dict[str, Any]]:
    key = _norm_path(base)
    now = time.monotonic()
    with _SCAN_CACHE_LOCK:
        cached = _SCAN_CACHE.get(key)
        if cached and not force and now < cached[0]:
            return cached[1]
        base_real = os.path.realpath(os.path.abspath(base))
        records: list[dict[str, Any]] = []
        if os.path.isdir(base_real) and not _is_link_or_reparse(base_real):
            for dirpath, dirnames, filenames in os.walk(base_real, followlinks=False):
                if not _inside_root(base_real, os.path.realpath(dirpath)):
                    dirnames[:] = []
                    continue
                kept_dirs: list[str] = []
                for name in dirnames:
                    if name.startswith("."):
                        continue
                    full_dir = os.path.join(dirpath, name)
                    try:
                        dst = os.stat(full_dir, follow_symlinks=False)
                    except OSError:
                        continue
                    if _is_link_or_reparse(full_dir, dst):
                        continue
                    if not _inside_root(base_real, os.path.realpath(full_dir)):
                        continue
                    kept_dirs.append(name)
                dirnames[:] = kept_dirs
                for filename in filenames:
                    ext = os.path.splitext(filename)[1].lower()
                    if ext not in ALL_MEDIA_EXTS or filename.startswith("."):
                        continue
                    full = os.path.join(dirpath, filename)
                    try:
                        st = os.stat(full, follow_symlinks=False)
                    except OSError:
                        continue
                    if _is_link_or_reparse(full, st):
                        continue
                    if not _inside_root(base_real, os.path.realpath(full)):
                        continue
                    records.append({
                        "path": full,
                        "name": filename,
                        "name_lower": filename.lower(),
                        "path_lower": full.lower(),
                        "kind": classify_media_kind(full),
                        "mtime": float(st.st_mtime),
                        "mtime_ns": int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1_000_000_000))),
                        "size": int(st.st_size),
                    })
        records.sort(key=lambda item: (-item["mtime_ns"], item["name_lower"], item["path_lower"]))
        _SCAN_CACHE[key] = (now + SCAN_CACHE_TTL_SECONDS, records)

    # Only add paths that this process has not already registered.  Refreshing
    # the in-memory snapshot must not rewrite every row in asset_paths.
    try:
        db_key = (key, os.path.abspath(_db().db_path()))
    except Exception:  # noqa: BLE001
        db_key = (key, "")
    with _SCAN_CACHE_LOCK:
        seen = set(_SCAN_RECORDED.get(db_key, set()))
    mapping: dict[str, str] = {}
    newly_recorded: set[str] = set()
    for record in records:
        path_key = record["path_lower"]
        if path_key in seen:
            continue
        mapping[local_asset_id_for_path(record["path"])] = record["path"]
        newly_recorded.add(path_key)
    if mapping:
        _db()._record_asset_paths(mapping)
        with _SCAN_CACHE_LOCK:
            _SCAN_RECORDED.setdefault(db_key, set()).update(newly_recorded)
    return records


def _record_to_item(record: dict[str, Any]) -> dict[str, Any]:
    full = str(record["path"])
    mtime = float(record["mtime"])
    return {
        "id": local_asset_id_for_path(full),
        "name": record["name"],
        "title": os.path.splitext(str(record["name"]))[0],
        "path": full,
        "kind": record["kind"],
        "size": int(record["size"]),
        "mtime_ns": int(record["mtime_ns"]),
        "url": standalone_view_url(full),
        "thumb_url": standalone_view_url(full),
        "created_at": mtime,
    }


def scan_local_media(
    root_dir: str | None = None,
    *,
    kind: str = "all",
    query: str = "",
    offset: int = 0,
    limit: int | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Return a full, paginated view of local media without a 1,000-file cap."""

    base = os.path.abspath(root_dir or _common().output_dir())
    records = _scan_snapshot(base, force=force)
    want_kind = (kind or "all").strip().lower()
    if want_kind in {"", "media"}:
        want_kind = "all"
    q = (query or "").strip().lower()
    matched = [
        record
        for record in records
        if (want_kind == "all" or record["kind"] == want_kind)
        and (not q or q in record["name_lower"] or q in record["path_lower"])
    ]
    total = len(matched)
    start = max(0, int(offset or 0))
    if limit is None:
        end = total
    else:
        end = start + max(0, int(limit))
    counts = {"image": 0, "video": 0, "audio": 0}
    for record in records:
        k = str(record.get("kind") or "")
        if k in counts:
            counts[k] += 1
    counts["total"] = counts["image"] + counts["video"] + counts["audio"]
    return {
        "items": [_record_to_item(record) for record in matched[start:end]],
        "total": total,
        "offset": start,
        "limit": limit,
        "has_more": end < total,
        "scanned": len(records),
        "counts": counts,
    }


def scan_local_directory(
    root_dir: str | None = None,
    *,
    kind: str = "all",
    query: str = "",
    limit: int | None = 200,
    force: bool = False,
) -> list[dict[str, Any]]:
    """Backward-compatible list wrapper around :func:`scan_local_media`."""

    return scan_local_media(
        root_dir,
        kind=kind,
        query=query,
        offset=0,
        limit=limit,
        force=force,
    )["items"]


# ------------------------------------------------------------------ Provider Registry (v0.8.0)


def list_providers() -> list[dict[str, Any]]:
    """Return configured production backends (ComfyUI + external APIs)."""
    comfy_url = os.environ.get("WAXA_COMFYUI_URL", "http://127.0.0.1:8188").strip().rstrip("/")
    providers: list[dict[str, Any]] = [
        {
            "id": "comfyui",
            "name": "ComfyUI",
            "type": "comfyui",
            "endpoint": comfy_url,
            "capabilities": ["image", "video", "audio"],
            "enabled": bool(comfy_url),
        },
        {
            "id": "local_import",
            "name": "Local Folder / Manual Import",
            "type": "local",
            "endpoint": _common().output_dir(),
            "capabilities": ["image", "video", "audio"],
            "enabled": True,
        },
    ]
    raw_extra = os.environ.get("WAXA_PROVIDERS_JSON", "").strip()
    if raw_extra:
        import json

        try:
            extra = json.loads(raw_extra)
            if isinstance(extra, list):
                for item in extra:
                    if isinstance(item, dict) and item.get("id"):
                        providers.append(item)
        except (ValueError, TypeError):
            pass
    return providers
