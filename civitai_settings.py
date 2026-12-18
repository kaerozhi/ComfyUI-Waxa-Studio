"""Civitai publish: settings, credentials, proxy and shared error (A3 split)."""
from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import urlparse

try:
    from .waxa_version import VERSION as PLUGIN_VERSION
except ImportError:  # standalone / top-level import
    from waxa_version import VERSION as PLUGIN_VERSION  # type: ignore

DEFAULT_MCP_URL = "https://mcp.civitai.com/mcp"
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
USER_AGENT = f"ComfyUI-Waxa-Studio/{PLUGIN_VERSION}"


def _common():
    try:
        from . import waxa_common
    except ImportError:  # standalone top-level import
        import waxa_common  # type: ignore
    return waxa_common


class CivitaiError(RuntimeError):
    """An error that should be shown to the user verbatim."""

    def __init__(self, message: str, *, code: str = "civitai_error",
                 status: int = 502):
        super().__init__(message)
        self.code = code
        self.status = status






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
