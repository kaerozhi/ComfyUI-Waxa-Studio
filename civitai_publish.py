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
from typing import Any, Callable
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
try:
    from .waxa_version import VERSION as PLUGIN_VERSION
except ImportError:  # standalone / top-level import
    from waxa_version import VERSION as PLUGIN_VERSION  # type: ignore

USER_AGENT = f"ComfyUI-Waxa-Studio/{PLUGIN_VERSION}"


def _common():
    try:
        from . import waxa_common
    except ImportError:  # standalone top-level import
        import waxa_common  # type: ignore
    return waxa_common

#: Shown in the publish dialog so a stale frontend/backend is obvious.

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

    base = _common().user_dir()
    return os.path.join(base, "default", "comfyui-waxa-tools")


def _settings_path() -> str:
    return os.path.join(_settings_dir(), "civitai.json")


def _url_origin(value: object) -> str:
    try:
        parsed = urlparse(str(value or "").strip())
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            return ""
        return f"{parsed.scheme.lower()}://{parsed.hostname.lower()}:{port}"
    except ValueError:
        return ""


def _proxy_key(value: object) -> str:
    text = str(value or "").strip().lower()
    if text in {"none", "direct", "off"}:
        return "none"
    return text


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
    if str(settings.get("api_key") or "").strip():
        if not settings.get("key_mcp_origin"):
            settings["key_mcp_origin"] = _url_origin(settings.get("mcp_url"))
        if "key_proxy" not in settings:
            settings["key_proxy"] = _proxy_key(settings.get("proxy"))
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


_UNSET = object()
_REBIND_MESSAGE = "修改 MCP 地址或代理后，需要重新输入 Civitai API Key（或先清除旧 Key）。"


def _resolve_key(explicit: str | None, *, proxy_override: object = _UNSET) -> str:
    """Resolve the key in the order the UI expects: typed > saved > env."""

    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    settings = _read_settings()
    saved = str(settings.get("api_key") or "").strip()
    if saved:
        if _url_origin(settings.get("mcp_url")) != str(settings.get("key_mcp_origin") or ""):
            raise CivitaiError(_REBIND_MESSAGE, code="credential_rebind_required", status=400)
        if proxy_override is not _UNSET and _proxy_key(proxy_override) != str(
            settings.get("key_proxy") or ""
        ):
            raise CivitaiError(_REBIND_MESSAGE, code="credential_rebind_required", status=400)
        return saved
    return os.environ.get("CIVITAI_API_KEY", "").strip()


def _request_proxy(settings: dict[str, Any], body: dict[str, Any]) -> tuple[str | None, bool]:
    """Return ``(proxy, explicitly_supplied)`` while accepting the masked UI value."""

    if not isinstance(body.get("proxy"), str):
        return None, False
    incoming = body["proxy"].strip()
    existing = str(settings.get("proxy") or "").strip()
    if existing and incoming == _mask_proxy(existing):
        incoming = existing
    return _normalize_proxy(incoming), True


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
            _common().log_exception("mcp_connect", error)
            describe = type(error).__name__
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
        raise CivitaiError("无法读取图片，格式或文件可能已损坏。",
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
# Lenient variant for tags already present in a prompt. Civitai's own
# parser only understands the canonical no-space form; anything this matches
# can be normalised to it before publishing.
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
        version_id = _as_int(entry.get("modelVersionId"))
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
            version_id = _as_int(civitai.get("id")) or _as_int(
                civitai.get("versionId")
            ) or _as_int(civitai.get("civitai_model_version_id"))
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
                version_id = _as_int(info.get("id"))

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
        current_key = str(settings.get("api_key") or "").strip()
        clear_key = body.get("clear_key") is True
        supplied_key = (
            body["api_key"].strip()
            if isinstance(body.get("api_key"), str) and body["api_key"].strip()
            else ""
        )

        next_mcp_url = str(settings.get("mcp_url") or DEFAULT_MCP_URL).strip() or DEFAULT_MCP_URL
        if isinstance(body.get("mcp_url"), str) and body["mcp_url"].strip():
            next_mcp_url = body["mcp_url"].strip()
            if not (next_mcp_url.startswith("https://") or next_mcp_url.startswith("http://")):
                raise CivitaiError("MCP 地址必须以 http:// 或 https:// 开头。",
                                   code="bad_request", status=400)
            host = (urlparse(next_mcp_url).hostname or "").lower()
            if host not in {"mcp.civitai.com", "127.0.0.1", "localhost", "::1"}:
                raise CivitaiError(
                    "MCP 地址只允许 mcp.civitai.com 或本机地址，"
                    "以免把 API Key 发给未知服务器。",
                    code="bad_request",
                    status=400,
                )

        next_proxy = str(settings.get("proxy") or "")
        if isinstance(body.get("proxy"), str):
            incoming_proxy = body["proxy"].strip()
            existing_proxy = str(settings.get("proxy") or "")
            if not (existing_proxy and incoming_proxy == _mask_proxy(existing_proxy)):
                next_proxy = _normalize_proxy(incoming_proxy)

        old_origin = str(settings.get("key_mcp_origin") or "") or _url_origin(settings.get("mcp_url"))
        old_proxy = str(settings.get("key_proxy") or "") if current_key else _proxy_key(settings.get("proxy"))
        new_origin = _url_origin(next_mcp_url)
        new_proxy = _proxy_key(next_proxy)
        if (
            current_key
            and not supplied_key
            and not clear_key
            and (new_origin != old_origin or new_proxy != old_proxy)
        ):
            raise CivitaiError(
                _REBIND_MESSAGE,
                code="credential_rebind_required",
                status=400,
            )

        settings["mcp_url"] = next_mcp_url
        settings["proxy"] = next_proxy
        if clear_key:
            settings["api_key"] = ""
            settings["key_mcp_origin"] = ""
            settings["key_proxy"] = ""
        elif supplied_key:
            settings["api_key"] = supplied_key
            settings["key_mcp_origin"] = new_origin
            settings["key_proxy"] = new_proxy
        elif current_key:
            settings["key_mcp_origin"] = old_origin
            settings["key_proxy"] = old_proxy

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
        _common().log_exception("save_settings", error)
        return _json_error("保存设置失败，请稍后重试。",
                           code="internal_error", status=500)


async def whoami(request: web.Request) -> web.Response:
    try:
        body = await _json_body(request)
        settings = _read_settings()
        proxy, proxy_supplied = _request_proxy(settings, body)
        key = _resolve_key(
            body.get("api_key"),
            proxy_override=proxy if proxy_supplied else _UNSET,
        )
        if not key:
            return _json_error("还没有配置 Civitai API Key。",
                               code="missing_api_key", status=401)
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
        _common().log_exception("whoami", error)
        return _json_error("连接测试失败，请稍后重试。",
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
        resource_lookup = (
            _make_resource_lookup() if flags.get("embed_metadata") else None
        )
        data, embedded, embed_notes = _embed_png_metadata(
            data, source_bytes, width, height, flags, resource_lookup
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
        settings = _read_settings()
        proxy, proxy_supplied = _request_proxy(settings, body)
        key = _resolve_key(
            body.get("api_key"),
            proxy_override=proxy if proxy_supplied else _UNSET,
        )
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
        _common().log_exception("publish", error)
        return _json_error("发布失败，请稍后重试。", code="internal_error", status=500)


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
