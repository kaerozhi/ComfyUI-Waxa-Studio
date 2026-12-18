"""Stitch selected images into one sheet.

Pick a handful of outputs in the asset manager, get one image you can post. The
sheet is built out of justified rows rather than a grid: every row spans the
full width, each row's height follows from the proportions of the images in it,
and each image fills its slot exactly. No empty cell at the end, no letterbox
bands, and a wide frame naturally ends up alone on its row while portraits pair
up underneath it.

Three limits are deliberate:

* nine images — past that a thumbnail on any feed is unreadable, and 3x3 is the
  shape people already know from WeChat;
* nothing is cropped unless asked for — a mixed selection keeps whole frames and
  only the row heights differ;
* a canvas budget — a 16k x 16k sheet is a gigabyte of RGB inside Pillow and
  will not survive a modest machine.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import sqlite3
import time
import weakref
from typing import Any

from aiohttp import web
from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps

_ROUTES_REGISTERED = False
_COMPOSE_SEMS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)

MAX_IMAGES = 9
BASE_WIDTH = 2000  # sheet width before the height/pixel budget kicks in
MAX_LONG_EDGE = 8192  # ceiling for the requested long edge
MAX_HEIGHT = 5200
MAX_CANVAS_PIXELS = 64_000_000  # ~256 MB as RGB
MAX_GAP = 512
MAX_BORDER = 512
TARGET_ASPECT = 0.85  # width/height we aim for; feeds like 4:5 more than 16:9
WIDE_ASPECT = 1.45  # beyond this a sheet starts to read as a ribbon
AREA_WEIGHT = 0.15  # tie-break: prefer rows whose images are similar in size
OUTPUT_SUBDIR = "waxa_montage"
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff")
FONT_CANDIDATES = (
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "msyh.ttc"),
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "msyhbd.ttc"),
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "simhei.ttf"),
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


# ------------------------------------------------------------------ asset lookup


def _common():
    try:
        from . import waxa_common
    except ImportError:
        import waxa_common  # type: ignore

    return waxa_common


def _db_path() -> str:
    return _common().assets_db_path()


def _output_dir() -> str:
    return _common().output_dir()


def _asset_rows(ids: list[str]) -> dict[str, dict[str, Any]]:
    """id -> {path, name, title} for every id that still exists in the library."""
    return _common().asset_rows(ids)


# ---------------------------------------------------------------------- layout


def _compositions(count: int) -> list[tuple[int, ...]]:
    """Every way to cut ``count`` ordered items into rows; 2**(n-1) at most."""
    result: list[tuple[int, ...]] = []

    def walk(start: int, acc: list[int]) -> None:
        if start == count:
            result.append(tuple(acc))
            return
        for size in range(1, count - start + 1):
            acc.append(size)
            walk(start + size, acc)
            acc.pop()

    walk(0, [])
    return result


def _candidates(count: int, mode: str, rows: int, cols: int) -> list[tuple[int, ...]]:
    """Row shapes worth scoring: everything for auto, a subset when pinned."""
    every = _compositions(count)
    if mode == "rows" and rows > 0:
        want = max(1, min(count, int(rows)))
        picked = [shape for shape in every if len(shape) == want]
    elif mode == "cols" and cols > 0:
        limit = max(1, min(count, int(cols)))
        want = max(1, math.ceil(count / limit))
        picked = [shape for shape in every if len(shape) == want and max(shape) <= limit]
    else:
        picked = every
    return picked or every


def _measure(
    shape: tuple[int, ...], aspects: list[float], width: float, gap: int
) -> tuple[list[float], float]:
    """Row heights (px) for one shape, plus the total image height."""
    heights: list[float] = []
    cursor = 0
    for size in shape:
        span = aspects[cursor : cursor + size]
        usable = max(1.0, width - gap * (size - 1))
        heights.append(usable / sum(span))
        cursor += size
    total = sum(heights) + gap * (len(shape) - 1)
    return heights, total


def _score(shape: tuple[int, ...], aspects: list[float], width: float, gap: int) -> float:
    """Lower is better: canvas close to a feed-friendly ratio, cells close in size."""
    heights, total = _measure(shape, aspects, width, gap)
    canvas = max(1e-6, width / max(1e-6, total))
    score = abs(math.log(canvas / TARGET_ASPECT))
    if canvas > WIDE_ASPECT:
        score += 0.6 * math.log(canvas / WIDE_ASPECT)
    areas: list[float] = []
    cursor = 0
    for size, height in zip(shape, heights):
        for aspect in aspects[cursor : cursor + size]:
            areas.append(aspect * height * height)
        cursor += size
    score += AREA_WEIGHT * math.log(max(areas) / max(1e-6, min(areas)))
    return score


def _plan(
    aspects: list[float], mode: str, rows: int, cols: int, width: float, gap: int
) -> tuple[int, ...]:
    """Pick the row shape: a wide frame earns its own row, the rest pair up."""
    if len(aspects) == 2 and not (mode in ("rows", "cols") and (rows or cols)):
        # Two images always go side by side: stacking two frames into a 1:2
        # column is never what a pair of outputs wants.
        return (2,)
    best: tuple[float, tuple[int, ...]] | None = None
    for shape in sorted(_candidates(len(aspects), mode, rows, cols), key=len):
        score = _score(shape, aspects, width, gap)
        if best is None or score < best[0]:
            best = (score, shape)
    return best[1] if best else tuple(1 for _ in aspects)


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in FONT_CANDIDATES:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _elide(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> str:
    if not text or max_width <= 0:
        return text
    if draw.textlength(text, font=font) <= max_width:
        return text
    ellipsis = "…"
    trimmed = text
    while trimmed and draw.textlength(trimmed + ellipsis, font=font) > max_width:
        trimmed = trimmed[:-1]
    return (trimmed + ellipsis) if trimmed else ellipsis


def _parse_background(value: str, transparent: bool) -> tuple[tuple[int, ...], str]:
    if transparent:
        return (0, 0, 0, 0), "RGBA"
    raw = (value or "#ffffff").strip()
    try:
        rgb = ImageColor.getrgb(raw)
    except ValueError:
        rgb = (255, 255, 255)
    return rgb[:3], "RGB"


def _text_color(fill: tuple[int, ...]) -> tuple[int, ...]:
    """Dark text on a light sheet, light text on a dark one."""
    r, g, b = (fill + (255, 255, 255))[:3]
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    return (32, 32, 32) if luma > 140 else (245, 245, 245)


def _geometry(
    aspects: list[float],
    *,
    mode: str,
    rows: int,
    cols: int,
    fit: str,
    gap: int,
    titles: bool,
    main_title: str,
    width: float,
) -> dict[str, Any]:
    """Every length a sheet of this width needs. Everything scales with width."""
    shape = _plan(aspects, mode, rows, cols, width, gap)

    # "contain" keeps every frame's own proportions, so a slot always matches
    # its image exactly and nothing is cropped. "cover" first gives each row one
    # shared shape, which makes a mixed row read as a band and crops the excess.
    slot_aspects = list(aspects)
    if fit == "cover":
        slot_aspects = []
        cursor = 0
        for size in shape:
            mean = sum(aspects[cursor : cursor + size]) / size
            slot_aspects.extend([mean] * size)
            cursor += size
    heights, _ = _measure(shape, slot_aspects, width, gap)

    title_font_size = max(14, min(40, int(width * 0.02))) if titles else 0
    caption_h = int(title_font_size * 1.7) if titles else 0
    main_font_size = max(20, min(64, int(width * 0.03))) if main_title else 0
    main_h = int(main_font_size * 1.9) if main_title else 0
    total_w = width + gap * 2
    total_h = (
        gap * 2
        + main_h
        + sum(heights)
        + caption_h * len(heights)
        + gap * (len(heights) - 1)
    )

    # Budget: shrink the whole sheet uniformly rather than refuse the job.
    shrink = 1.0
    if total_h > MAX_HEIGHT:
        shrink = MAX_HEIGHT / total_h
    if total_w * total_h * shrink * shrink > MAX_CANVAS_PIXELS:
        shrink = min(shrink, math.sqrt(MAX_CANVAS_PIXELS / (total_w * total_h)))
    note = ""
    if shrink < 1.0:
        width *= shrink
        heights = [height * shrink for height in heights]
        title_font_size = max(10, int(title_font_size * shrink)) if titles else 0
        main_font_size = max(12, int(main_font_size * shrink)) if main_title else 0
        caption_h = int(title_font_size * 1.7) if titles else 0
        main_h = int(main_font_size * 1.9) if main_title else 0
        total_w = width + gap * 2
        total_h = (
            gap * 2
            + main_h
            + sum(heights)
            + caption_h * len(heights)
            + gap * (len(heights) - 1)
        )
        note = "已按画布上限等比缩小。"

    return {
        "shape": shape,
        "slot_aspects": slot_aspects,
        "heights": heights,
        "title_font_size": title_font_size,
        "main_font_size": main_font_size,
        "caption_h": caption_h,
        "main_h": main_h,
        "content_w": max(1, int(round(width))),
        "total_w": total_w,
        "total_h": total_h,
        "note": note,
    }


def _open_for_montage(path: str) -> Image.Image:
    with Image.open(path) as raw:
        img = ImageOps.exif_transpose(raw)
        if img is raw:
            img = raw.copy()
        else:
            img.load()
    if img.mode not in ("RGB", "RGBA"):
        has_alpha = "A" in img.getbands() or (
            img.mode == "P" and "transparency" in img.info
        )
        img = img.convert("RGBA" if has_alpha else "RGB")
    return img


def _probe_dimensions(path: str) -> tuple[int, int]:
    with Image.open(path) as raw:
        w, h = raw.size
        orientation = raw.getexif().get(274, 1)
    if orientation in (5, 6, 7, 8):
        return h, w
    return w, h


def build_montage(
    items: list[dict[str, Any]],
    *,
    mode: str = "auto",
    rows: int = 0,
    cols: int = 0,
    gap: int = 0,
    border: int = 0,
    long_edge: int = 0,
    background: str = "#ffffff",
    transparent: bool = False,
    fit: str = "contain",
    titles: bool = False,
    main_title: str = "",
) -> tuple[Image.Image, list[str]]:
    """Compose the sheet. Returns the image plus notes about skipped inputs."""
    notes: list[str] = []
    valid_items: list[tuple[str, str, int, int]] = []
    for item in items:
        path = item["path"]
        try:
            w, h = _probe_dimensions(path)
        except Exception as error:  # noqa: BLE001 - one bad file must not stop the sheet
            _common().log_exception("probe_dimensions", error)
            notes.append(f"{os.path.basename(path)}: 无法读取，已跳过")
            continue
        valid_items.append((path, item.get("title") or "", max(1, w), max(1, h)))
    if not valid_items:
        raise ValueError("没有可用的图片。")

    gap = max(0, min(MAX_GAP, int(gap)))
    border = max(0, min(MAX_BORDER, int(border)))
    long_edge = max(0, min(MAX_LONG_EDGE, int(long_edge)))
    # A sheet wider than the sources only invents soft pixels; allow a modest
    # upscale so a 3-cell row still reads, and never go past the base width.
    widest = max(w for _, _, w, _ in valid_items)
    width = float(min(BASE_WIDTH, max(1200, int(widest * 1.5))))
    aspects = [w / h for _, _, w, h in valid_items]

    def geometry(at: float, gap_px: int) -> dict[str, Any]:
        return _geometry(
            aspects,
            mode=mode,
            rows=rows,
            cols=cols,
            fit=fit,
            gap=gap_px,
            titles=titles,
            main_title=main_title,
            width=at,
        )

    geo = geometry(width, gap)
    if long_edge:
        # The long edge is what people actually watch: a pixel budget leaves you
        # guessing whether 6 MP means 3000x2000 or 2000x3000. Width carries every
        # other length, so solving for it once lands on the target.
        natural = max(geo["total_w"], geo["total_h"])
        if abs(long_edge - natural) > natural * 0.02:
            geo = geometry(width * (long_edge / natural), gap)
    if geo["note"]:
        notes.append(geo["note"])

    shape = geo["shape"]
    slot_aspects = geo["slot_aspects"]
    title_font_size = geo["title_font_size"]
    main_font_size = geo["main_font_size"]
    caption_h = geo["caption_h"]
    main_h = geo["main_h"]
    content_w = geo["content_w"]
    row_heights = [max(1, int(round(height))) for height in geo["heights"]]

    # The border is drawn outside the finished sheet, so it stays exactly as many
    # pixels as asked for no matter how the layout inside was scaled.
    inner_w = max(1, content_w + gap * 2)
    inner_h = max(
        1,
        gap * 2
        + main_h
        + sum(row_heights)
        + caption_h * len(row_heights)
        + gap * (len(row_heights) - 1),
    )
    canvas_w = inner_w + border * 2
    canvas_h = inner_h + border * 2
    if canvas_w * canvas_h > MAX_CANVAS_PIXELS:
        # Clamp border so the final canvas never exceeds the pixel budget.
        while border > 0 and (inner_w + border * 2) * (inner_h + border * 2) > MAX_CANVAS_PIXELS:
            border = max(0, border // 2)
        canvas_w = inner_w + border * 2
        canvas_h = inner_h + border * 2
        if canvas_w * canvas_h > MAX_CANVAS_PIXELS:
            raise ValueError("画布尺寸超出像素上限，请减小间距或输出长边。")

    title_font = _font(title_font_size) if titles else None
    main_font = _font(main_font_size) if main_title else None

    fill, mode_name = _parse_background(background, transparent)
    ink = _text_color(fill) if mode_name == "RGB" else (32, 32, 32)
    sheet = Image.new(mode_name, (canvas_w, canvas_h), fill)
    draw = ImageDraw.Draw(sheet)

    if main_title and main_font is not None:
        text = _elide(draw, main_title, main_font, content_w)
        text_w = draw.textlength(text, font=main_font)
        draw.text(
            (border + gap + (content_w - text_w) / 2, border + gap + (main_h - main_font_size) / 2),
            text,
            font=main_font,
            fill=ink,
        )

    right_edge = border + gap + content_w
    cursor = 0
    y = border + gap + main_h
    for size, row_h in zip(shape, row_heights):
        x = border + gap
        for position in range(size):
            index = cursor + position
            path, title, _, _ = valid_items[index]
            if position == size - 1:
                box_w = max(1, right_edge - x)
            else:
                box_w = max(1, int(round(slot_aspects[index] * row_h)))
            box_h = row_h

            img = _open_for_montage(path)
            try:
                if fit == "cover":
                    ratio = max(box_w / img.width, box_h / img.height)
                else:
                    ratio = min(box_w / img.width, box_h / img.height)
                new_w = max(1, int(round(img.width * ratio)))
                new_h = max(1, int(round(img.height * ratio)))
                resized = img.resize((new_w, new_h), Image.LANCZOS)
            finally:
                img.close()
            try:
                offset_x = x + (box_w - new_w) // 2
                offset_y = y + (box_h - new_h) // 2
                if fit == "cover":
                    left = max(0, (new_w - box_w) // 2)
                    top = max(0, (new_h - box_h) // 2)
                    cropped = resized.crop((left, top, left + box_w, top + box_h))
                    resized.close()
                    resized = cropped
                    offset_x, offset_y = x, y
                if mode_name == "RGBA" and resized.mode != "RGBA":
                    converted = resized.convert("RGBA")
                    resized.close()
                    resized = converted
                sheet.paste(
                    resized,
                    (offset_x, offset_y),
                    resized if resized.mode == "RGBA" else None,
                )
            finally:
                resized.close()

            if titles and caption_h and title_font is not None:
                text = _elide(draw, title, title_font, box_w - 8)
                text_w = draw.textlength(text, font=title_font)
                draw.text(
                    (x + (box_w - text_w) / 2, y + box_h + (caption_h - title_font_size) / 2),
                    text,
                    font=title_font,
                    fill=ink,
                )
            x += box_w + gap
        cursor += size
        y += row_h + caption_h + gap

    return sheet, notes


# ----------------------------------------------------------------------- output


def _save(sheet: Image.Image) -> dict[str, Any]:
    path, name = _common().unique_output_path(OUTPUT_SUBDIR, "montage", "png")
    try:
        sheet.save(path, "PNG")
    except Exception:
        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass
        raise
    return {
        "path": path,
        "filename": name,
        "subfolder": OUTPUT_SUBDIR,
        "width": sheet.width,
        "height": sheet.height,
    }


def _register(saved: dict[str, Any]) -> None:
    """Make the new sheet show up without waiting for a full library scan."""
    _common().register_output_asset(
        saved["path"], saved["filename"], "image/png", label="montage"
    )


def _strip_upload_tag(asset_id: str) -> None:
    """``register_file_in_place`` is for uploads; a montage is an output."""
    _common().strip_upload_tag(asset_id)


# ----------------------------------------------------------------------- routes


def _compose_sem() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _COMPOSE_SEMS.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(2)
        _COMPOSE_SEMS[loop] = sem
    return sem


def _collect_items(ids: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    rows = _asset_rows(ids)
    items = []
    skipped = []
    for asset_id in ids:
        row = rows.get(asset_id)
        if not row or not row["path"] or not os.path.isfile(row["path"]):
            skipped.append(asset_id)
            continue
        if os.path.splitext(row["path"])[1].lower() not in IMAGE_EXTENSIONS:
            skipped.append(asset_id)
            continue
        items.append(row)
    return items, skipped


async def compose(request: web.Request) -> web.Response:
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001 - ContentTypeError / ValueError
        return web.json_response({"error": "invalid_json"}, status=400)
    if not isinstance(payload, dict):
        return web.json_response({"error": "invalid_json"}, status=400)

    raw_ids = payload.get("ids") or []
    if not isinstance(raw_ids, list):
        return web.json_response({"error": "invalid_ids"}, status=400)
    ids = [str(value) for value in raw_ids if value]
    if len(ids) < 2:
        return web.json_response(
            {"error": "need_two", "message": "至少要选择两张图片。"}, status=400
        )
    if len(ids) > MAX_IMAGES:
        return web.json_response(
            {
                "error": "too_many",
                "message": f"最多 {MAX_IMAGES} 张，当前选了 {len(ids)} 张。",
            },
            status=400,
        )

    items, skipped = await asyncio.to_thread(_collect_items, ids)
    if not items:
        return web.json_response(
            {"error": "no_images", "message": "选中的资产里没有可用的图片。"},
            status=400,
        )

    layout = payload.get("layout") if payload.get("layout") is not None else {}
    if not isinstance(layout, dict):
        return web.json_response({"error": "bad_input", "message": "layout 必须是对象。"}, status=400)
    try:
        kwargs = {
            "mode": str(layout.get("mode") or "auto"),
            "rows": int(layout.get("rows") or 0),
            "cols": int(layout.get("cols") or 0),
            "gap": int(payload.get("gap") or 0),
            "border": int(payload.get("border") or 0),
            "long_edge": int(payload.get("long_edge") or 0),
            "background": str(payload.get("background") or "#ffffff"),
            "transparent": bool(payload.get("transparent")),
            "fit": "cover" if payload.get("fit") == "cover" else "contain",
            "titles": bool(payload.get("titles")),
            "main_title": str(payload.get("main_title") or "").strip(),
        }
    except (TypeError, ValueError) as error:
        msg = _common().public_validation_message(error)
        return web.json_response({"error": "bad_input", "message": msg}, status=400)

    async with _compose_sem():
        try:
            sheet, notes = await asyncio.to_thread(build_montage, items, **kwargs)
        except ValueError as error:
            msg = _common().public_validation_message(error)
            return web.json_response({"error": "bad_input", "message": msg}, status=400)
        except Exception as error:  # noqa: BLE001 - HTTP boundary
            return _common().internal_error_response(
                error, code="internal_error", public="拼接失败，请稍后重试。", status=500
            )

        try:
            saved = await asyncio.to_thread(_save, sheet)
        except Exception as error:  # noqa: BLE001 - HTTP boundary
            return _common().internal_error_response(
                error, code="write_failed", public="写入文件失败，请稍后重试。", status=500
            )
        finally:
            sheet.close()
    await asyncio.to_thread(_register, saved)

    return web.json_response(
        {
            "ok": True,
            "count": len(items),
            "skipped": skipped,
            "notes": notes,
            **saved,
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
        print(f"[waxa-tools] montage routes not registered: {error}")
        return
    instance = getattr(PromptServer, "instance", None)
    routes = getattr(instance, "routes", None) if instance else None
    if routes is None:
        return
    routes.post("/waxa/montage")(compose)
    _ROUTES_REGISTERED = True


register_routes()

__all__ = ["register_routes", "build_montage"]
