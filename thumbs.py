"""Poster frames for the storyboard list.

A timeline with one ``<video preload="metadata">`` per clip keeps every file
open, hands the decoder a task per element, and on a 57-shot episode costs more
memory than the player itself. What the list actually needs is one still frame,
so the frame is decoded once on the server, cached on disk, and the browser
lazy-loads a small JPEG instead.

``/waxa/media/thumb?id=<asset>&t=<sec>&w=<px>`` — JPEG, immutable once written.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import subprocess
import threading
import time
import uuid
import weakref
from typing import Any

from aiohttp import web

CACHE_LIMIT = 6000
PRUNE_INTERVAL = 900  # seconds between size checks
DEFAULT_WIDTH = 320
MIN_WIDTH = 96
MAX_WIDTH = 1280

_semaphores: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = weakref.WeakKeyDictionary()
_inflight_locks: dict[str, tuple[asyncio.Lock, int]] = {}
_prune_lock = threading.Lock()
_last_prune = 0.0
_ROUTES_REGISTERED = False


def _common():
    try:
        from . import waxa_common
    except ImportError:  # standalone top-level import
        import waxa_common  # type: ignore
    return waxa_common


# --------------------------------------------------------------------------- paths


def thumbs_dir() -> str:
    override = os.environ.get("WAXA_THUMB_DIR")
    if override:
        return os.path.abspath(override)
    base = _common().user_dir()
    return os.path.join(os.path.abspath(base), "waxa", "thumbs")


def cache_key(path: str, at: float, width: int) -> str:
    """Path + mtime + size, so a re-rendered file gets a new thumbnail."""
    try:
        stat = os.stat(path)
        stamp = f"{stat.st_mtime_ns}:{stat.st_size}"
    except OSError:
        stamp = "missing"
    raw = f"{path}|{stamp}|{float(at):.2f}|{int(width)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def clamp_width(value: Any) -> int:
    try:
        width = int(float(value))
    except (TypeError, ValueError):
        return DEFAULT_WIDTH
    return max(MIN_WIDTH, min(MAX_WIDTH, width))


def clamp_at(value: Any) -> float:
    try:
        at = float(value)
    except (TypeError, ValueError):
        return 0.0
    if at != at or at in (float("inf"), float("-inf")):  # NaN / inf
        return 0.0
    return max(0.0, min(600.0, at))


# ------------------------------------------------------------------------ decoding


def _decode_pyav(path: str, at: float, width: int, target: str) -> bool:
    """One frame, the first one at or just after ``at``. PyAV ships with ComfyUI."""
    try:
        import av  # noqa: PLC0415 - optional dependency
    except Exception:  # noqa: BLE001
        return False
    try:
        from PIL import Image  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return False
    try:
        with av.open(path, mode="r") as container:
            if not container.streams.video:
                return False
            stream = container.streams.video[0]
            if at > 0:
                try:
                    container.seek(int(at * av.time_base), any_frame=False, backward=True)
                except Exception:  # noqa: BLE001 - a short clip starts at 0 anyway
                    pass
            wanted = max(0.0, at - 0.05)
            chosen = None
            last = None
            for frame in container.decode(stream):
                last = frame
                if frame.time is None or frame.time + 0.001 >= wanted:
                    chosen = frame
                    break
                if frame.time >= at:
                    chosen = frame
                    break
            frame = chosen or last
            if frame is None:
                return False
            image = frame.to_image()
    except Exception:  # noqa: BLE001 - an odd codec just costs a thumbnail
        return False
    longest = max(1, int(width))
    image = image.convert("RGB")
    if image.width > longest:
        ratio = longest / float(image.width)
        image = image.resize((longest, max(1, round(image.height * ratio))))
    image.save(target, "JPEG", quality=82, optimize=True)
    return True


def _decode_ffmpeg(path: str, at: float, width: int, target: str) -> bool:
    exe = os.environ.get("WAXA_FFMPEG") or shutil.which("ffmpeg")
    if not exe:
        return False
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    command = [
        exe,
        "-y",
        "-loglevel",
        "error",
        "-ss",
        f"{max(0.0, at):.3f}",
        "-i",
        path,
        "-frames:v",
        "1",
        "-vf",
        f"scale={int(width)}:-2",
        "-q:v",
        "4",
        target,
    ]
    try:
        subprocess.run(command, check=False, timeout=30, creationflags=flags)
    except Exception:  # noqa: BLE001
        return False
    return os.path.isfile(target) and os.path.getsize(target) > 0


def make_thumb(path: str, at: float, width: int) -> str | None:
    """Write (or reuse) one JPEG and return its path."""
    directory = thumbs_dir()
    os.makedirs(directory, exist_ok=True)
    target = os.path.join(directory, cache_key(path, at, width) + ".jpg")
    if os.path.isfile(target) and os.path.getsize(target) > 0:
        return target
    partial = f"{target}.{uuid.uuid4().hex[:8]}.part"
    for decode in (_decode_pyav, _decode_ffmpeg):
        try:
            if decode(path, at, width, partial) and os.path.getsize(partial) > 0:
                os.replace(partial, target)
                return target
        except Exception:  # noqa: BLE001
            pass
        finally:
            if os.path.exists(partial):
                try:
                    os.remove(partial)
                except OSError:
                    pass
    return None


def prune_cache(force: bool = False) -> int:
    """Drop the oldest half when the cache grows past its limit."""
    global _last_prune
    with _prune_lock:
        now = time.time()
        if not force and now - _last_prune < PRUNE_INTERVAL:
            return 0
        _last_prune = now
    directory = thumbs_dir()
    if not os.path.isdir(directory):
        return 0
    try:
        entries = [
            (os.path.join(directory, name), os.path.getmtime(os.path.join(directory, name)))
            for name in os.listdir(directory)
            if name.endswith(".jpg")
        ]
    except OSError:
        return 0
    if len(entries) <= CACHE_LIMIT:
        return 0
    entries.sort(key=lambda item: item[1])
    removed = 0
    for path, _ in entries[: len(entries) // 2]:
        try:
            os.remove(path)
            removed += 1
        except OSError:
            pass
    return removed


# -------------------------------------------------------------------------- routes


def _projects_module():
    try:
        from . import projects  # type: ignore

        return projects
    except ImportError:  # standalone import (tests, tooling)
        import projects  # type: ignore

        return projects


def _asset_path(asset_id: str) -> tuple[str, str]:
    """Resolve an asset id to (file path, kind) using the asset manager's index."""
    if not asset_id:
        return "", ""
    try:
        projects = _projects_module()
        stitch = projects._stitch_module()
        rows = stitch._asset_rows([asset_id])
    except Exception:  # noqa: BLE001 - a broken library is a missing thumbnail
        return "", ""
    row = rows.get(asset_id) or {}
    path = row.get("path") or ""
    if not path or not os.path.isfile(path):
        try:
            try:
                from . import studio_db  # type: ignore
            except ImportError:
                import studio_db  # type: ignore
            resolved = studio_db.resolve_media_map([asset_id]).get(asset_id) or {}
            path = str(resolved.get("path") or "")
        except Exception:  # noqa: BLE001
            path = ""
    if not path or not os.path.isfile(path):
        return "", ""
    return path, projects._suffix_kind(path)


def _sem() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _semaphores.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(2)
        _semaphores[loop] = sem
    return sem


def _lookup_cached(path: str, at: float, width: int) -> tuple[str, str]:
    key = cache_key(path, at, width)
    cached = os.path.join(thumbs_dir(), key + ".jpg")
    if os.path.isfile(cached) and os.path.getsize(cached) > 0:
        return key, cached
    return key, ""


async def media_thumb(request: web.Request) -> web.Response:
    asset_id = (request.query.get("id") or "").strip()
    if not asset_id:
        return web.json_response({"error": "id_required"}, status=400)
    at = clamp_at(request.query.get("t"))
    width = clamp_width(request.query.get("w"))
    path, kind = await asyncio.to_thread(_asset_path, asset_id)
    if not path:
        return web.json_response({"error": "not_found"}, status=404)
    if kind == "image":
        # Still images are already small: send the browser to the real file.
        try:
            url = _projects_module()._view_url(path)
        except Exception:  # noqa: BLE001
            url = None
        if url:
            raise web.HTTPFound(url)
        return web.json_response({"error": "not_found"}, status=404)

    headers = {"Cache-Control": "public, max-age=604800, immutable"}
    key, cached = await asyncio.to_thread(_lookup_cached, path, at, width)
    if cached:
        return web.FileResponse(cached, headers=headers)

    lock_entry = _inflight_locks.get(key)
    if lock_entry is None:
        lock = asyncio.Lock()
        _inflight_locks[key] = (lock, 1)
    else:
        lock, waiters = lock_entry
        _inflight_locks[key] = (lock, waiters + 1)

    target: str | None = None
    try:
        async with lock:
            _, cached = await asyncio.to_thread(_lookup_cached, path, at, width)
            if cached:
                target = cached
            else:
                async with _sem():
                    try:
                        target = await asyncio.to_thread(make_thumb, path, at, width)
                    except Exception:  # noqa: BLE001 - never 500 the list over a poster
                        target = None
    finally:
        cur = _inflight_locks.get(key)
        if cur is not None:
            if cur[1] <= 1:
                _inflight_locks.pop(key, None)
            else:
                _inflight_locks[key] = (cur[0], cur[1] - 1)

    if not target:
        return web.json_response({"error": "no_frame"}, status=404)
    await asyncio.to_thread(prune_cache, False)
    return web.FileResponse(target, headers=headers)


def register_routes() -> None:
    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED or os.environ.get("WAXA_DISABLE_ROUTES") == "1":
        return
    try:
        from server import PromptServer
    except Exception:  # noqa: BLE001 - not running inside ComfyUI
        return
    instance = getattr(PromptServer, "instance", None)
    if instance is None:
        return
    instance.routes.get("/waxa/media/thumb")(media_thumb)
    _ROUTES_REGISTERED = True


register_routes()
