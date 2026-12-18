"""Civitai publish: asset/cover prep, PNG metadata and resource resolution (A3 split)."""
from __future__ import annotations

import base64
import io
import json
import mimetypes
import os
import re
import struct
import zlib
from typing import Any, Callable

try:
    import folder_paths  # type: ignore
except ImportError:  # standalone mode
    folder_paths = None  # type: ignore

try:
    from .civitai_settings import CivitaiError
except ImportError:  # standalone top-level import
    from civitai_settings import CivitaiError  # type: ignore


def _common():
    try:
        from . import waxa_common
    except ImportError:  # standalone top-level import
        import waxa_common  # type: ignore
    return waxa_common


def _q():
    try:
        from . import civitai_publish
    except ImportError:  # standalone top-level import
        import civitai_publish  # type: ignore
    return civitai_publish



MANAGED_PNG_TEXT_KEYS = ("parameters", "prompt", "workflow")


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


UPLOAD_FORMATS = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "GIF": "image/gif",
    "WEBP": "image/webp",
    "AVIF": "image/avif",
}


IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif")


def _resolve_asset_path(filename: str, subfolder: str, asset_type: str) -> str:
    if not isinstance(filename, str) or not filename.strip():
        raise CivitaiError("缺少文件名。", code="bad_request", status=400)
    if asset_type not in {"output", "input", "temp"}:
        raise CivitaiError("资产类型必须是 output、input 或 temp。",
                           code="bad_request", status=400)
    if os.environ.get("WAXA_OUTPUT_DIR") and asset_type == "output":
        base_dir = os.path.abspath(os.environ["WAXA_OUTPUT_DIR"])
        path = os.path.abspath(os.path.join(base_dir, str(subfolder or ""), filename))
        if os.path.commonpath([base_dir, path]) != base_dir:
            raise CivitaiError("非法文件路径", code="bad_request", status=400)
    else:
        if folder_paths is not None:
            base_dir = folder_paths.get_directory_by_type(asset_type)
            if not base_dir:
                raise CivitaiError(f"找不到 {asset_type} 目录。",
                                   code="bad_request", status=400)

            relative = os.path.join(str(subfolder or ""), filename)
            try:
                path = folder_paths.get_annotated_filepath(relative, default_dir=base_dir)
            except ValueError as error:
                raise CivitaiError("非法文件路径。",
                                   code="bad_request", status=400) from error
        else:
            base_dir = {
                "output": _common().output_dir(),
                "input": _common().input_dir(),
                "temp": _common().temp_dir(),
            }[asset_type]
            path = os.path.abspath(
                os.path.join(base_dir, str(subfolder or ""), filename)
            )
    if not os.path.isfile(path):
        raise CivitaiError(f"找不到文件：{filename}",
                           code="not_found", status=404)
    return path


def _extension(path: str) -> str:
    return os.path.splitext(path)[1].lower()


def _image_to_jpeg(image, max_bytes: int) -> tuple[bytes, int, int]:
    """Downscale/re-encode until the JPEG fits Civitai's 10 MB limit."""

    from PIL import Image, ImageOps

    image = ImageOps.exif_transpose(image)
    if image.mode == "P":
        image = image.convert("RGBA")
    if image.mode in {"RGBA", "LA"}:
        background = Image.new("RGB", image.size, (255, 255, 255))
        alpha = image.getchannel("A") if "A" in image.getbands() else None
        background.paste(image.convert("RGB"), mask=alpha)
        image = background
    elif image.mode != "RGB":
        image = image.convert("RGB")

    longest = max(image.size)
    dimensions = [longest]
    dimensions.extend(
        size for size in (
            4096, 3072, 2048, 1536, 1024, 768, 512, 384, 256, 192, 128,
        )
        if size < longest
    )
    for max_dimension in dimensions:
        candidate = image
        if longest > max_dimension:
            candidate = image.copy()
            candidate.thumbnail((max_dimension, max_dimension), Image.LANCZOS)
        for quality in (92, 86, 80, 72):
            buffer = io.BytesIO()
            candidate.save(buffer, format="JPEG", quality=quality, optimize=True)
            if buffer.tell() <= max_bytes:
                return buffer.getvalue(), candidate.width, candidate.height
    raise CivitaiError(
        "图片即使压缩到最小尺寸仍然超过 10 MB，无法上传。",
        code="too_large",
        status=413,
    )


def _prepare_image(path: str) -> tuple[bytes, str, int | None, int | None, str]:
    """Return ``(bytes, content_type, width, height, note)``.

    The original bytes are kept whenever they are an accepted format and fit in
    10 MB. Only oversized or unusual images are re-encoded.
    """

    from PIL import Image

    size = os.path.getsize(path)
    extension = _extension(path)

    try:
        with Image.open(path) as image:
            format_name = (image.format or "").upper()
            width, height = image.size
            frames = int(getattr(image, "n_frames", 1) or 1)
            content_type = UPLOAD_FORMATS.get(format_name)

            if content_type and size <= _q().MAX_UPLOAD_BYTES:
                with open(path, "rb") as handle:
                    return handle.read(), content_type, width, height, ""

            if frames > 1:
                raise CivitaiError(
                    "这张动图超过 10 MB；Civitai 的上传上限会把它拒绝。"
                    "请先导出成单帧或更小的文件。",
                    code="too_large",
                    status=413,
                )

            note = ""
            if format_name not in UPLOAD_FORMATS:
                note = f"{format_name or extension} 已转换为 JPEG"
            elif size > _q().MAX_UPLOAD_BYTES:
                note = "原图超过 10 MB，已自动压缩为 JPEG"
            data, new_width, new_height = _image_to_jpeg(image, _q().MAX_UPLOAD_BYTES)
            return data, "image/jpeg", new_width, new_height, note
    except CivitaiError:
        raise
    except Exception as error:
        # AVIF support depends on the Pillow build. If the bytes are a format
        # upload_image accepts and fit, let Civitai inspect them.
        if extension in IMAGE_EXTENSIONS and size <= _q().MAX_UPLOAD_BYTES:
            content_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
            mapped = next(
                (value for ext, value in (
                    (".png", "image/png"), (".jpg", "image/jpeg"),
                    (".jpeg", "image/jpeg"), (".gif", "image/gif"),
                    (".webp", "image/webp"), (".avif", "image/avif"),
                ) if extension == ext),
                content_type,
            )
            with open(path, "rb") as handle:
                return handle.read(), mapped, None, None, ""
        raise CivitaiError("无法读取图片，格式或文件可能已损坏。",
                           code="bad_image", status=400) from error


def _read_png_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError("not a PNG file")
    chunks: list[tuple[bytes, bytes]] = []
    offset = len(PNG_SIGNATURE)
    while offset + 12 <= len(data):
        length = struct.unpack(">I", data[offset:offset + 4])[0]
        chunk_type = data[offset + 4:offset + 8]
        end = offset + 12 + length
        if end > len(data):
            raise ValueError("truncated PNG chunk")
        chunks.append((chunk_type, data[offset + 8:offset + 8 + length]))
        offset = end
        if chunk_type == b"IEND":
            break
    if not chunks or chunks[0][0] != b"IHDR":
        raise ValueError("PNG has no IHDR")
    return chunks


def _decode_png_text(chunk_type: bytes, payload: bytes) -> tuple[str, str] | None:
    try:
        if chunk_type == b"tEXt":
            keyword, _, value = payload.partition(b"\0")
            return keyword.decode("latin-1"), value.decode("latin-1")
        if chunk_type == b"iTXt":
            keyword, rest = payload.split(b"\0", 1)
            compressed = rest[0] if rest else 0
            method = rest[1] if len(rest) > 1 else 0
            rest = rest[2:]
            _language, rest = rest.split(b"\0", 1)
            _translated, text = rest.split(b"\0", 1)
            if compressed:
                if method != 0:
                    return None
                text = zlib.decompress(text)
            return keyword.decode("latin-1"), text.decode("utf-8", "replace")
        if chunk_type == b"zTXt":
            keyword, _, rest = payload.partition(b"\0")
            if not rest or rest[0] != 0:
                return None
            text = zlib.decompress(rest[1:]).decode("latin-1")
            return keyword.decode("latin-1"), text
    except (ValueError, IndexError, zlib.error):
        return None
    return None


def _png_text_map(data: bytes) -> dict[str, str]:
    """Read PNG text chunks, keeping the last value for a duplicated keyword."""

    values: dict[str, str] = {}
    for chunk_type, payload in _read_png_chunks(data):
        if chunk_type not in (b"tEXt", b"iTXt", b"zTXt"):
            continue
        decoded = _decode_png_text(chunk_type, payload)
        if decoded and decoded[1]:
            values[decoded[0]] = decoded[1]
    return values


def _png_chunk(chunk_type: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
    return (struct.pack(">I", len(payload)) + chunk_type + payload
            + struct.pack(">I", crc))


def _png_text_chunk(keyword: str, text: str) -> bytes:
    # tEXt is what ComfyUI itself writes and what other tools expect; fall back
    # to UTF-8 iTXt only when the value cannot be represented in latin-1.
    key = keyword.encode("latin-1")
    try:
        return _png_chunk(b"tEXt", key + b"\0" + text.encode("latin-1"))
    except UnicodeEncodeError:
        payload = key + b"\0" + b"\0\0" + b"\0" + b"\0" + text.encode("utf-8")
        return _png_chunk(b"iTXt", payload)


def _rewrite_png(data: bytes, replacements: dict[str, str]) -> bytes:
    """Replace our text chunks without re-encoding the pixels.

    Chunks in ``MANAGED_PNG_TEXT_KEYS`` that are not in ``replacements`` are
    dropped, so turning "workflow" off actually removes the graph instead of
    leaving the original chunk in place.
    """

    output = [PNG_SIGNATURE]
    inserted = False
    for chunk_type, payload in _read_png_chunks(data):
        if chunk_type in (b"tEXt", b"iTXt", b"zTXt"):
            decoded = _decode_png_text(chunk_type, payload)
            if decoded and decoded[0] in MANAGED_PNG_TEXT_KEYS:
                continue
        output.append(_png_chunk(chunk_type, payload))
        if chunk_type == b"IHDR":
            for key, text in replacements.items():
                output.append(_png_text_chunk(key, text))
            inserted = True
    if not inserted:
        raise ValueError("PNG has no IHDR")
    return b"".join(output)


_DETAILS_RE = re.compile(r"(?m)^Steps:\s")


_NEGATIVE_RE = re.compile(r"(?m)^Negative prompt:\s?")


def _split_parameters(text: str) -> tuple[str, str, str]:
    """Split A1111 ``parameters`` text into prompt, negative prompt, details."""

    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return "", "", ""
    match = _DETAILS_RE.search(text)
    if not match:
        return text, "", ""
    head = text[:match.start()].rstrip("\n")
    details = text[match.start():].strip()
    negative_match = _NEGATIVE_RE.search(head)
    if negative_match:
        negative = head[negative_match.end():].strip()
        prompt = head[:negative_match.start()].strip()
    else:
        prompt, negative = head.strip(), ""
    return prompt, negative, details


def _clean_prompt(text: str) -> str:
    """Keep prompt text from being misread as A1111 structure."""

    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    text = re.sub(r"(?i)negative prompt:", "negative prompt :", text)
    text = re.sub(r"(?m)^Steps: ", "Steps : ", text)
    return text


def _link_target(value: Any) -> tuple[str | None, Any]:
    if (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and isinstance(value[0], (str, int))
    ):
        return str(value[0]), value[1]
    return None, None


def _scalar(nodes: dict[str, Any], value: Any, depth: int = 0) -> Any:
    """Resolve a literal, following links through primitive-like nodes."""

    if depth > 24:
        return None
    target, _ = _link_target(value)
    if target is None:
        return value
    node = nodes.get(target)
    if not isinstance(node, dict):
        return None
    inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
    if _is_switch(inputs):
        chosen = _choose_switch(nodes, node, inputs, depth)
        if chosen is None:
            return None
        return _scalar(nodes, chosen, depth + 1)
    for key in ("value", "int", "float", "string", "seed", "noise_seed",
                "steps", "text", "source", "input", "number", "boolean"):
        if key in inputs:
            return _scalar(nodes, inputs[key], depth + 1)
    if len(inputs) == 1:
        return _scalar(nodes, next(iter(inputs.values())), depth + 1)
    return None


def _truthy(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off", ""}:
            return False
    return None


def _is_switch(inputs: dict[str, Any]) -> bool:
    return "switch" in inputs and (
        "on_true" in inputs or "on_false" in inputs
    )


def _choose_switch(
    nodes: dict[str, Any],
    node: dict[str, Any],
    inputs: dict[str, Any],
    depth: int = 0,
) -> Any:
    enabled = _truthy(_scalar(nodes, inputs.get("switch"), depth + 1))
    if enabled is None:
        return None
    chosen = "on_true" if enabled else "on_false"
    if chosen in inputs:
        return inputs[chosen]
    class_type = str(node.get("class_type") or "").lower()
    if "soft" in class_type:
        other = "on_false" if enabled else "on_true"
        if other in inputs:
            return inputs[other]
    return None


_TEXT_KEYS = (
    "conditioning", "conditioning_1", "conditioning_2", "conditioning_3",
    "conditioning_to", "conditioning_from", "positive", "negative",
)


def _collect_text(nodes: dict[str, Any], value: Any,
                  seen: set[str] | None = None, depth: int = 0) -> str:
    """Follow conditioning and string links back to prompt text.

    Modern ComfyUI graphs rarely wire ``CLIPTextEncode.text`` straight to a
    widget: strings come from primitives, switches, preview nodes and
    JoinStringMulti helpers.  The old resolver only understood CLIP encoders,
    so those images reached Civitai with an empty prompt.
    """

    if depth > 80:
        return ""
    if isinstance(value, str):
        return value
    seen = seen if seen is not None else set()
    target, _ = _link_target(value)
    if target is None:
        return ""
    if target in seen or len(seen) > 200:
        return ""
    seen.add(target)
    try:
        node = nodes.get(target)
        if not isinstance(node, dict):
            return ""
        inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
        class_type = str(node.get("class_type") or "")

        if _is_switch(inputs):
            chosen = _choose_switch(nodes, node, inputs, depth)
            return _collect_text(nodes, chosen, seen, depth + 1) if chosen is not None else ""

        if class_type == "JoinStringMulti" or (
            "string_1" in inputs and ("inputcount" in inputs or "delimiter" in inputs)
        ):
            try:
                count = int(_scalar(nodes, inputs.get("inputcount")) or 0)
            except (TypeError, ValueError):
                count = 0
            indices = [
                int(match.group(1))
                for key in inputs
                if (match := re.fullmatch(r"string_(\d+)", key))
            ]
            limit = min(128, max([count, *indices]))
            delimiter = _scalar(nodes, inputs.get("delimiter", ""))
            delimiter = delimiter if isinstance(delimiter, str) else ""
            parts: list[str] = []
            for index in range(1, limit + 1):
                key = f"string_{index}"
                if key not in inputs:
                    continue
                piece = _collect_text(nodes, inputs[key], seen, depth + 1)
                if piece:
                    parts.append(piece)
            return delimiter.join(parts)

        if class_type in {"JoinStrings", "StringConcatenate"}:
            delimiter = _scalar(nodes, inputs.get("delimiter", ""))
            delimiter = delimiter if isinstance(delimiter, str) else ""
            parts = []
            for key in ("string_a", "string_b", "string1", "string2",
                        "string_1", "string_2"):
                if key in inputs:
                    piece = _collect_text(nodes, inputs[key], seen, depth + 1)
                    if piece:
                        parts.append(piece)
            return delimiter.join(parts)

        if class_type.startswith("StringFormat") or "f_string" in inputs:
            template = _collect_text(
                nodes, inputs.get("f_string", inputs.get("format", "")), seen, depth + 1
            )
            values: dict[str, str] = {}
            for key, item in inputs.items():
                if key in {"f_string", "format"}:
                    continue
                name = key[7:] if key.startswith("values.") else key
                if name and name not in values:
                    values[name] = _collect_text(nodes, item, seen, depth + 1)

            def replace(match: re.Match[str]) -> str:
                key = match.group(1).strip()
                return values.get(key, match.group(0))

            return re.sub(r"\{([^{}]+)\}", replace, template)

        if "source" in inputs and (
            class_type == "PreviewAny" or len(inputs) <= 2
        ):
            return _collect_text(nodes, inputs["source"], seen, depth + 1)

        if class_type == "MOSSImageLayoutPrompt":
            return _collect_text(nodes, inputs.get("prompt"), seen, depth + 1)

        if class_type in {"Reroute", "SetNode", "GetNode"}:
            for key in ("source", "input", "value"):
                if key in inputs:
                    return _collect_text(nodes, inputs[key], seen, depth + 1)
            if len(inputs) == 1:
                return _collect_text(nodes, next(iter(inputs.values())), seen, depth + 1)
            return ""

        pieces: list[str] = []
        if "text" in inputs:
            piece = _collect_text(nodes, inputs["text"], seen, depth + 1)
            if piece:
                pieces.append(piece)
        else:
            for key in ("text_g", "text_l", "prompt", "positive_prompt",
                        "negative_prompt", "value", "string"):
                if key not in inputs:
                    continue
                piece = _collect_text(nodes, inputs[key], seen, depth + 1)
                if piece and piece not in pieces:
                    pieces.append(piece)
        if not pieces:
            for key in _TEXT_KEYS:
                if key not in inputs:
                    continue
                piece = _collect_text(nodes, inputs[key], seen, depth + 1)
                if piece and piece not in pieces:
                    pieces.append(piece)
        return "\n".join(piece for piece in pieces if piece)
    finally:
        seen.discard(target)


def _find_node(nodes: dict[str, Any], value: Any) -> dict[str, Any] | None:
    target, _ = _link_target(value)
    node = nodes.get(target) if target is not None else None
    return node if isinstance(node, dict) else None


def _find_sampler(nodes: dict[str, Any]) -> dict[str, Any] | None:
    """The last sampler in the graph is the one that produced the final image."""

    sampler = None
    for node in nodes.values():
        if not isinstance(node, dict):
            continue
        class_type = str(node.get("class_type") or "")
        if class_type in {"KSampler", "KSamplerAdvanced", "SamplerCustom",
                          "SamplerCustomAdvanced"}:
            sampler = node
    return sampler


def _sampler_field(nodes: dict[str, Any], sampler: dict[str, Any],
                   key: str, *fallback: str) -> Any:
    inputs = sampler.get("inputs") if isinstance(sampler.get("inputs"), dict) else {}
    if key in inputs:
        return _scalar(nodes, inputs[key])
    for other in fallback:
        node = _find_node(nodes, inputs.get(other))
        if node is None:
            continue
        other_inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
        if key in other_inputs:
            return _scalar(nodes, other_inputs[key])
    return None


_LORA_REF_RE = re.compile(
    r"<lora:([^:>]+):([^:>]+)(?::([^:>]+))?>", re.IGNORECASE
)


_LORA_PROMPT_TAG_RE = re.compile(
    r"<\s*(?:lora|lycoris?|locon|dora)\s*:\s*([^:>]+?)\s*:\s*([^:>]+?)"
    r"(?:\s*:\s*[^:>]+?)?\s*>",
    re.IGNORECASE,
)


_ANY_LORA_TAG_RE = re.compile(
    r"<\s*(?:lora|lycoris?|locon|dora)\s*:[^<>]*?>",
    re.IGNORECASE,
)


_SENSITIVE_DETAIL_FIELD_RE = re.compile(
    r"(?:^|,\s*)(?:Lora hashes|Civitai resources)\s*:\s*"
    r"(?:\"(?:[^\"\\]|\\.)*\"|\[[^\]]*\])",
    re.IGNORECASE,
)


_HASHES_FIELD_RE = re.compile(
    r"(?:^|,\s*)Hashes\s*:\s*(\"(?:[^\"\\]|\\.)*\"|\{[^}]*\})",
    re.IGNORECASE,
)


def _strip_lora_tags(text: str) -> str:
    """Never publish private LoRA names embedded in prompt tags."""

    if not text:
        return ""
    if not _ANY_LORA_TAG_RE.search(text):
        return text
    cleaned = _ANY_LORA_TAG_RE.sub("", text)
    cleaned = re.sub(r"\s+,", ",", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\s*,\s*(?:,\s*)+", ", ", cleaned)
    cleaned = re.sub(r"(?m)^\s*,\s*", "", cleaned)
    cleaned = re.sub(r"\s*,\s*$", "", cleaned.strip())
    return cleaned.strip()


def _strip_sensitive_details(details: str) -> str:
    """Drop LoRA hash/resource fields that Civitai would otherwise parse."""

    if not details or not (
        _SENSITIVE_DETAIL_FIELD_RE.search(details)
        or _HASHES_FIELD_RE.search(details)
    ):
        return details or ""
    cleaned = _SENSITIVE_DETAIL_FIELD_RE.sub("", details)

    def clean_hashes(match: re.Match[str]) -> str:
        raw = match.group(1)
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, str):
                parsed = json.loads(parsed)
        except (TypeError, ValueError):
            return match.group(0)
        if not isinstance(parsed, dict):
            return match.group(0)
        kept = {
            str(key): value
            for key, value in parsed.items()
            if not str(key).lower().startswith("lora:")
        }
        if not kept:
            return ""
        encoded = json.dumps(kept, ensure_ascii=False)
        if raw.startswith('"'):
            encoded = json.dumps(encoded, ensure_ascii=False)
        return f", Hashes: {encoded}"

    cleaned = _HASHES_FIELD_RE.sub(clean_hashes, cleaned)
    cleaned = re.sub(r"^\s*,\s*", "", cleaned)
    cleaned = re.sub(r"\s*,\s*(?:,\s*)+", ", ", cleaned)
    cleaned = re.sub(r"\s*,\s*$", "", cleaned.strip())
    return cleaned.strip()


def _detail_field_value(details: str, key: str) -> str:
    """Read one comma-separated A1111 metadata field from ``details``."""

    if not details:
        return ""
    match = re.search(
        r"(?:^|,\s*)" + re.escape(key) + r"\s*:\s*"
        r"(\"(?:[^\"\\]|\\.)*\"|\{[^{}]*\}|\[[^\[\]]*\]|[^,\n]*)",
        details,
        re.IGNORECASE,
    )
    if not match:
        return ""
    raw = match.group(1).strip()
    if raw.startswith('"') and raw.endswith('"'):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, str):
                return parsed
        except (TypeError, ValueError):
            pass
        raw = raw[1:-1]
    return raw


def _remove_detail_fields(details: str, keys: set[str] | list[str]) -> str:
    """Remove named fields (and their separators) from an A1111 details line."""

    cleaned = details or ""
    for key in keys:
        pattern = re.compile(
            r"(?:^|,\s*)" + re.escape(key) + r"\s*:\s*"
            r"(?:\"(?:[^\"\\]|\\.)*\"|\{[^{}]*\}|\[[^\[\]]*\]|[^,\n]*)",
            re.IGNORECASE,
        )
        cleaned = pattern.sub("", cleaned)
    cleaned = re.sub(r"^\s*,\s*", "", cleaned)
    cleaned = re.sub(r"\s*,\s*(?:,\s*)+", ", ", cleaned)
    cleaned = re.sub(r"\s*,\s*$", "", cleaned.strip())
    return cleaned.strip()


def _extract_lora_tags(text: str) -> list[tuple[str, float | None]]:
    """Read LoRA names/weights from prompt tags that were already in a PNG."""

    loras: list[tuple[str, float | None]] = []
    seen: set[str] = set()
    for match in _LORA_PROMPT_TAG_RE.finditer(text or ""):
        name = match.group(1).strip()
        if not name:
            continue
        key = _resource_key(name)
        if key in seen:
            continue
        seen.add(key)
        loras.append((name, _as_float(match.group(2))))
    return loras


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _resource_key(name: str) -> str:
    base = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    for extension in (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".sft"):
        if base.lower().endswith(extension):
            return base[:-len(extension)].lower()
    return base.lower()


def _model_chain(
    nodes: dict[str, Any], value: Any
) -> tuple[str | None, list[tuple[str, float | None]]]:
    """Walk the MODEL graph from the sampler back to the base loader.

    Returns ``(checkpoint, loras)`` with LoRAs in application order.  Only
    enabled rows in LoRA Manager nodes count: the widget ``text`` also lists
    disabled rows, while the runtime loads only entries with ``active: true``.
    """

    checkpoint = None
    blocks: list[list[tuple[str, float | None]]] = []
    seen: set[str] = set()
    current = value
    for _ in range(300):
        target, _ = _link_target(current)
        if target is None or target in seen:
            break
        seen.add(target)
        node = nodes.get(target)
        if not isinstance(node, dict):
            break
        inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
        class_type = str(node.get("class_type") or "")

        if _is_switch(inputs):
            chosen = _choose_switch(nodes, node, inputs)
            if chosen is None:
                break
            current = chosen
            continue

        block: list[tuple[str, float | None]] = []
        loras_value = inputs.get("loras")
        if isinstance(loras_value, dict) and "__value__" in loras_value:
            loras_value = loras_value["__value__"]
        if isinstance(loras_value, list):
            for item in loras_value:
                if not isinstance(item, dict) or item.get("active") is not True:
                    continue
                name = item.get("name") or item.get("lora") or item.get("path")
                if isinstance(name, str) and name.strip():
                    block.append((name.strip(), _as_float(item.get("strength"))))
        elif class_type == "Lora Loader (LoraManager)" and isinstance(
            inputs.get("text"), str
        ):
            # Very old LoRA Manager graphs stored only the syntax string.
            for match in _LORA_REF_RE.finditer(inputs["text"]):
                block.append((match.group(1).strip(), _as_float(match.group(2))))
        if block:
            blocks.append(block)
        if isinstance(loras_value, list) or (
            class_type == "Lora Loader (LoraManager)" and "model" in inputs
        ):
            if "model" in inputs:
                current = inputs["model"]
                continue
            break

        name = inputs.get("lora_name")
        if isinstance(name, str) and name.strip():
            strength = _scalar(
                nodes, inputs.get("strength_model", inputs.get("strength"))
            )
            blocks.append([(name.strip(), _as_float(strength))])
            if "model" in inputs:
                current = inputs["model"]
                continue
            break

        for key in ("ckpt_name", "unet_name"):
            candidate = inputs.get(key)
            if isinstance(candidate, str) and candidate.strip():
                checkpoint = candidate.strip()
                break
        if checkpoint:
            break
        if "model_name" in inputs and "load" in class_type.lower():
            candidate = inputs.get("model_name")
            if isinstance(candidate, str) and candidate.strip():
                checkpoint = candidate.strip()
                break
        if "model" in inputs:
            current = inputs["model"]
            continue
        break

    loras: list[tuple[str, float | None]] = []
    seen_loras: set[str] = set()
    for block in reversed(blocks):
        for name, weight in block:
            key = _resource_key(name)
            if not key or key in seen_loras:
                continue
            seen_loras.add(key)
            loras.append((name, weight))
    return checkpoint, loras


def _resources_from_prompt(
    prompt_text: str | None,
) -> tuple[str | None, list[tuple[str, float | None]]]:
    """Return ``(checkpoint, loras)`` from a ComfyUI ``prompt`` chunk."""

    if not prompt_text:
        return None, []
    try:
        graph = json.loads(prompt_text)
    except (TypeError, ValueError):
        return None, []
    if not isinstance(graph, dict):
        return None, []
    nodes = {str(key): value for key, value in graph.items()
             if isinstance(value, dict)}
    sampler = _find_sampler(nodes)
    if sampler is None:
        return None, []
    inputs = sampler.get("inputs") if isinstance(sampler.get("inputs"), dict) else {}
    model_link = inputs.get("model")
    guider = _find_node(nodes, inputs.get("guider"))
    if guider is not None:
        guider_inputs = guider.get("inputs") if isinstance(guider.get("inputs"), dict) else {}
        model_link = model_link if model_link is not None else guider_inputs.get("model")
    return _model_chain(nodes, model_link)


def _fmt_number(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _quote(value: str) -> str:
    if any(ch in value for ch in ',\n:"'):
        return json.dumps(value, ensure_ascii=False)
    return value


_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")


_SHA256_LOOSE_RE = re.compile(r"\b([0-9a-fA-F]{64})\b")


_RESOURCE_CATEGORIES = {
    "checkpoint": ("diffusion_models", "unet", "checkpoints"),
    "lora": ("loras",),
}


def _hash_key_name(name: str) -> str:
    # Civitai's prompt-tag regex accepts [A-Za-z0-9_.-] only. Use the same
    # safe label for <lora:...> and "Lora hashes" so the parser can join
    # the weight from the prompt with the hash from the details line.
    safe = re.sub(r"[^A-Za-z0-9_.\-]", "_", name).strip("_")
    if not safe or not re.match(r"[A-Za-z0-9_]", safe):
        safe = "_" + safe
    return safe


def _display_resource_name(name: str) -> str:
    base = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    for extension in (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".sft"):
        if base.lower().endswith(extension):
            return base[:-len(extension)]
    return base


def _read_small_json(path: str) -> Any:
    try:
        if os.path.getsize(path) > 8 * 1024 * 1024:
            return None
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _file_entry_digest(entry: dict[str, Any]) -> str | None:
    hashes = entry.get("hashes")
    if not isinstance(hashes, dict):
        return None
    for key in ("SHA256", "sha256", "AutoV2", "autov2", "AUTOV2"):
        value = hashes.get(key)
        if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{10,64}", value.strip()):
            return value.strip().lower()
    return None


def _pick_file_entry(
    files: Any, basename: str, size: int | None
) -> tuple[str | None, int | None]:
    """Match the local model file to a Civitai file entry by name and size."""

    if not isinstance(files, list):
        return None, None
    candidates: list[tuple[str, float | None, str, int | None]] = []
    for entry in files:
        if not isinstance(entry, dict):
            continue
        digest = _file_entry_digest(entry)
        if not digest:
            continue
        name = str(entry.get("name") or "").lower()
        entry_size: float | None = None
        size_kb = entry.get("sizeKB")
        if isinstance(size_kb, (int, float)):
            entry_size = float(size_kb) * 1024.0
        elif isinstance(entry.get("size"), (int, float)):
            entry_size = float(entry["size"])
        version_id = _q()._as_int(entry.get("modelVersionId"))
        candidates.append((name, entry_size, digest, version_id))
    if not candidates:
        return None, None
    named = [c for c in candidates if c[0] == basename.lower()]
    pool = named or candidates
    sized = [c for c in pool if c[1] is not None and size is not None]
    if sized:
        best = min(sized, key=lambda c: abs(c[1] - float(size)))
        if (
            named
            or len({c[2] for c in candidates}) == 1
            or abs(best[1] - float(size)) <= max(4096.0, float(size) * 0.01)
        ):
            return best[2], best[3]
    if named:
        return named[0][2], named[0][3]
    distinct = {c[2] for c in candidates}
    if len(distinct) == 1:
        return candidates[0][2], candidates[0][3]
    return None, None


def _sidecar_model_info(full_path: str | None) -> tuple[str | None, int | None]:
    """Read Lora Manager / Civitai Helper sidecars without hashing the model.

    Hashing a multi-GB checkpoint on publish would stall the endpoint, so only
    metadata already written next to the file is used.
    """

    if not full_path:
        return None, None
    try:
        stat = os.stat(full_path)
    except OSError:
        return None, None
    if not os.path.isfile(full_path):
        return None, None
    stem, _ = os.path.splitext(full_path)
    digest: str | None = None
    version_id: int | None = None

    meta = _read_small_json(stem + ".metadata.json")
    if isinstance(meta, dict):
        expected_size = meta.get("size")
        size_matches = True
        if expected_size is not None:
            try:
                size_matches = int(expected_size) == stat.st_size
            except (TypeError, ValueError):
                size_matches = True
        # Top-level sha256/size describe the original file. A quantized copy
        # (e.g. fp8 vs bf16) can have a different size, but its ``civitai``
        # object still lists every published file and its own hash/size.
        if size_matches:
            candidate = meta.get("sha256")
            if isinstance(candidate, str) and _HEX64_RE.fullmatch(candidate.strip()):
                digest = candidate.strip().lower()
        civitai = meta.get("civitai")
        if isinstance(civitai, dict):
            version_id = _q()._as_int(civitai.get("id")) or _q()._as_int(
                civitai.get("versionId")
            ) or _q()._as_int(civitai.get("civitai_model_version_id"))
            if digest is None:
                picked_digest, picked_version = _pick_file_entry(
                    civitai.get("files"),
                    os.path.basename(full_path).lower(),
                    stat.st_size,
                )
                if picked_digest:
                    digest = picked_digest
                if version_id is None:
                    version_id = picked_version

    if digest is None or version_id is None:
        info = _read_small_json(stem + ".civitai.info")
        if isinstance(info, dict):
            basename = os.path.basename(full_path).lower()
            if digest is None:
                picked_digest, picked_version = _pick_file_entry(
                    info.get("files"), basename, stat.st_size
                )
                if picked_digest:
                    digest = picked_digest
                if version_id is None:
                    version_id = picked_version
            if version_id is None:
                version_id = _q()._as_int(info.get("id"))

    if digest is None:
        for candidate_path in (full_path + ".sha256", stem + ".sha256"):
            try:
                with open(candidate_path, "r", encoding="utf-8") as handle:
                    match = _SHA256_LOOSE_RE.search(handle.read(1024))
            except OSError:
                continue
            if match:
                digest = match.group(1).lower()
                break

    return (digest[:10] if digest else None), version_id


_MODEL_FILE_EXTENSIONS = {
    ".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".sft",
}


def _comfyui_root() -> str | None:
    plugin_dir = os.path.dirname(os.path.abspath(__file__))
    custom_nodes = os.path.dirname(plugin_dir)
    if os.path.basename(custom_nodes).lower() == "custom_nodes":
        return os.path.dirname(custom_nodes)
    return None


def _discover_model_roots() -> dict[str, list[str]]:
    """Find local model folders for standalone mode (no ``folder_paths``)."""

    categories = ("checkpoints", "diffusion_models", "unet", "loras")
    roots: dict[str, list[str]] = {category: [] for category in categories}

    def add(category: str, path: str) -> None:
        text = str(path or "").strip()
        if not text:
            return
        normalized = os.path.normpath(os.path.abspath(os.path.expanduser(text)))
        if os.path.isdir(normalized) and normalized not in roots[category]:
            roots[category].append(normalized)

    comfy_root = _comfyui_root()
    if not comfy_root:
        return roots
    for category in categories:
        add(category, os.path.join(comfy_root, "models", category))
    extra = os.path.join(comfy_root, "extra_model_paths.yaml")
    if os.path.isfile(extra):
        data: Any = None
        try:
            import yaml  # type: ignore

            with open(extra, "r", encoding="utf-8") as handle:
                data = yaml.safe_load(handle)
        except Exception:  # noqa: BLE001 - optional, default roots still work
            data = None
        if isinstance(data, dict):
            for section in data.values():
                if not isinstance(section, dict):
                    continue
                base = str(section.get("base_path") or "").strip()
                for category in categories:
                    value = section.get(category)
                    if not value:
                        continue
                    entries = value if isinstance(value, list) else str(value).splitlines()
                    for entry in entries:
                        text = str(entry).strip()
                        if not text:
                            continue
                        full = text if os.path.isabs(text) else os.path.join(base, text)
                        add(category, full)
    return roots


class _ResourceLookup:
    """Resolve a model name from a prompt graph to local file sidecars."""

    def __init__(self) -> None:
        self._index: dict[str, dict[str, str]] = {}
        self._path_index: dict[str, dict[str, str]] = {}
        self._roots: dict[str, list[str]] | None = None
        self._cache: dict[tuple[str, str], tuple[str | None, int | None]] = {}

    @staticmethod
    def _folder_index(category: str) -> dict[str, str]:
        mapping: dict[str, str] = {}
        if folder_paths is None:
            return mapping
        try:
            names = folder_paths.get_filename_list(category)
        except Exception:  # noqa: BLE001 - optional local model discovery
            names = []
        for name in names or []:
            if not isinstance(name, str):
                continue
            normalized = name.replace("\\", "/")
            base = normalized.rsplit("/", 1)[-1]
            no_extension = os.path.splitext(normalized)[0]
            stem = os.path.splitext(base)[0]
            for key in (normalized, no_extension, base, stem):
                mapping.setdefault(key.lower(), name)
        return mapping

    def _index_for(self, category: str) -> dict[str, str]:
        if category not in self._index:
            self._index[category] = self._folder_index(category)
        return self._index[category]

    def _roots_for(self, category: str) -> list[str]:
        if self._roots is None:
            self._roots = _discover_model_roots()
        return self._roots.get(category, [])

    def _standalone_index(self, category: str) -> dict[str, str]:
        if category not in self._path_index:
            mapping: dict[str, str] = {}
            for root in self._roots_for(category):
                for dirpath, _dirnames, filenames in os.walk(root):
                    for filename in filenames:
                        if os.path.splitext(filename)[1].lower() not in _MODEL_FILE_EXTENSIONS:
                            continue
                        full = os.path.join(dirpath, filename)
                        rel = os.path.relpath(full, root).replace("\\", "/")
                        rel_noext = os.path.splitext(rel)[0]
                        stem = os.path.splitext(filename)[0]
                        for key in (
                            rel.lower(),
                            rel_noext.lower(),
                            filename.lower(),
                            stem.lower(),
                        ):
                            mapping.setdefault(key, full)
            self._path_index[category] = mapping
        return self._path_index[category]

    def _find_path(self, kind: str, name: str) -> str | None:
        raw = str(name or "").strip()
        if not raw:
            return None
        categories = _RESOURCE_CATEGORIES.get(kind, ())
        if folder_paths is not None:
            for category in categories:
                try:
                    full_path = folder_paths.get_full_path(category, raw)
                except Exception:  # noqa: BLE001
                    full_path = None
                if full_path and os.path.isfile(full_path):
                    return full_path

        normalized = raw.replace("\\", "/")
        base = normalized.rsplit("/", 1)[-1]
        keys = {
            normalized.lower(),
            os.path.splitext(normalized)[0].lower(),
            base.lower(),
            os.path.splitext(base)[0].lower(),
        }
        for category in categories:
            if folder_paths is not None:
                index = self._index_for(category)
                picked = next((index[key] for key in keys if key in index), None)
                if not picked:
                    continue
                try:
                    full_path = folder_paths.get_full_path(category, picked)
                except Exception:  # noqa: BLE001
                    full_path = None
                if full_path and os.path.isfile(full_path):
                    return full_path
            else:
                index = self._standalone_index(category)
                for key in keys:
                    full_path = index.get(key)
                    if full_path and os.path.isfile(full_path):
                        return full_path
        return None

    def __call__(self, kind: str, name: str) -> tuple[str | None, int | None]:
        key = (kind, str(name or "").replace("\\", "/").strip().lower())
        if key not in self._cache:
            try:
                full_path = self._find_path(kind, name)
                self._cache[key] = _sidecar_model_info(full_path)
            except Exception:  # noqa: BLE001 - metadata is best effort
                self._cache[key] = (None, None)
        return self._cache[key]


def _make_resource_lookup() -> _ResourceLookup:
    return _ResourceLookup()


_RESOURCE_HASH_RE = re.compile(r"^[0-9a-f]{10,64}$")


def _normalize_resource_hash(value: Any) -> str:
    text = str(value or "").strip().lower()
    if _RESOURCE_HASH_RE.fullmatch(text):
        return text[:10]
    return ""


def _apply_resource_metadata(
    details: str,
    checkpoint: str | None,
    loras: list[tuple[str, float | None]],
    resource_lookup: Callable[[str, str], tuple[str | None, int | None]] | None,
) -> str:
    """Add Civitai resource IDs without publishing private LoRA names.

    The structured ``Civitai resources`` field only carries public Civitai
    model/version ids. LoRAs without a local Civitai sidecar are omitted, so a
    private LoRA filename or hash can never leak through prompt tags, hashes or
    this field. The prompt itself has already been stripped of ``<lora:...>``.
    """

    cleaned = _strip_sensitive_details(details or "")
    resources: list[dict[str, Any]] = []
    model_hash = ""
    checkpoint_name = str(checkpoint or "").strip()

    if resource_lookup is not None and checkpoint_name:
        raw_hash, version_id = resource_lookup("checkpoint", checkpoint_name)
        model_hash = _normalize_resource_hash(raw_hash)
        if isinstance(version_id, int) and version_id > 0:
            resources.append({"type": "checkpoint", "modelVersionId": version_id})

    if model_hash:
        cleaned = _remove_detail_fields(cleaned, ["Model hash"])

    seen_versions: set[int] = set()
    if resource_lookup is not None:
        for name, weight in loras or []:
            raw_hash, version_id = resource_lookup("lora", name)
            if not (isinstance(version_id, int) and version_id > 0):
                # No public Civitai id: stay silent instead of exposing the
                # local LoRA name/hash.
                continue
            if version_id in seen_versions:
                continue
            seen_versions.add(version_id)
            entry: dict[str, Any] = {"type": "lora"}
            if weight is not None:
                entry["weight"] = weight
            entry["modelVersionId"] = version_id
            resources.append(entry)

    additions: list[str] = []
    if checkpoint_name and not _detail_field_value(cleaned, "Model"):
        additions.append("Model: " + _quote(_display_resource_name(checkpoint_name)))
    if model_hash:
        additions.append(f"Model hash: {model_hash}")
    if resources:
        encoded = json.dumps(resources, ensure_ascii=False, separators=(",", ":"))
        additions.append(f"Civitai resources: {encoded}")
    if additions:
        base = cleaned.rstrip(" ,")
        cleaned = ", ".join([base, *additions]) if base else ", ".join(additions)
    return cleaned


def _build_from_prompt(
    prompt_text: str | None,
    width: int | None,
    height: int | None,
    resource_lookup: Callable[[str, str], tuple[str | None, int | None]] | None = None,
) -> tuple[str, str, str]:
    """Best-effort A1111 text from the ComfyUI ``prompt`` chunk.

    Only what can be read statically is written: no LoRA prompt tags, no
    private LoRA names. When a local Civitai sidecar resolves a resource id,
    the structured ``Civitai resources`` field is emitted so Civitai can show
    the model and LoRAs without parsing the prompt.
    """

    if not prompt_text:
        return "", "", ""
    try:
        graph = json.loads(prompt_text)
    except ValueError:
        return "", "", ""
    if not isinstance(graph, dict):
        return "", "", ""
    nodes = {str(key): value for key, value in graph.items()
             if isinstance(value, dict)}
    sampler = _find_sampler(nodes)
    if sampler is None:
        return "", "", ""
    inputs = sampler.get("inputs") if isinstance(sampler.get("inputs"), dict) else {}

    positive_link = inputs.get("positive")
    negative_link = inputs.get("negative")
    model_link = inputs.get("model")
    guider = _find_node(nodes, inputs.get("guider"))
    if guider is not None:
        guider_inputs = guider.get("inputs") if isinstance(guider.get("inputs"), dict) else {}
        positive_link = positive_link if positive_link is not None else guider_inputs.get("positive")
        negative_link = negative_link if negative_link is not None else guider_inputs.get("negative")
        model_link = model_link if model_link is not None else guider_inputs.get("model")

    positive = _strip_lora_tags(
        _clean_prompt(_collect_text(nodes, positive_link))
    )
    negative = _strip_lora_tags(
        _clean_prompt(_collect_text(nodes, negative_link))
    )

    fields: list[str] = []

    def add(label: str, value: Any) -> None:
        text = _fmt_number(value) if not isinstance(value, str) else value
        if text:
            fields.append(f"{label}: {text}")

    seed = _sampler_field(nodes, sampler, "seed", "noise")
    if seed is None:
        seed = _sampler_field(nodes, sampler, "noise_seed", "noise")
    steps = _sampler_field(nodes, sampler, "steps", "sigmas")
    sampler_name = _sampler_field(nodes, sampler, "sampler_name", "sampler")
    scheduler = _sampler_field(nodes, sampler, "scheduler", "sigmas")
    cfg = _sampler_field(nodes, sampler, "cfg", "guider")
    denoise = _sampler_field(nodes, sampler, "denoise")

    add("Steps", steps if steps is not None else 0)
    if sampler_name:
        add("Sampler", _quote(str(sampler_name)))
    if scheduler:
        add("Schedule type", _quote(str(scheduler)))
    add("CFG scale", cfg)
    if seed is not None:
        try:
            seed = int(float(seed))
        except (TypeError, ValueError):
            seed = None
        add("Seed", seed)
    if width and height:
        add("Size", f"{int(width)}x{int(height)}")
    checkpoint, loras = _model_chain(nodes, model_link)
    if checkpoint:
        add("Model", _quote(os.path.basename(checkpoint.replace("\\", "/"))))
    if denoise is not None and not isinstance(denoise, str):
        try:
            if float(denoise) < 1:
                add("Denoising strength", float(denoise))
        except (TypeError, ValueError):
            pass

    details = _apply_resource_metadata(
        ", ".join(fields), checkpoint, loras, resource_lookup
    )
    return positive, negative, details


def _compose_parameters(
    prompt: str, negative: str, details: str, flags: dict[str, bool],
    width: int | None, height: int | None,
) -> str:
    parts: list[str] = []
    if flags.get("embed_prompt"):
        if prompt:
            parts.append(prompt)
        if negative:
            parts.append(f"Negative prompt: {negative}")
    if flags.get("embed_metadata") and details:
        parts.append(details)
    elif parts:
        # Civitai only recognises A1111 text when a details line starts with
        # "Steps:". Keep the prompt readable even with generation data off.
        size = f", Size: {int(width)}x{int(height)}" if width and height else ""
        parts.append(f"Steps: 0{size}")
    return "\n".join(parts)


def _embed_png_metadata(
    data: bytes,
    source_data: bytes,
    width: int | None,
    height: int | None,
    flags: dict[str, bool],
    resource_lookup: Callable[[str, str], tuple[str | None, int | None]] | None = None,
) -> tuple[bytes, list[str], list[str]]:
    """Rewrite a PNG's text chunks according to the three publish switches."""

    notes: list[str] = []
    embedded: list[str] = []
    try:
        source = _png_text_map(source_data)
    except ValueError:
        source = {}

    prompt, negative, details = _split_parameters(source.get("parameters", ""))
    if not (prompt or negative or details):
        prompt, negative, details = _build_from_prompt(
            source.get("prompt"), width, height
        )
    # Even a PNG exported by another node can carry private LoRA tags/hashes.
    prompt = _strip_lora_tags(prompt)
    negative = _strip_lora_tags(negative)
    details = _strip_sensitive_details(details)
    # When the image already carried a parameters line, still supplement the
    # resource fields from the ComfyUI graph (if present) and local sidecars.
    checkpoint, loras = _resources_from_prompt(source.get("prompt"))
    if flags.get("embed_metadata") and (checkpoint or loras):
        details = _apply_resource_metadata(
            details, checkpoint, loras, resource_lookup
        )
    if not (prompt or negative or details) and (
        flags.get("embed_metadata") or flags.get("embed_prompt")
    ):
        notes.append("这张 PNG 里没有 parameters/prompt 生成信息，"
                     "无法嵌入模型、种子和提示词")

    replacements: dict[str, str] = {}
    parameters = _compose_parameters(prompt, negative, details, flags, width, height)
    if parameters:
        replacements["parameters"] = parameters
        if flags.get("embed_metadata") and details:
            embedded.append("metadata")
        if flags.get("embed_prompt") and (prompt or negative):
            embedded.append("prompt")

    if flags.get("embed_workflow"):
        copied = False
        for key in ("prompt", "workflow"):
            text = source.get(key)
            if text:
                replacements[key] = text
                copied = True
        if copied:
            embedded.append("workflow")
        else:
            notes.append("这张 PNG 里没有可复制的 ComfyUI 工作流")

    try:
        return _rewrite_png(data, replacements), embedded, notes
    except (ValueError, struct.error) as error:
        _common().log_exception("png_metadata_rewrite", error)
        notes.append("写入 PNG 元数据失败，已按原图上传")
        return data, [], notes


def _clean_tags(value: Any) -> list[str]:
    if isinstance(value, str):
        raw = re.split(r"[,，]", value)
    elif isinstance(value, list):
        raw = value
    else:
        raw = []
    tags: list[str] = []
    for tag in raw:
        if not isinstance(tag, str):
            continue
        cleaned = tag.strip().lstrip("#").strip()
        if cleaned and cleaned not in tags:
            tags.append(cleaned)
    return tags[:20]


def _prepare_publish_media(
    filename: str,
    subfolder: str,
    asset_type: str,
    body: dict[str, Any],
) -> tuple[str, str, int, int, list[str], list[str]]:
    path = _resolve_asset_path(filename, subfolder, asset_type)
    prepared, content_type, width, height, note = _prepare_image(path)
    data = prepared
    settings = _q()._read_settings()
    flags = {
        "embed_metadata": _q()._as_bool(
            body.get("embed_metadata"),
            default=bool(settings.get("embed_metadata", True)),
        ),
        "embed_prompt": _q()._as_bool(
            body.get("embed_prompt"),
            default=bool(settings.get("embed_prompt", True)),
        ),
        "embed_workflow": _q()._as_bool(
            body.get("embed_workflow"),
            default=bool(settings.get("embed_workflow", False)),
        ),
    }
    notes = [note] if note else []
    embedded: list[str] = []
    if content_type == "image/png":
        if note:
            try:
                with open(path, "rb") as handle:
                    source_bytes = handle.read()
            except OSError:
                source_bytes = prepared
        else:
            source_bytes = prepared
        resource_lookup = (
            _make_resource_lookup() if flags.get("embed_metadata") else None
        )
        data, embedded, embed_notes = _embed_png_metadata(
            data, source_bytes, width, height, flags, resource_lookup
        )
        notes.extend(embed_notes)
        if len(data) > _q().MAX_UPLOAD_BYTES:
            data = prepared
            embedded = []
            notes.append("嵌入元数据后超过 10 MB，已按原图上传")
    elif any(flags.values()):
        notes.append("只有 PNG 会写入元数据；这张图按原样上传")
    encoded = base64.b64encode(data).decode("ascii")
    return encoded, content_type, width, height, notes, embedded
