"""Publish a generated asset to Civitai through the official Civitai MCP server.

The frontend extension adds one item to the asset sidebar's context menu. This
module owns the parts the browser must not do itself: resolving the file inside
ComfyUI's output/input roots, reading the API key without ever sending it back
to the browser, and speaking JSON-RPC to ``https://mcp.civitai.com/mcp``.

The MCP server's relevant tools are:

* ``upload_image`` -- accepts base64 image bytes, returns an image UUID.
* ``create_post``  -- creates a post from image UUIDs, optionally publishing it.
* ``whoami``       -- smoke-tests the key and reports onboarding state.

There is deliberately no model-file upload here: the official Civitai MCP
server exposes image posts and articles, not ``POST /api/v1/models``.
"""

from __future__ import annotations

import asyncio
import base64
import codecs
import io
import json
import mimetypes
import os
import re
import struct
import time
import zlib
from typing import Any
from urllib.parse import urlparse

import aiohttp
from aiohttp import web

try:
    import folder_paths  # type: ignore
except ImportError:  # standalone mode
    folder_paths = None  # type: ignore

DEFAULT_MCP_URL = "https://mcp.civitai.com/mcp"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # upload_image's documented limit
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
USER_AGENT = "ComfyUI-Waxa-Studio/0.7.0"

#: Shown in the publish dialog so a stale frontend/backend is obvious.
PLUGIN_VERSION = "0.7.0"

#: PNG text chunks this feature owns. Everything else in the file is copied
#: through untouched, so the image bytes and any foreign metadata survive.
MANAGED_PNG_TEXT_KEYS = ("parameters", "prompt", "workflow")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

#: Formats upload_image accepts, mapped to the Content-Type the MCP tool accepts.
UPLOAD_FORMATS = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "GIF": "image/gif",
    "WEBP": "image/webp",
    "AVIF": "image/avif",
}

#: Extensions we are willing to read even if Pillow cannot identify the bytes.
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif")

_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_ROUTES_REGISTERED = False


class CivitaiError(RuntimeError):
    """An error that should be shown to the user verbatim."""

    def __init__(self, message: str, *, code: str = "civitai_error",
                 status: int = 502):
        super().__init__(message)
        self.code = code
        self.status = status


# --------------------------------------------------------------------------- settings


def _settings_dir() -> str:
    """Where the API key lives.

    ``user/default`` is ComfyUI's own per-install user directory, so the key is
    not inside the custom node (which may be a git checkout) and survives
    updates of this pack.
    """

    base = os.path.abspath(os.environ["WAXA_USER_DIR"]) if os.environ.get("WAXA_USER_DIR") else folder_paths.get_user_directory()
    return os.path.join(base, "default", "comfyui-waxa-tools")


def _settings_path() -> str:
    return os.path.join(_settings_dir(), "civitai.json")


def _default_settings() -> dict[str, Any]:
    return {
        "api_key": "",
        "mcp_url": DEFAULT_MCP_URL,
        "proxy": "",
        "default_tags": [],
        "publish_immediately": True,
        "embed_metadata": True,
        "embed_prompt": True,
        "embed_workflow": False,
    }


def _read_settings() -> dict[str, Any]:
    settings = _default_settings()
    try:
        with open(_settings_path(), "r", encoding="utf-8") as handle:
            saved = json.load(handle)
        if isinstance(saved, dict):
            settings.update(saved)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as error:
        print(f"[waxa-tools] could not read Civitai settings: {error}")
    return settings


def _write_settings(settings: dict[str, Any]) -> None:
    directory = _settings_dir()
    os.makedirs(directory, exist_ok=True)
    target = _settings_path()
    temporary = target + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(settings, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(temporary, target)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass  # Windows may ignore POSIX bits; the file is still per-user.


def _mask_key(key: str) -> str:
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "•" * len(key)
    return f"{key[:4]}{'•' * 8}{key[-4:]}"


def _resolve_key(explicit: str | None) -> str:
    """Resolve the key in the order the UI expects: typed > saved > env."""

    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    saved = str(_read_settings().get("api_key") or "").strip()
    if saved:
        return saved
    return os.environ.get("CIVITAI_API_KEY", "").strip()


def _env_proxy() -> str:
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy",
                 "ALL_PROXY", "all_proxy"):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def _has_standard_proxy() -> bool:
    """aiohttp's ``trust_env`` only understands HTTP(S)_PROXY, not ALL_PROXY."""

    return any(
        os.environ.get(name, "").strip()
        for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy")
    )


def _mask_proxy(value: str) -> str:
    """Show which proxy is in use without echoing credentials."""

    value = (value or "").strip()
    if not value:
        return ""
    try:
        parsed = urlparse(value)
    except ValueError:
        return value
    if parsed.username or parsed.password:
        host = parsed.hostname or ""
        port = f":{parsed.port}" if parsed.port else ""
        return f"{parsed.scheme}://***@{host}{port}"
    return value


def _normalize_proxy(value: Any) -> str:
    proxy = str(value or "").strip()
    if proxy and not (
        proxy.startswith("http://")
        or proxy.startswith("https://")
        or proxy.startswith("socks")
        or proxy.lower() in {"none", "direct", "off"}
    ):
        raise CivitaiError("代理必须是 http(s)://、socks://，或 none。",
                           code="bad_request", status=400)
    return proxy


def _as_bool(value: Any, *, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"1", "true", "yes", "on"}:
            return True
        if text in {"0", "false", "no", "off", ""}:
            return False
    return default


def _public_settings(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = settings or _read_settings()
    key = str(settings.get("api_key") or "").strip()
    env_key = os.environ.get("CIVITAI_API_KEY", "").strip()
    return {
        "version": PLUGIN_VERSION,
        "has_key": bool(key),
        "has_env_key": bool(env_key),
        "key_hint": _mask_key(key),
        "mcp_url": settings.get("mcp_url") or DEFAULT_MCP_URL,
        "proxy": _mask_proxy(settings.get("proxy") or ""),
        "env_proxy": _mask_proxy(_env_proxy()),
        "default_tags": settings.get("default_tags") or [],
        "publish_immediately": bool(settings.get("publish_immediately", True)),
        "embed_metadata": bool(settings.get("embed_metadata", True)),
        "embed_prompt": bool(settings.get("embed_prompt", True)),
        "embed_workflow": bool(settings.get("embed_workflow", False)),
    }


# ------------------------------------------------------------------------------ mcp


def _parse_mcp_body(text: str, content_type: str) -> dict[str, Any]:
    """Read a JSON or SSE JSON-RPC response.

    Streamable HTTP servers may answer either way. SSE frames can contain
    several messages; the last one carrying a ``result`` or ``error`` wins.
    """

    stripped = text.lstrip()
    if "text/event-stream" in (content_type or "") or stripped.startswith(
        ("event:", "data:")
    ):
        messages: list[dict[str, Any]] = []
        for line in text.splitlines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data or data == "[DONE]":
                continue
            try:
                parsed = json.loads(data)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                messages.append(parsed)
        for message in reversed(messages):
            if "result" in message or "error" in message:
                return message
        if messages:
            return messages[-1]
        raise CivitaiError("Civitai MCP 返回了无法解析的事件流。",
                           code="bad_mcp_response")

    try:
        parsed = json.loads(text)
    except ValueError as error:
        raise CivitaiError(
            f"Civitai MCP 返回了非 JSON 响应：{text[:300]}",
            code="bad_mcp_response",
        ) from error
    if not isinstance(parsed, dict):
        raise CivitaiError("Civitai MCP 返回了意外的响应结构。",
                           code="bad_mcp_response")
    return parsed


def _tool_text(result: dict[str, Any]) -> str:
    parts: list[str] = []
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            text = item.get("text")
            if isinstance(text, str):
                parts.append(text)
    return "\n".join(parts).strip()


def _tool_payload(result: dict[str, Any]) -> dict[str, Any]:
    """Prefer structuredContent, fall back to a JSON object in the text block."""

    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return structured
    text = _tool_text(result)
    if text:
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            return parsed
    return {"text": text} if text else {}


def _tool_error(message: str) -> CivitaiError:
    """Turn Civitai's free-form tool error into something actionable.

    The MCP server sometimes reports auth failures as an ``isError`` result
    rather than an HTTP 401, so status alone is not enough.
    """

    text = (message or "").strip() or "未知错误"
    lowered = text.lower()
    if "getselfstatus" in lowered and "public api" in lowered:
        return CivitaiError(
            "Civitai 的 whoami 检查接口已经下线"
            "（user.getSelfStatus: Please use the public API instead），"
            "这次无法验证 Key。它通常不代表 Key 无效；请直接点「发布」试一次，"
            "发帖时若权限不足会返回具体原因。",
            code="whoami_unavailable",
            status=503,
        )
    if "onboard" in lowered:
        return CivitaiError(
            "Civitai 账号还没有完成 onboarding。请先在 civitai.com 完成账号引导，"
            "否则发帖会被拒绝。",
            code="onboarding_required",
            status=403,
        )
    if "muted" in lowered or "mute" in lowered:
        return CivitaiError(
            "Civitai 账号被静音（muted），无法发帖或评论。",
            code="account_muted",
            status=403,
        )
    if "mediawrite" in lowered or "scope" in lowered or "permission" in lowered:
        return CivitaiError(
            "Civitai API Key 缺少 MediaWrite 权限。请重新生成一个 Full access Key。",
            code="missing_scope",
            status=403,
        )
    if any(
        marker in lowered
        for marker in (
            "401", "unauthorized", "invalid api key", "api key", "public api",
            "not authenticated", "token",
        )
    ):
        return CivitaiError(
            "Civitai API Key 无效或没有被识别。请到 civitai.com/user/account "
            "重新生成一个带 MediaWrite 权限的 Key。",
            code="invalid_api_key",
            status=401,
        )
    return CivitaiError(f"Civitai MCP 工具执行失败：{text}",
                        code="tool_error")


_request_counter = 0


def _next_request_id() -> int:
    global _request_counter
    _request_counter += 1
    return int(time.time() * 1000) * 1000 + (_request_counter % 1000)


class _SSEParser:
    """Incremental parser for ``text/event-stream`` JSON-RPC messages.

    Kept separate from the aiohttp reader so the framing rules can be tested
    without a network stack.
    """

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._buffer = ""
        self._data: list[str] = []
        self.fallback: dict[str, Any] | None = None

    def _take_event(self) -> dict[str, Any] | None:
        payload = "\n".join(self._data).strip()
        self._data.clear()
        if not payload or payload == "[DONE]":
            return None
        try:
            message = json.loads(payload)
        except ValueError:
            return None
        if not isinstance(message, dict):
            return None
        if "result" not in message and "error" not in message:
            return None
        return message

    def _take_line(self, line: str) -> dict[str, Any] | None:
        if line.endswith("\r"):
            line = line[:-1]
        if line.startswith("data:"):
            self._data.append(line[5:].lstrip())
            return None
        if line == "":
            return self._take_event()
        return None

    def feed(self, chunk: bytes | None = None) -> list[dict[str, Any]]:
        """Consume bytes; pass ``None`` to flush the final partial event."""

        if chunk is None:
            self._buffer += self._decoder.decode(b"", final=True)
        else:
            self._buffer += self._decoder.decode(chunk)
        messages: list[dict[str, Any]] = []
        while True:
            newline = self._buffer.find("\n")
            if newline < 0:
                break
            line, self._buffer = self._buffer[:newline], self._buffer[newline + 1:]
            message = self._take_line(line)
            if message is not None:
                messages.append(message)
        if chunk is None:
            if self._buffer:
                line, self._buffer = self._buffer, ""
                message = self._take_line(line)
                if message is not None:
                    messages.append(message)
            if self._data:
                message = self._take_event()
                if message is not None:
                    messages.append(message)
        return messages


async def _read_mcp_message(
    response: aiohttp.ClientResponse, request_id: int
) -> dict[str, Any]:
    """Read the JSON-RPC answer without waiting for an open SSE stream to close.

    Civitai's MCP endpoint answers ``tools/call`` with ``text/event-stream`` and
    keeps the stream open, so ``response.text()`` blocks forever. Parse events
    incrementally and return as soon as the message carrying our request id is
    complete.
    """

    content_type = response.headers.get("Content-Type", "")
    if "text/event-stream" not in content_type.lower():
        text = await response.text(errors="replace")
        if len(text) > MAX_RESPONSE_BYTES:
            raise CivitaiError("Civitai MCP 返回的内容过大。",
                               code="bad_mcp_response")
        return _parse_mcp_body(text, content_type)

    parser = _SSEParser()
    total = 0

    def matching(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
        for message in messages:
            # One request per connection, so a result without an id is ours too.
            if message.get("id") is None or str(message.get("id")) == str(request_id):
                return message
            parser.fallback = message
        return None

    async for chunk in response.content.iter_any():
        total += len(chunk)
        if total > MAX_RESPONSE_BYTES:
            raise CivitaiError("Civitai MCP 返回的内容过大。",
                               code="bad_mcp_response")
        message = matching(parser.feed(chunk))
        if message is not None:
            return message

    message = matching(parser.feed(None))
    if message is not None:
        return message
    if parser.fallback is not None:
        return parser.fallback
    raise CivitaiError(
        f"Civitai MCP 没有在事件流里返回结果（HTTP {response.status}）。",
        code="bad_mcp_response",
    )


async def _post_mcp_once(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    timeout: float,
    proxy: str | None,
    trust_env: bool,
) -> dict[str, Any]:
    timeout_config = aiohttp.ClientTimeout(
        total=timeout, connect=min(15.0, timeout), sock_read=timeout
    )
    async with aiohttp.ClientSession(
        timeout=timeout_config, trust_env=trust_env
    ) as session:
        async with session.post(
            url, json=payload, headers=headers, proxy=proxy
        ) as response:
            if response.status == 401:
                raise CivitaiError(
                    "Civitai 拒绝了 API Key（401）。请到 civitai.com/user/account "
                    "重新生成一个带 MediaWrite 权限的 Key。",
                    code="invalid_api_key",
                    status=401,
                )
            if response.status == 403:
                raise CivitaiError(
                    "Civitai 拒绝了这个操作（403）。请确认账号已完成 onboarding、"
                    "没有被静音，并且 API Key 有 MediaWrite 权限。",
                    code="forbidden",
                    status=403,
                )
            if response.status == 413:
                raise CivitaiError(
                    "Civitai 认为上传内容太大（413）。请压缩图片后重试。",
                    code="too_large",
                    status=413,
                )
            if response.status == 429:
                raise CivitaiError(
                    "Civitai 限流了（429）。请稍等一会儿再试。",
                    code="rate_limited",
                    status=429,
                )
            if response.status >= 400:
                try:
                    detail = (await response.text(errors="replace")).strip()[:500]
                except Exception:  # noqa: BLE001 - best effort on an error body
                    detail = ""
                raise CivitaiError(
                    f"Civitai MCP 请求失败（HTTP {response.status}）：{detail}",
                    code="http_error",
                    status=502,
                )

            data = await _read_mcp_message(response, payload["id"])

    if "error" in data:
        error = data["error"]
        message = error.get("message") if isinstance(error, dict) else str(error)
        raise CivitaiError(f"Civitai MCP 返回错误：{message}",
                           code="mcp_error")
    result = data.get("result")
    if not isinstance(result, dict):
        raise CivitaiError("Civitai MCP 没有返回结果。",
                           code="bad_mcp_response")
    if result.get("isError"):
        message = _tool_text(result) or "未知错误"
        raise _tool_error(message)
    return result


def _proxy_attempts(proxy_setting: str) -> list[tuple[str | None, bool, str]]:
    """Return ``(proxy, trust_env, label)`` attempts, in order.

    An empty setting means "follow the environment, then try a direct
    connection". A configured proxy is used verbatim and is never replaced by a
    direct connection: if the user pinned a proxy, they want it pinned.
    """

    lowered = (proxy_setting or "").strip().lower()
    if lowered in {"none", "direct", "off"}:
        return [(None, False, "直连")]
    if proxy_setting:
        return [(proxy_setting, False, proxy_setting)]
    env_proxy = _env_proxy()
    if env_proxy:
        if not _has_standard_proxy():
            # ALL_PROXY-only setups: hand the URL to aiohttp explicitly.
            return [
                (env_proxy, False, f"系统代理 {_mask_proxy(env_proxy)}"),
                (None, False, "直连"),
            ]
        return [
            (None, True, f"系统代理 {_mask_proxy(env_proxy)}"),
            (None, False, "直连"),
        ]
    return [(None, False, "直连")]


async def _mcp_call(
    api_key: str,
    tool: str,
    arguments: dict[str, Any],
    *,
    timeout: float = 300,
    proxy: str | None = None,
    retry_timeout: bool = False,
) -> dict[str, Any]:
    settings = _read_settings()
    url = str(settings.get("mcp_url") or DEFAULT_MCP_URL).strip() or DEFAULT_MCP_URL
    if isinstance(proxy, str):
        proxy_setting = proxy.strip()
    else:
        proxy_setting = str(settings.get("proxy") or "").strip()

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "User-Agent": USER_AGENT,
        "Authorization": f"Bearer {api_key}",
    }
    payload = {
        "jsonrpc": "2.0",
        "id": _next_request_id(),
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments},
    }

    attempts = _proxy_attempts(proxy_setting)
    deadline = time.monotonic() + timeout
    problems: list[tuple[str, str, bool]] = []

    for index, (proxy_value, trust_env, label) in enumerate(attempts):
        remaining = deadline - time.monotonic()
        if remaining <= 1:
            break
        if len(attempts) == 1:
            attempt_timeout = remaining
        else:
            share = 0.45 if index == 0 else 1.0
            attempt_timeout = max(5.0, min(remaining, timeout * share))
        try:
            return await _post_mcp_once(
                url, headers, payload,
                timeout=attempt_timeout,
                proxy=proxy_value,
                trust_env=trust_env,
            )
        except CivitaiError:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as error:
            describe = str(error).strip() or type(error).__name__
            timed_out = isinstance(error, TimeoutError)
            problems.append((label, describe, timed_out))
            # A read timeout may mean the server already ran the tool, so only
            # idempotent calls (whoami) may retry after one. Publish retries
            # only when the connection itself failed, never after a send.
            if index + 1 < len(attempts) and (retry_timeout or not timed_out):
                print(f"[waxa-tools] Civitai MCP via {label} failed "
                      f"({describe}); trying {attempts[index + 1][2]}")
                continue
            break

    detail = "；".join(
        f"{label} → {'超时' if timed_out else message}"
        for label, message, timed_out in problems
    ) or "没有可用的连接方式"
    if any(timed_out for _, _, timed_out in problems):
        raise CivitaiError(
            f"连接 Civitai MCP 超时（{timeout:.0f}s）：{detail}。"
            "请在发布窗口的「高级」里填写可用代理，或把代理设为 none 强制直连。",
            code="timeout",
            status=504,
        )
    raise CivitaiError(
        f"连接 Civitai MCP 失败：{detail}。请检查网络或代理设置。",
        code="network_error",
    )


def _extract_uuid(payload: dict[str, Any]) -> str:
    candidates: list[Any] = [
        payload.get("uuid"),
        payload.get("imageUuid"),
        payload.get("image_uuid"),
    ]
    image = payload.get("image")
    if isinstance(image, dict):
        candidates.extend([image.get("uuid"), image.get("id")])
    for candidate in candidates:
        if isinstance(candidate, str) and _UUID_RE.fullmatch(candidate.strip()):
            return candidate.strip()

    text = json.dumps(payload, ensure_ascii=False)
    match = _UUID_RE.search(text)
    if match:
        return match.group(0)
    raise CivitaiError(
        "上传成功，但没能在 Civitai 的响应里找到图片 UUID。",
        code="missing_image_uuid",
    )


def _extract_post(payload: dict[str, Any]) -> tuple[int | None, str | None]:
    candidates: list[Any] = [
        payload.get("id"),
        payload.get("postId"),
        payload.get("post_id"),
    ]
    post = payload.get("post")
    if isinstance(post, dict):
        candidates.extend([post.get("id"), post.get("postId")])
        url = post.get("url")
        if isinstance(url, str) and url.startswith("http"):
            return _as_int(post.get("id") or post.get("postId")), url

    post_id = next((_as_int(value) for value in candidates
                    if _as_int(value) is not None), None)
    url = payload.get("url")
    if not (isinstance(url, str) and url.startswith("http")):
        url = None
    return post_id, url


def _as_int(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _pick(*values: Any) -> Any:
    """First value that is not ``None``; keeps ``False`` distinct from missing."""

    return next((value for value in values if value is not None), None)


# ---------------------------------------------------------------------------- files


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
        base_dir = folder_paths.get_directory_by_type(asset_type)
        if not base_dir:
            raise CivitaiError(f"找不到 {asset_type} 目录。",
                               code="bad_request", status=400)

        relative = os.path.join(str(subfolder or ""), filename)
        try:
            path = folder_paths.get_annotated_filepath(relative, default_dir=base_dir)
        except ValueError as error:
            raise CivitaiError(f"非法文件路径：{error}",
                               code="bad_request", status=400) from error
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

            if content_type and size <= MAX_UPLOAD_BYTES:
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
            elif size > MAX_UPLOAD_BYTES:
                note = "原图超过 10 MB，已自动压缩为 JPEG"
            data, new_width, new_height = _image_to_jpeg(image, MAX_UPLOAD_BYTES)
            return data, "image/jpeg", new_width, new_height, note
    except CivitaiError:
        raise
    except Exception as error:
        # AVIF support depends on the Pillow build. If the bytes are a format
        # upload_image accepts and fit, let Civitai inspect them.
        if extension in IMAGE_EXTENSIONS and size <= MAX_UPLOAD_BYTES:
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
        raise CivitaiError(f"无法读取图片：{error}",
                           code="bad_image", status=400) from error


# ------------------------------------------------------------------ metadata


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

    if depth > 12:
        return None
    target, _ = _link_target(value)
    if target is None:
        return value
    node = nodes.get(target)
    if not isinstance(node, dict):
        return None
    inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
    for key in ("value", "int", "float", "string", "seed", "noise_seed",
                "steps", "text"):
        if key in inputs:
            return _scalar(nodes, inputs[key], depth + 1)
    return None


_TEXT_KEYS = (
    "conditioning", "conditioning_1", "conditioning_2", "conditioning_3",
    "conditioning_to", "conditioning_from", "positive", "negative",
)


def _collect_text(nodes: dict[str, Any], value: Any,
                  seen: set[str] | None = None) -> str:
    """Follow conditioning links back to their CLIP text encoders."""

    seen = seen if seen is not None else set()
    target, _ = _link_target(value)
    if target is None:
        return str(value) if isinstance(value, str) else ""
    if target in seen or len(seen) > 200:
        return ""
    seen.add(target)
    node = nodes.get(target)
    if not isinstance(node, dict):
        return ""
    inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
    pieces: list[str] = []
    text = inputs.get("text")
    if isinstance(text, str):
        pieces.append(text)
    elif _link_target(text)[0] is not None:
        pieces.append(_collect_text(nodes, text, seen))
    for key in _TEXT_KEYS:
        if key in inputs:
            piece = _collect_text(nodes, inputs[key], seen)
            if piece:
                pieces.append(piece)
    return "\n".join(piece for piece in pieces if piece)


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


def _model_chain(nodes: dict[str, Any], value: Any) -> tuple[str | None, list[str]]:
    checkpoint = None
    loras: list[str] = []
    seen: set[str] = set()
    current = value
    while True:
        target, _ = _link_target(current)
        if target is None or target in seen:
            break
        seen.add(target)
        node = nodes.get(target)
        if not isinstance(node, dict):
            break
        inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
        if "lora_name" in inputs and "model" in inputs:
            name = inputs.get("lora_name")
            if isinstance(name, str) and name:
                loras.append(name)
            current = inputs.get("model")
            continue
        for key in ("ckpt_name", "unet_name"):
            if isinstance(inputs.get(key), str):
                checkpoint = inputs[key]
                break
        if checkpoint:
            break
        if "model" in inputs:
            current = inputs["model"]
            continue
        break
    return checkpoint, loras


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


def _build_from_prompt(
    prompt_text: str | None, width: int | None, height: int | None
) -> tuple[str, str, str]:
    """Best-effort A1111 text from the ComfyUI ``prompt`` chunk.

    Only what can be read statically is written: no model hashes, because
    hashing a multi-GB checkpoint on publish would stall ComfyUI.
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

    positive = _clean_prompt(_collect_text(nodes, positive_link))
    negative = _clean_prompt(_collect_text(nodes, negative_link))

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
    checkpoint, _loras = _model_chain(nodes, model_link)
    if checkpoint:
        add("Model", _quote(os.path.basename(checkpoint.replace("\\", "/"))))
    if denoise is not None and not isinstance(denoise, str):
        try:
            if float(denoise) < 1:
                add("Denoising strength", float(denoise))
        except (TypeError, ValueError):
            pass

    return positive, negative, ", ".join(fields)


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
        notes.append(f"写入 PNG 元数据失败（{error}），已按原图上传")
        return data, [], notes


# --------------------------------------------------------------------------- routes


def _json_error(message: str, *, code: str = "error", status: int = 400,
                **extra: Any) -> web.Response:
    return web.json_response(
        {"error": message, "code": code, **extra},
        status=status,
        headers={"Cache-Control": "no-store"},
    )


async def _json_body(request: web.Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except (ValueError, TypeError, aiohttp.ContentTypeError) as error:
        raise CivitaiError("请求体不是合法 JSON。",
                           code="bad_request", status=400) from error
    if not isinstance(body, dict):
        raise CivitaiError("请求体必须是 JSON 对象。",
                           code="bad_request", status=400)
    return body


async def settings_get(_request: web.Request) -> web.Response:
    return web.json_response(_public_settings(),
                             headers={"Cache-Control": "no-store"})


async def settings_post(request: web.Request) -> web.Response:
    try:
        body = await _json_body(request)
        settings = _read_settings()

        if body.get("clear_key") is True:
            settings["api_key"] = ""
        elif isinstance(body.get("api_key"), str) and body["api_key"].strip():
            settings["api_key"] = body["api_key"].strip()

        if isinstance(body.get("mcp_url"), str) and body["mcp_url"].strip():
            url = body["mcp_url"].strip()
            if not (url.startswith("https://") or url.startswith("http://")):
                raise CivitaiError("MCP 地址必须以 http:// 或 https:// 开头。",
                                   code="bad_request", status=400)
            host = (urlparse(url).hostname or "").lower()
            if host not in {"mcp.civitai.com", "127.0.0.1", "localhost", "::1"}:
                raise CivitaiError(
                    "MCP 地址只允许 mcp.civitai.com 或本机地址，"
                    "以免把 API Key 发给未知服务器。",
                    code="bad_request",
                    status=400,
                )
            settings["mcp_url"] = url

        if isinstance(body.get("proxy"), str):
            incoming_proxy = body["proxy"].strip()
            existing_proxy = str(settings.get("proxy") or "")
            if not (existing_proxy and incoming_proxy == _mask_proxy(existing_proxy)):
                settings["proxy"] = _normalize_proxy(incoming_proxy)

        if "default_tags" in body:
            tags = body["default_tags"]
            if not isinstance(tags, list) or not all(
                isinstance(tag, str) for tag in tags
            ):
                raise CivitaiError("default_tags 必须是字符串数组。",
                                   code="bad_request", status=400)
            settings["default_tags"] = [
                tag.strip().lstrip("#") for tag in tags if tag.strip()
            ][:20]

        if "publish_immediately" in body:
            settings["publish_immediately"] = _as_bool(
                body["publish_immediately"],
                default=bool(settings.get("publish_immediately", True)),
            )

        for key in ("embed_metadata", "embed_prompt", "embed_workflow"):
            if key in body:
                settings[key] = _as_bool(
                    body[key], default=bool(settings.get(key, key != "embed_workflow"))
                )

        _write_settings(settings)
        return web.json_response(_public_settings(settings),
                                 headers={"Cache-Control": "no-store"})
    except CivitaiError as error:
        return _json_error(str(error), code=error.code, status=error.status)
    except Exception as error:  # noqa: BLE001 - HTTP boundary
        import traceback
        traceback.print_exc()
        return _json_error(f"保存设置失败：{error}",
                           code="internal_error", status=500)


async def whoami(request: web.Request) -> web.Response:
    try:
        body = await _json_body(request)
        key = _resolve_key(body.get("api_key"))
        if not key:
            return _json_error("还没有配置 Civitai API Key。",
                               code="missing_api_key", status=401)
        proxy = _normalize_proxy(body["proxy"]) if isinstance(body.get("proxy"), str) else None
        # 18s is deliberate: the UI shows a per-second countdown and a timeout
        # must not look like a frozen dialog. A healthy MCP call answers in 1-3s.
        started = time.monotonic()
        print(f"[waxa-tools] Civitai whoami: start (proxy={proxy or 'auto'})")
        try:
            result = await _mcp_call(
                key, "whoami", {}, timeout=18, proxy=proxy, retry_timeout=True
            )
        except CivitaiError:
            print("[waxa-tools] Civitai whoami: failed after "
                  f"{time.monotonic() - started:.2f}s")
            raise
        print("[waxa-tools] Civitai whoami: ok after "
              f"{time.monotonic() - started:.2f}s")
        payload = _tool_payload(result)
        user = payload.get("user") if isinstance(payload.get("user"), dict) else {}
        status = payload.get("status") if isinstance(payload.get("status"), dict) else {}
        return web.json_response(
            {
                "ok": True,
                "verified": True,
                "id": _pick(payload.get("id"), user.get("id")),
                "username": _pick(payload.get("username"), user.get("username")),
                "isOnboarded": _pick(
                    payload.get("isOnboarded"),
                    payload.get("is_onboarded"),
                    status.get("isOnboarded"),
                    status.get("is_onboarded"),
                ),
                "isMuted": _pick(
                    payload.get("isMuted"), payload.get("muted"),
                    status.get("isMuted"), status.get("muted"),
                ),
                "isModerator": _pick(
                    payload.get("isModerator"), status.get("isModerator")
                ),
                "text": _tool_text(result) if not payload else "",
            },
            headers={"Cache-Control": "no-store"},
        )
    except CivitaiError as error:
        if error.code == "whoami_unavailable":
            # The MCP tool itself is broken; this says nothing about the key.
            # Report it as a warning instead of a failed connection test.
            return web.json_response(
                {"ok": True, "verified": False, "warning": str(error)},
                headers={"Cache-Control": "no-store"},
            )
        return _json_error(str(error), code=error.code, status=error.status)
    except Exception as error:  # noqa: BLE001 - HTTP boundary
        import traceback
        traceback.print_exc()
        return _json_error(f"连接测试失败：{error}",
                           code="internal_error", status=500)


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
    settings = _read_settings()
    flags = {
        "embed_metadata": _as_bool(
            body.get("embed_metadata"),
            default=bool(settings.get("embed_metadata", True)),
        ),
        "embed_prompt": _as_bool(
            body.get("embed_prompt"),
            default=bool(settings.get("embed_prompt", True)),
        ),
        "embed_workflow": _as_bool(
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
        data, embedded, embed_notes = _embed_png_metadata(
            data, source_bytes, width, height, flags
        )
        notes.extend(embed_notes)
        if len(data) > MAX_UPLOAD_BYTES:
            data = prepared
            embedded = []
            notes.append("嵌入元数据后超过 10 MB，已按原图上传")
    elif any(flags.values()):
        notes.append("只有 PNG 会写入元数据；这张图按原样上传")
    encoded = base64.b64encode(data).decode("ascii")
    return encoded, content_type, width, height, notes, embedded


async def publish(request: web.Request) -> web.Response:
    try:
        body = await _json_body(request)
        key = _resolve_key(body.get("api_key"))
        if not key:
            return _json_error(
                "还没有配置 Civitai API Key。请先在发布窗口里填入 API Key。",
                code="missing_api_key",
                status=401,
            )

        filename = body.get("filename")
        if not filename:
            raise CivitaiError("缺少 filename 参数。", code="missing_filename", status=400)
        asset_type = body.get("type") or "output"
        subfolder = body.get("subfolder") or ""
        encoded_data, content_type, width, height, notes, embedded = await asyncio.to_thread(
            _prepare_publish_media, str(filename), str(subfolder), str(asset_type), body
        )
        proxy = _normalize_proxy(body["proxy"]) if isinstance(body.get("proxy"), str) else None

        title = str(body.get("title") or "").strip()
        if not title:
            title = os.path.splitext(str(filename))[0]
        title = title[:100]
        detail = str(body.get("detail") or "")[:20_000]
        tags = _clean_tags(body.get("tags"))
        publish_now = _as_bool(body.get("publish"), default=True)

        print(f"[waxa-tools] publish: {filename} "
              f"({content_type}), embedding={embedded or 'none'}")
        upload_started = time.monotonic()
        upload = _tool_payload(await _mcp_call(
            key,
            "upload_image",
            {
                "data": encoded_data,
                "contentType": content_type,
            },
            timeout=120,
            proxy=proxy,
        ))
        image_uuid = _extract_uuid(upload)
        print("[waxa-tools] publish: upload ok after "
              f"{time.monotonic() - upload_started:.2f}s ({image_uuid})")
        uploaded_width = _as_int(upload.get("width")) or width
        uploaded_height = _as_int(upload.get("height")) or height

        image: dict[str, Any] = {"uuid": image_uuid, "type": "image"}
        if uploaded_width and uploaded_height:
            image["width"] = uploaded_width
            image["height"] = uploaded_height

        arguments: dict[str, Any] = {
            "images": [image],
            "title": title,
            "publish": publish_now,
        }
        if detail:
            arguments["detail"] = detail
        if tags:
            arguments["tags"] = tags
        version_id = _as_int(body.get("model_version_id"))
        if version_id:
            arguments["modelVersionId"] = version_id
        collection_id = _as_int(body.get("collection_id"))
        if collection_id:
            arguments["collectionId"] = collection_id

        post_result = await _mcp_call(
            key, "create_post", arguments, timeout=300, proxy=proxy
        )
        post = _tool_payload(post_result)
        post_id, post_url = _extract_post(post)
        if not post_url:
            match = re.search(
                r"https?://(?:www\.)?civitai\.com/posts/(\d+)",
                _tool_text(post_result),
            )
            if match:
                post_id = post_id or int(match.group(1))
                post_url = match.group(0)
        if not post_url and post_id:
            post_url = f"https://civitai.com/posts/{post_id}"

        processing = post.get("processingImageIds") or []
        return web.json_response(
            {
                "ok": True,
                "post_id": post_id,
                "post_url": post_url,
                "image_uuid": image_uuid,
                "width": uploaded_width,
                "height": uploaded_height,
                "published": publish_now,
                "processing_image_ids": processing
                if isinstance(processing, list) else [],
                "message": _tool_text(post_result),
                "note": "；".join(notes),
                "embedded": embedded,
            },
            headers={"Cache-Control": "no-store"},
        )
    except CivitaiError as error:
        return _json_error(str(error), code=error.code, status=error.status)
    except Exception as error:  # noqa: BLE001 - HTTP boundary
        import traceback
        traceback.print_exc()
        return _json_error(f"发布失败：{error}", code="internal_error", status=500)


def register_routes() -> None:
    """Attach the HTTP endpoints to ComfyUI's aiohttp app.

    Importing ``server`` pulls in ComfyUI's full runtime, so it is done here
    rather than at module import. ``WAXA_DISABLE_ROUTES=1`` lets the unit tests
    import this module without starting that machinery.
    """

    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED or os.environ.get("WAXA_DISABLE_ROUTES") == "1":
        return
    try:
        from server import PromptServer
    except Exception as error:  # noqa: BLE001 - only reached outside ComfyUI
        print(f"[waxa-tools] Civitai routes not registered: {error}")
        return
    instance = getattr(PromptServer, "instance", None)
    if instance is None:
        # Unit tests import the pack without creating the HTTP server.
        return
    routes = getattr(instance, "routes", None)
    if routes is None:
        return
    routes.get("/waxa/civitai/settings")(settings_get)
    routes.post("/waxa/civitai/settings")(settings_post)
    routes.post("/waxa/civitai/whoami")(whoami)
    routes.post("/waxa/civitai/publish")(publish)
    _ROUTES_REGISTERED = True


register_routes()


__all__ = ["register_routes"]
