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
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
AUDIO_EXTS = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"}
ALL_MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS | AUDIO_EXTS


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
    """Register any local media file in-place into Waxa Studio's ``asset_paths`` table."""
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(abs_path)
    aid = local_asset_id_for_path(abs_path)
    _db()._record_asset_paths({aid: abs_path})
    return {
        "id": aid,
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


def scan_local_directory(root_dir: str | None = None, *, kind: str = "all", query: str = "", limit: int = 200) -> list[dict[str, Any]]:
    """Index and list media files from a local directory for standalone asset picking."""
    base = os.path.abspath(root_dir or _common().output_dir())
    if not os.path.isdir(base):
        return []
    q = (query or "").strip().lower()
    want_kind = (kind or "all").strip().lower()
    found: list[tuple[float, str]] = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            ext = os.path.splitext(fn)[1].lower()
            if ext not in ALL_MEDIA_EXTS:
                continue
            full = os.path.join(dirpath, fn)
            fkind = classify_media_kind(full)
            if want_kind not in ("", "all") and fkind != want_kind:
                continue
            if q and q not in fn.lower() and q not in full.lower():
                continue
            try:
                mtime = os.path.getmtime(full)
            except OSError:
                mtime = 0.0
            found.append((mtime, full))
    found.sort(key=lambda x: x[0], reverse=True)
    found = found[: max(1, min(limit, 1000))]

    mapping: dict[str, str] = {}
    items: list[dict[str, Any]] = []
    for mtime, full in found:
        aid = local_asset_id_for_path(full)
        mapping[aid] = full
        items.append({
            "id": aid,
            "name": os.path.basename(full),
            "title": os.path.splitext(os.path.basename(full))[0],
            "path": full,
            "kind": classify_media_kind(full),
            "url": standalone_view_url(full),
            "thumb_url": standalone_view_url(full),
            "created_at": mtime,
        })
    if mapping:
        _db()._record_asset_paths(mapping)
    return items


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
