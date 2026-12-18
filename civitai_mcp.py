"""Civitai publish: MCP JSON-RPC / SSE transport (A3 split)."""
from __future__ import annotations

import asyncio
import codecs
import json
import re
import time
from typing import Any

import aiohttp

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



_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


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
        if len(text) > _q().MAX_RESPONSE_BYTES:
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
        if total > _q().MAX_RESPONSE_BYTES:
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
    env_proxy = _q()._env_proxy()
    if env_proxy:
        if not _q()._has_standard_proxy():
            # ALL_PROXY-only setups: hand the URL to aiohttp explicitly.
            return [
                (env_proxy, False, f"系统代理 {_q()._mask_proxy(env_proxy)}"),
                (None, False, "直连"),
            ]
        return [
            (None, True, f"系统代理 {_q()._mask_proxy(env_proxy)}"),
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
    settings = _q()._read_settings()
    url = str(settings.get("mcp_url") or _q().DEFAULT_MCP_URL).strip() or _q().DEFAULT_MCP_URL
    if isinstance(proxy, str):
        proxy_setting = proxy.strip()
    else:
        proxy_setting = str(settings.get("proxy") or "").strip()

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "User-Agent": _q().USER_AGENT,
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
