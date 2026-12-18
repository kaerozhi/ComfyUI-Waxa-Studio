"""Cut and join generated clips into one video, and export a project file.

The editor lives in the browser: it plays the trimmed sequence straight from the
original files, so the preview never waits for an encode and the server only
sees the cuts when the user asks for them. A plan is a list of ``(id, in, out)``
— a few hundred bytes — and that is the whole contract.

Limits that are deliberate:

* twenty clips. Every clip is decoded and re-encoded in one ffmpeg pass, so the
  cost is linear in total duration, and a longer timeline is unusable on a
  phone before it is unusable for ffmpeg.
* everything goes through libx264. A stream copy is only valid when every clip
  shares codec, size, frame rate and pixel format — which is exactly the case
  where there is nothing to decide, and never the case when clips have to be
  trimmed and padded.
* the canvas follows the first clip. That is what editors do (sequence settings
  come from the clip you drop first) and it is the only rule that does not make
  the frame jump around while you reorder.

The project export is FCP7 XML (``xmeml``): DaVinci Resolve, Premiere Pro and
Final Cut all read it, and it keeps the original files and cut points so the
edit can continue there instead of being baked into pixels.
"""

from __future__ import annotations

import asyncio
import atexit
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from typing import Any
from urllib.parse import quote
from xml.sax.saxutils import escape

from aiohttp import web

_ROUTES_REGISTERED = False

MAX_CLIPS = 20
MIN_CLIP = 0.2
MAX_EDGE = 3840
MAX_FPS = 60.0
DEFAULT_FPS = 24.0
AUDIO_RATE = 48000
CRF = 20
PRESET = "veryfast"
OUTPUT_SUBDIR = "waxa_stitch"
VIDEO_EXTENSIONS = (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi")
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff")
DEFAULT_IMAGE_DURATION = 2.5
MAX_JOBS = 64

_JOBS: dict[str, dict[str, Any]] = {}
_JOB_LOCK = threading.Lock()
_JOB_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="waxa-stitch")
_ACTIVE_PROCS: set[subprocess.Popen[str]] = set()
_PROC_LOCK = threading.Lock()


def _cleanup_procs() -> None:
    with _PROC_LOCK:
        procs = list(_ACTIVE_PROCS)
    for proc in procs:
        try:
            if proc.poll() is None:
                proc.kill()
        except OSError:
            pass


atexit.register(_cleanup_procs)


# ------------------------------------------------------------------ environment


def _exe(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    if name == "ffmpeg":
        # ComfyUI ships imageio-ffmpeg for its own video nodes; its binary is a
        # full ffmpeg and is the last thing standing on a machine with no PATH.
        try:
            import imageio_ffmpeg

            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:  # noqa: BLE001 - fall through to the bare name
            return None
    return None


def _common():
    try:
        from . import waxa_common
    except ImportError:
        import waxa_common  # type: ignore

    return waxa_common


def _output_dir() -> str:
    return _common().output_dir()


def _asset_rows(ids: list[str]) -> dict[str, dict[str, Any]]:
    """Lookup ``{name, path, title}`` from the shared asset database helper."""
    return _common().asset_rows(ids)


def _ratio_to_float(value: Any) -> float:
    try:
        text = str(value or "")
        if "/" in text:
            num, den = text.split("/", 1)
            den_f = float(den)
            return float(num) / den_f if den_f else 0.0
        return float(text)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


# ----------------------------------------------------------------------- probing


def _probe_ffprobe(path: str) -> dict[str, Any] | None:
    exe = _exe("ffprobe")
    if not exe:
        return None
    cmd = [
        exe,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        path,
    ]
    try:
        done = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    try:
        data = json.loads(done.stdout or "{}")
    except ValueError:
        return None

    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        return None

    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    rotation = 0
    for side in video.get("side_data_list") or []:
        if "rotation" in side:
            rotation = int(float(side.get("rotation") or 0))
            break
    if not rotation:
        rotation = int(_ratio_to_float((video.get("tags") or {}).get("rotate")))
    if abs(rotation) % 180 == 90:
        width, height = height, width

    fps = _ratio_to_float(video.get("avg_frame_rate")) or _ratio_to_float(
        video.get("r_frame_rate")
    )
    duration = _ratio_to_float((data.get("format") or {}).get("duration"))
    return {
        "width": width,
        "height": height,
        "fps": fps or DEFAULT_FPS,
        "duration": duration,
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
        "rotation": rotation,
    }


def _probe_av(path: str) -> dict[str, Any] | None:
    try:
        import av
    except Exception:  # noqa: BLE001 - no probe available at all
        return None
    try:
        with av.open(path) as container:
            stream = container.streams.video[0] if container.streams.video else None
            if stream is None:
                return None
            width = int(stream.codec_context.width or 0)
            height = int(stream.codec_context.height or 0)
            rotation = 0
            try:
                rotation = int(float((stream.metadata or {}).get("rotate") or 0))
            except (TypeError, ValueError):
                rotation = 0
            if abs(rotation) % 180 == 90:
                width, height = height, width
            fps = float(stream.average_rate) if stream.average_rate else 0.0
            duration = (
                float(container.duration / av.time_base) if container.duration else 0.0
            )
            return {
                "width": width,
                "height": height,
                "fps": fps or DEFAULT_FPS,
                "duration": duration,
                "has_audio": bool(container.streams.audio),
                "rotation": rotation,
            }
    except Exception:  # noqa: BLE001 - a broken file is reported by the caller
        return None


def _probe(path: str) -> dict[str, Any] | None:
    info = _probe_ffprobe(path)
    if info and info.get("width") and info.get("duration"):
        return info
    fallback = _probe_av(path)
    if fallback and fallback.get("width") and fallback.get("duration"):
        return fallback
    return info or fallback


# --------------------------------------------------------------------- planning


def _clip_durations(clips: list[dict[str, Any]]) -> float:
    return sum(max(0.0, clip["duration"]) for clip in clips)


def _even(value: float) -> int:
    return max(2, int(round(value / 2)) * 2)


def _plan(
    clips: list[dict[str, Any]], height_cap: int, fps_choice: float | None
) -> tuple[int, int, float]:
    first = clips[0]["info"]
    width = float(first.get("width") or 0)
    height = float(first.get("height") or 0)
    if width <= 0 or height <= 0:
        raise ValueError("无法读取第一段视频的画面尺寸。")
    if height_cap:
        scale = height_cap / height
        width, height = width * scale, height_cap
    longest = max(width, height)
    if longest > MAX_EDGE:
        shrink = MAX_EDGE / longest
        width, height = width * shrink, height * shrink
    if fps_choice:
        fps = float(fps_choice)
    else:
        fps = max(float(clip["info"].get("fps") or DEFAULT_FPS) for clip in clips)
    fps = min(MAX_FPS, max(1.0, fps))
    return _even(width), _even(height), round(fps, 3)


def _probe_image(path: str) -> dict[str, Any] | None:
    try:
        from PIL import Image, ImageOps

        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img)
            w, h = img.size
        if w <= 0 or h <= 0:
            return None
        return {
            "width": int(w),
            "height": int(h),
            "fps": DEFAULT_FPS,
            "duration": DEFAULT_IMAGE_DURATION,
            "has_audio": False,
            "is_image": True,
        }
    except Exception:  # noqa: BLE001
        return None


def _normalise(raw: Any, rows: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """``[{id, in, out, duration?}]`` from the request, supporting video and still-image clips."""
    clips = []
    for entry in raw or []:
        if not isinstance(entry, dict):
            continue
        asset_id = str(entry.get("id") or "")
        row = rows.get(asset_id)
        if not row or not row.get("path") or not os.path.isfile(row["path"]):
            continue
        ext = os.path.splitext(row["path"])[1].lower()
        if ext in IMAGE_EXTENSIONS:
            info = _probe_image(row["path"])
            if not info:
                continue
            try:
                raw_dur = entry.get("duration") or entry.get("seconds") or entry.get("out") or DEFAULT_IMAGE_DURATION
                dur = float(raw_dur)
            except (TypeError, ValueError) as error:
                raise ValueError("图片分镜时长必须是数字。") from error
            dur = max(MIN_CLIP, min(60.0, dur))
            clips.append(
                {
                    "id": asset_id,
                    "path": row["path"],
                    "name": row.get("title") or row.get("name") or os.path.basename(row["path"]),
                    "info": {**info, "duration": dur},
                    "in": 0.0,
                    "out": round(dur, 3),
                    "duration": round(dur, 3),
                    "is_image": True,
                }
            )
            continue
        if ext not in VIDEO_EXTENSIONS:
            continue
        info = _probe(row["path"])
        if not info or float(info.get("duration") or 0) <= 0:
            continue
        total = float(info["duration"])
        try:
            raw_in = float(entry.get("in") if entry.get("in") is not None else 0.0)
            raw_out = float(entry.get("out") if entry.get("out") is not None else total)
        except (TypeError, ValueError) as error:
            raise ValueError("裁剪时间点必须是数字。") from error
        start = max(0.0, min(total, raw_in))
        end = raw_out
        if end <= 0 or end > total:
            end = total
        if end - start < MIN_CLIP:
            if total <= MIN_CLIP:
                start, end = 0.0, total
            elif start + MIN_CLIP <= total:
                end = start + MIN_CLIP
            else:
                start = max(0.0, total - MIN_CLIP)
                end = total
        clips.append(
            {
                "id": asset_id,
                "path": row["path"],
                "name": row.get("title") or row.get("name") or os.path.basename(row["path"]),
                "info": info,
                "in": round(start, 3),
                "out": round(end, 3),
                "duration": round(end - start, 3),
            }
        )
    return clips


# ---------------------------------------------------------------------- command


def _build_command(
    ffmpeg: str,
    clips: list[dict[str, Any]],
    width: int,
    height: int,
    fps: float,
    fit: str,
    keep_audio: bool,
    out_path: str,
) -> list[str]:
    cmd = [ffmpeg, "-hide_banner", "-y", "-progress", "pipe:1", "-nostats"]

    count = len(clips)
    for clip in clips:
        if clip.get("is_image") or clip["info"].get("is_image"):
            cmd += [
                "-loop",
                "1",
                "-framerate",
                f"{fps:g}",
                "-t",
                f"{clip['duration']:.3f}",
                "-i",
                clip["path"],
            ]
        else:
            # Input-side seek plus an explicit length: accurate with a re-encode and
            # far cheaper than decoding from zero on a five-minute clip.
            cmd += [
                "-ss",
                f"{clip['in']:.3f}",
                "-t",
                f"{clip['duration']:.3f}",
                "-i",
                clip["path"],
            ]

    silent_audio: dict[int, int] = {}
    if keep_audio:
        missing = [i for i, clip in enumerate(clips) if not clip["info"].get("has_audio")]
        for slot, index in enumerate(missing):
            clip = clips[index]
            cmd += [
                "-f",
                "lavfi",
                "-t",
                f"{clip['duration']:.3f}",
                "-i",
                f"anullsrc=r={AUDIO_RATE}:cl=stereo",
            ]
            silent_audio[index] = count + slot

    chains: list[str] = []
    for index, clip in enumerate(clips):
        if fit == "cover":
            geometry = (
                f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height}"
            )
        elif fit == "stretch":
            geometry = f"scale={width}:{height}"
        else:
            geometry = (
                f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black"
            )
        # fps first: a 60fps clip mixed with 24 has to land on the same grid
        # before concat, and setsar keeps a non-square source from drifting.
        chains.append(
            f"[{index}:v]fps={fps:g},{geometry},setsar=1,setpts=PTS-STARTPTS,format=yuv420p[v{index}]"
        )
        if keep_audio:
            audio_index = silent_audio.get(index, index)
            chains.append(
                f"[{audio_index}:a]aresample={AUDIO_RATE},"
                f"aformat=channel_layouts=stereo,"
                f"apad,atrim=duration={clip['duration']:.3f},asetpts=PTS-STARTPTS[a{index}]"
            )

    if keep_audio:
        joined = "".join(f"[v{i}][a{i}]" for i in range(count))
        chains.append(f"{joined}concat=n={count}:v=1:a=1[vout][aout]")
    else:
        joined = "".join(f"[v{i}]" for i in range(count))
        chains.append(f"{joined}concat=n={count}:v=1:a=0[vout]")

    cmd += [
        "-filter_complex",
        ";".join(chains),
        "-map",
        "[vout]",
        "-c:v",
        "libx264",
        "-preset",
        PRESET,
        "-crf",
        str(CRF),
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
    ]
    if keep_audio:
        cmd += ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k", "-ar", str(AUDIO_RATE)]
    cmd += ["-r", f"{fps:g}", out_path]
    return cmd


# ------------------------------------------------------------------------ jobs


def _job_update(job_id: str, **fields: Any) -> None:
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if job is not None:
            job.update(fields)


def _prune_jobs() -> None:
    with _JOB_LOCK:
        if len(_JOBS) <= MAX_JOBS:
            return
        finished = [
            (jid, float(job.get("created") or 0.0))
            for jid, job in _JOBS.items()
            if job.get("state") != "running"
        ]
        finished.sort(key=lambda item: item[1])
        for jid, _ in finished[: max(0, len(_JOBS) - MAX_JOBS)]:
            _JOBS.pop(jid, None)


def _remove_partial(path: str) -> None:
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def _run_job(
    job_id: str,
    cmd: list[str],
    total: float,
    out_path: str,
    filename: str,
    subfolder: str = OUTPUT_SUBDIR,
    project_id: str = "",
    episode_id: str = "",
    cut_title: str = "",
) -> None:
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError as error:
        _remove_partial(out_path)
        _common().log_exception("ffmpeg_launch", error)
        _job_update(job_id, state="error", message="无法启动 ffmpeg，请确认已安装 ffmpeg。")
        return

    with _PROC_LOCK:
        _ACTIVE_PROCS.add(proc)

    timed_out = threading.Event()
    timeout_sec = max(300.0, float(total) * 20.0)

    def _kill_on_timeout() -> None:
        timed_out.set()
        try:
            if proc.poll() is None:
                proc.kill()
        except OSError:
            pass

    watchdog = threading.Timer(timeout_sec, _kill_on_timeout)
    watchdog.daemon = True
    watchdog.start()

    tail: list[str] = []
    code = -1
    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.strip()
            if line:
                tail.append(line)
                if len(tail) > 40:
                    del tail[:-40]
            match = re.match(r"out_time_ms=(\d+)", line)
            if match and total > 0:
                seconds = int(match.group(1)) / 1_000_000
                percent = min(99, int(seconds / total * 100))
                if percent > 0:
                    _job_update(job_id, percent=percent)
            elif line == "progress=end":
                _job_update(job_id, percent=99)
        code = proc.wait()
    except Exception as error:  # noqa: BLE001
        try:
            if proc.poll() is None:
                proc.kill()
        except OSError:
            pass
        _remove_partial(out_path)
        _common().log_exception("ffmpeg_run", error)
        _job_update(job_id, state="error", message="视频拼接执行异常，请稍后重试。")
        return
    finally:
        watchdog.cancel()
        with _PROC_LOCK:
            _ACTIVE_PROCS.discard(proc)

    if timed_out.is_set():
        _remove_partial(out_path)
        _job_update(job_id, state="error", message="ffmpeg 转码超时已中止。")
        return
    if code != 0:
        _remove_partial(out_path)
        detail = "；".join(tail[-3:])
        _common().log_exception("ffmpeg_exit", RuntimeError(f"ffmpeg exit {code}: {detail}"))
        _job_update(job_id, state="error", message=f"ffmpeg 处理失败（退出码 {code}），详情见本地日志。")
        return

    _register(out_path, filename, "video/mp4")
    if project_id and episode_id:
        try:
            try:
                from . import studio_db as _sdb
            except ImportError:
                import studio_db as _sdb  # type: ignore
            aid = _sdb._find_or_register_asset_id(out_path)
            if aid:
                _sdb.record_cut(project_id, episode_id, cut_title or filename, aid, round(total, 2))
        except Exception as error:  # noqa: BLE001
            print(f"[waxa-tools] record cut skipped: {error}")
    _job_update(
        job_id,
        state="done",
        percent=100,
        result={
            "path": out_path,
            "filename": filename,
            "subfolder": subfolder,
        },
    )


def _register(path: str, filename: str, mime: str) -> None:
    """Show the new clip without waiting for a full library scan."""
    _common().register_output_asset(path, filename, mime, label="stitch")


def _unique_path() -> tuple[str, str]:
    return _common().unique_output_path(OUTPUT_SUBDIR, "stitch", "mp4")


# ---------------------------------------------------------------------- project


def _frames(seconds: float, timebase: int) -> int:
    return int(round(max(0.0, seconds) * timebase))


def _path_url(path: str) -> str:
    return "file://localhost/" + quote(path.replace("\\", "/"), safe="/:")


def _xmeml(
    clips: list[dict[str, Any]],
    width: int,
    height: int,
    fps: float,
    keep_audio: bool,
    name: str,
) -> str:
    timebase = max(1, int(round(fps)))
    ntsc = "TRUE" if abs(fps - round(fps)) > 0.02 else "FALSE"
    total = _clip_durations(clips)

    def frames(seconds: float) -> int:
        return _frames(seconds, timebase)

    lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<!DOCTYPE xmeml>",
        '<xmeml version="5">',
        '  <sequence id="waxa-sequence">',
        f"    <name>{escape(name)}</name>",
        f"    <duration>{frames(total)}</duration>",
        f"    <rate><timebase>{timebase}</timebase><ntsc>{ntsc}</ntsc></rate>",
        "    <media>",
        "      <video>",
        "        <format><samplecharacteristics>"
        f"<rate><timebase>{timebase}</timebase><ntsc>{ntsc}</ntsc></rate>"
        f"<width>{width}</width><height>{height}</height>"
        "<anamorphic>FALSE</anamorphic>"
        "<pixelaspectratio>square</pixelaspectratio>"
        "<fielddominance>none</fielddominance>"
        "</samplecharacteristics></format>",
        "        <track>",
    ]

    cursor = 0.0
    for index, clip in enumerate(clips, start=1):
        info = clip["info"]
        source_duration = float(info.get("duration") or 0)
        lines += [
            f'          <clipitem id="clipitem-{index}">',
            f"            <name>{escape(str(clip['name']))}</name>",
            f"            <duration>{frames(source_duration)}</duration>",
            f"            <rate><timebase>{timebase}</timebase><ntsc>{ntsc}</ntsc></rate>",
            f"            <start>{frames(cursor)}</start>",
            f"            <end>{frames(cursor + clip['duration'])}</end>",
            f"            <in>{frames(clip['in'])}</in>",
            f"            <out>{frames(clip['in'] + clip['duration'])}</out>",
            f'            <file id="file-{index}">',
            f"              <name>{escape(os.path.basename(clip['path']))}</name>",
            f"              <pathurl>{escape(_path_url(clip['path']))}</pathurl>",
            f"              <rate><timebase>{timebase}</timebase><ntsc>{ntsc}</ntsc></rate>",
            f"              <duration>{frames(source_duration)}</duration>",
            "              <media><video><samplecharacteristics>"
            f"<width>{int(info.get('width') or width)}</width>"
            f"<height>{int(info.get('height') or height)}</height>"
            "</samplecharacteristics></video></media>",
            "            </file>",
            "          </clipitem>",
        ]
        cursor += clip["duration"]

    lines += ["        </track>", "      </video>"]

    if keep_audio:
        lines += [
            "      <audio>",
            "        <format><samplecharacteristics>"
            "<depth>16</depth><samplerate>48000</samplerate>"
            "</samplecharacteristics></format>",
            "        <track>",
        ]
        cursor = 0.0
        for index, clip in enumerate(clips, start=1):
            length = clip["duration"]
            if clip["info"].get("has_audio"):
                lines += [
                    f'          <clipitem id="clipitem-audio-{index}">',
                    f"            <name>{escape(str(clip['name']))}</name>",
                    f"            <duration>{frames(float(clip['info'].get('duration') or 0))}</duration>",
                    f"            <rate><timebase>{timebase}</timebase><ntsc>{ntsc}</ntsc></rate>",
                    f"            <start>{frames(cursor)}</start>",
                    f"            <end>{frames(cursor + length)}</end>",
                    f"            <in>{frames(clip['in'])}</in>",
                    f"            <out>{frames(clip['in'] + length)}</out>",
                    f'            <file id="file-{index}" />',
                    "            <sourcetrack><mediatype>audio</mediatype>"
                    "<trackindex>1</trackindex></sourcetrack>",
                    "          </clipitem>",
                ]
            cursor += length
        lines += ["        </track>", "      </audio>"]

    lines += [
        "    </media>",
        "  </sequence>",
        "</xmeml>",
        "",
    ]
    return "\n".join(lines)


# ----------------------------------------------------------------------- routes


def _probe_clips_sync(ids: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    rows = _asset_rows(ids)
    clips = []
    skipped = []
    for asset_id in ids:
        row = rows.get(asset_id)
        if not row or not row.get("path") or not os.path.isfile(row["path"]):
            skipped.append(asset_id)
            continue
        if os.path.splitext(row["path"])[1].lower() not in VIDEO_EXTENSIONS:
            skipped.append(asset_id)
            continue
        info = _probe(row["path"])
        if not info or float(info.get("duration") or 0) <= 0:
            skipped.append(asset_id)
            continue
        clips.append(
            {
                "id": asset_id,
                "name": row.get("title") or row.get("name"),
                "duration": round(float(info["duration"]), 3),
                "width": int(info.get("width") or 0),
                "height": int(info.get("height") or 0),
                "fps": round(float(info.get("fps") or DEFAULT_FPS), 3),
                "has_audio": bool(info.get("has_audio")),
            }
        )
    return clips, skipped


def _prepare_clips_sync(requested: list[Any]) -> list[dict[str, Any]]:
    ids = [str(item.get("id") or "") for item in requested if isinstance(item, dict)]
    rows = _asset_rows(ids)
    return _normalise(requested, rows)


def _write_project_xml_sync(xml: str) -> tuple[str, str]:
    out_dir = os.path.join(_output_dir(), OUTPUT_SUBDIR)
    os.makedirs(out_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    suffix = 1
    while True:
        filename = (
            f"waxa_stitch_{stamp}.xml"
            if suffix == 1
            else f"waxa_stitch_{stamp}_{suffix}.xml"
        )
        path = os.path.join(out_dir, filename)
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
        except FileExistsError:
            suffix += 1
            continue
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(xml)
        return filename, path


async def _read_json_dict(request: web.Request) -> dict[str, Any] | None:
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        return None
    return payload if isinstance(payload, dict) else None


async def probe(request: web.Request) -> web.Response:
    payload = await _read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)

    raw_ids = payload.get("ids") or []
    if not isinstance(raw_ids, list):
        return web.json_response({"error": "invalid_ids"}, status=400)
    ids = [str(value) for value in raw_ids if value]
    if not ids:
        return web.json_response({"error": "no_ids"}, status=400)

    clips, skipped = await asyncio.to_thread(_probe_clips_sync, ids)
    return web.json_response(
        {"ok": True, "clips": clips, "skipped": skipped, "max_clips": MAX_CLIPS},
        headers={"Cache-Control": "no-store"},
    )


async def stitch(request: web.Request) -> web.Response:
    payload = await _read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)

    requested = payload.get("clips") or []
    if not isinstance(requested, list):
        return web.json_response({"error": "bad_input", "message": "clips 必须是数组。"}, status=400)
    if len(requested) < 2:
        return web.json_response(
            {"error": "need_two", "message": "至少要选择两段视频。"}, status=400
        )
    if len(requested) > MAX_CLIPS:
        return web.json_response(
            {
                "error": "too_many",
                "message": f"最多 {MAX_CLIPS} 段，当前选了 {len(requested)} 段。",
            },
            status=400,
        )

    try:
        clips = await asyncio.to_thread(_prepare_clips_sync, requested)
    except ValueError as error:
        return web.json_response(
            {"error": "bad_input", "message": _common().public_validation_message(error)},
            status=400,
        )
    if len(clips) < 2:
        return web.json_response(
            {"error": "no_clips", "message": "选中的资产里可用的视频不足两段。"},
            status=400,
        )

    ffmpeg = _exe("ffmpeg")
    if not ffmpeg:
        return web.json_response(
            {"error": "no_ffmpeg", "message": "没有找到 ffmpeg，无法拼接视频。"},
            status=500,
        )

    try:
        height_cap = int(payload.get("height") or 0)
    except (TypeError, ValueError):
        height_cap = 0
    if height_cap not in (0, 480, 720, 1080):
        height_cap = 0
    try:
        fps_choice = float(payload.get("fps") or 0) or None
    except (TypeError, ValueError):
        fps_choice = None
    if fps_choice not in (None, 24, 25, 30):
        fps_choice = None
    fit = str(payload.get("fit") or "contain")
    if fit not in ("contain", "cover", "stretch"):
        fit = "contain"
    keep_audio = bool(payload.get("audio", True))

    try:
        width, height, fps = _plan(clips, height_cap, fps_choice)
    except ValueError as error:
        return web.json_response(
            {"error": "bad_input", "message": _common().public_validation_message(error)},
            status=400,
        )

    project_id = str(payload.get("project_id") or "").strip()
    episode_id = str(payload.get("episode_id") or "").strip()
    cut_note = str(payload.get("note") or "").strip()
    subfolder = OUTPUT_SUBDIR
    cut_title = ""
    if project_id and episode_id:
        try:
            try:
                from . import studio_db as _sdb
            except ImportError:
                import studio_db as _sdb  # type: ignore
            out_path, filename, subfolder, cut_title = _sdb.reserve_episode_cut_path(
                project_id, episode_id, note=cut_note
            )
        except Exception:  # noqa: BLE001
            out_path, filename = _unique_path()
    else:
        out_path, filename = _unique_path()
    cmd = _build_command(
        ffmpeg, clips, width, height, fps, fit, keep_audio, out_path
    )

    _prune_jobs()
    job_id = uuid.uuid4().hex
    total = _clip_durations(clips)
    with _JOB_LOCK:
        _JOBS[job_id] = {
            "state": "running",
            "percent": 0,
            "message": "",
            "created": time.time(),
            "result": None,
            "title": filename,
        }
    _JOB_EXECUTOR.submit(
        _run_job, job_id, cmd, total, out_path, filename, subfolder, project_id, episode_id, cut_title
    )

    return web.json_response(
        {
            "ok": True,
            "job": job_id,
            "duration": round(total, 3),
            "width": width,
            "height": height,
            "fps": fps,
            "audio": keep_audio,
        },
        headers={"Cache-Control": "no-store"},
    )


async def progress(request: web.Request) -> web.Response:
    job_id = str(request.query.get("job") or "")
    with _JOB_LOCK:
        job = dict(_JOBS.get(job_id) or {})
    if not job:
        return web.json_response({"error": "unknown_job"}, status=404)
    if job.get("result"):
        job["url"] = (
            "/view?filename={name}&subfolder={subfolder}&type=output".format(
                name=quote(str(job["result"]["filename"])),
                subfolder=quote(str(job["result"]["subfolder"])),
            )
        )
    return web.json_response(job, headers={"Cache-Control": "no-store"})


async def project(request: web.Request) -> web.Response:
    payload = await _read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)

    requested = payload.get("clips") or []
    if not isinstance(requested, list) or not requested:
        return web.json_response({"error": "no_clips"}, status=400)
    if len(requested) > MAX_CLIPS:
        return web.json_response(
            {
                "error": "too_many",
                "message": f"最多 {MAX_CLIPS} 段，当前选了 {len(requested)} 段。",
            },
            status=400,
        )

    try:
        clips = await asyncio.to_thread(_prepare_clips_sync, requested)
    except ValueError as error:
        return web.json_response(
            {"error": "bad_input", "message": _common().public_validation_message(error)},
            status=400,
        )
    if not clips:
        return web.json_response({"error": "no_clips"}, status=400)

    try:
        height_cap = int(payload.get("height") or 0)
    except (TypeError, ValueError):
        height_cap = 0
    if height_cap not in (0, 480, 720, 1080):
        height_cap = 0
    try:
        fps_choice = float(payload.get("fps") or 0) or None
    except (TypeError, ValueError):
        fps_choice = None
    if fps_choice not in (None, 24, 25, 30):
        fps_choice = None
    keep_audio = bool(payload.get("audio", True))

    try:
        width, height, fps = _plan(clips, height_cap, fps_choice)
    except ValueError as error:
        return web.json_response(
            {"error": "bad_input", "message": _common().public_validation_message(error)},
            status=400,
        )

    name = str(payload.get("name") or "").strip()
    if not name:
        name = "waxa " + time.strftime("%Y-%m-%d %H.%M")
    xml = _xmeml(clips, width, height, fps, keep_audio, name)
    filename, path = await asyncio.to_thread(_write_project_xml_sync, xml)

    return web.json_response(
        {
            "ok": True,
            "filename": filename,
            "subfolder": OUTPUT_SUBDIR,
            "path": path,
            "width": width,
            "height": height,
            "fps": fps,
            "url": "/view?filename={name}&subfolder={subfolder}&type=output".format(
                name=quote(filename), subfolder=quote(OUTPUT_SUBDIR)
            ),
        },
        headers={"Cache-Control": "no-store"},
    )


def register_routes() -> None:
    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED or os.environ.get("WAXA_DISABLE_ROUTES") == "1":
        return
    try:
        from server import PromptServer
    except Exception as error:  # noqa: BLE001 - only reached outside ComfyUI
        print(f"[waxa-tools] stitch routes not registered: {error}")
        return
    instance = getattr(PromptServer, "instance", None)
    routes = getattr(instance, "routes", None) if instance else None
    if routes is None:
        return
    routes.post("/waxa/video/probe")(probe)
    routes.post("/waxa/video/stitch")(stitch)
    routes.get("/waxa/video/progress")(progress)
    routes.post("/waxa/video/project")(project)
    _ROUTES_REGISTERED = True


register_routes()

__all__ = ["register_routes", "_build_command", "_xmeml", "_plan", "_probe"]
