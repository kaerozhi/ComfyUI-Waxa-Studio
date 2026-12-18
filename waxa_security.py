"""Access protection for Waxa Studio.

The standalone server is commonly used from phones and other machines on the
same LAN.  This module keeps that workflow, but puts a small authentication
boundary in front of every Waxa route:

* a persistent, human-friendly security code for the first login;
* short-lived, one-time QR pairing links created from an authenticated device;
* revocable server-side browser sessions stored in HttpOnly cookies;
* Host, Origin/Fetch-Metadata and CSRF checks for cookie-authenticated writes;
* conservative response headers for HTML pages and locally served files.

There are deliberately no usernames or accounts.  A successful login creates a
device session with a user-editable label.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import socket
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import quote, urlencode, urlsplit

from aiohttp import web


COOKIE_NAME = "waxa_session"
CSRF_HEADER = "X-Waxa-CSRF"
STATE_KEY = web.AppKey("waxa_security", Any)
REQUEST_SESSION = web.RequestKey("waxa_session", Any)
REQUEST_SESSION_HASH = web.RequestKey("waxa_session_hash", str)
REQUEST_LOCAL = web.RequestKey("waxa_local", bool)
try:
    from .waxa_version import VERSION as PLUGIN_VERSION
except ImportError:  # standalone top-level import
    from waxa_version import VERSION as PLUGIN_VERSION  # type: ignore

#: Cookie/QR protocol revision (independent from the package version).
AUTH_VERSION = "1"
SESSION_TTL_SECONDS = 30 * 24 * 60 * 60
PAIR_TTL_SECONDS = 120
MAX_SESSIONS = 64
MAX_PAIR_TOKENS = 16
LOGIN_WINDOW_SECONDS = 5 * 60
LOGIN_MAX_FAILURES = 5
LOGIN_LOCK_SECONDS = 60
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_FORWARDED_HEADERS = (
    "X-Forwarded-For",
    "Forwarded",
    "X-Real-IP",
    "CF-Connecting-IP",
    "True-Client-IP",
)
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

_PUBLIC_AUTH_PATHS = {
    "/waxa/auth",
    "/waxa/auth/",
    "/waxa/auth/login",
    "/waxa/auth/logout",
    "/waxa/auth/pair",
    "/waxa/auth/status",
    "/waxa/static/waxa_auth_v081.css",
    "/waxa/static/waxa_auth_v081.js",
}

_UNSAFE_INLINE_TYPES = {
    "application/javascript",
    "application/x-javascript",
    "application/xhtml+xml",
    "application/xml",
    "image/svg+xml",
    "text/html",
    "text/javascript",
    "text/xml",
}

_PAGE_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "
    "connect-src 'self'; "
    "font-src 'self' data:; "
    "object-src 'none'; frame-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)

_PAGE_TEMPLATE = """<!doctype html>
<html lang="zh-CN" data-waxa-auth-client="1">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta name="waxa-version" content="__WAXA_VERSION__">
<title>Waxa Studio · 访问安全</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%230b7cf6'/%3E%3Cpath d='M16 6l8 3v7c0 5-3.3 8.2-8 10-4.7-1.8-8-5-8-10V9z' fill='none' stroke='white' stroke-width='2'/%3E%3Cpath d='M12.5 16l2.4 2.4 4.8-5' fill='none' stroke='white' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E">
<link rel="stylesheet" href="/waxa/static/waxa_auth_v081.css?v=__WAXA_VERSION__">
</head>
<body data-waxa-auth-page="__PAGE__">
<main id="waxa-auth-root" class="waxa-auth-shell" aria-live="polite"></main>
<noscript>需要启用 JavaScript 才能完成 Waxa Studio 访问认证。</noscript>
<script type="module" src="/waxa/static/waxa_auth_v081.js?v=__WAXA_VERSION__"></script>
</body>
</html>
"""


def _now() -> float:
    return time.time()


def _format_code(raw: str) -> str:
    value = "".join(ch for ch in str(raw or "").upper() if ch.isalnum())
    if len(value) == 8:
        return f"{value[:4]}-{value[4:]}"
    return value


def _new_code() -> str:
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
    return _format_code(raw)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _atomic_json_write(path: str, payload: dict[str, Any]) -> None:
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    temporary = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(temporary, "x", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(temporary, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    finally:
        try:
            if os.path.exists(temporary):
                os.remove(temporary)
        except OSError:
            pass


def _common():
    try:
        from . import waxa_common
    except ImportError:
        import waxa_common  # type: ignore
    return waxa_common


def _default_state_path() -> str:
    override = os.environ.get("WAXA_AUTH_STATE", "").strip()
    if override:
        return os.path.abspath(override)
    user_root = os.environ.get("WAXA_USER_DIR", "").strip()
    if not user_root:
        try:
            try:
                from . import waxa_common
            except ImportError:
                import waxa_common  # type: ignore

            user_root = waxa_common.user_dir()
        except Exception:  # noqa: BLE001
            user_root = os.path.join(os.path.expanduser("~"), "WaxaStudio", "user")
    return os.path.join(os.path.abspath(user_root), "waxa_studio_auth.json")


def _clean_label(value: Any, fallback: str = "浏览器") -> str:
    text = " ".join(str(value or "").split())
    return (text or fallback)[:48]


class AuthManager:
    """Persistent auth state with a process-local lock."""

    def __init__(self, path_func=_default_state_path) -> None:
        self._path_func = path_func
        self._lock = threading.RLock()
        self._state: dict[str, Any] | None = None
        self._loaded_path = ""
        self._failures: dict[str, dict[str, Any]] = {}

    def _load_locked(self) -> dict[str, Any]:
        path = self._path_func()
        if self._state is not None and self._loaded_path == path:
            return self._state
        state: dict[str, Any] | None = None
        try:
            with open(path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
            if isinstance(raw, dict):
                code = _format_code(raw.get("code") or "")
                if len(code) == 9:
                    state = {
                        "version": 1,
                        "code": code,
                        "sessions": raw.get("sessions") if isinstance(raw.get("sessions"), dict) else {},
                        "pair_tokens": raw.get("pair_tokens") if isinstance(raw.get("pair_tokens"), dict) else {},
                    }
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            pass
        created = state is None
        if state is None:
            state = {"version": 1, "code": _new_code(), "sessions": {}, "pair_tokens": {}}
        changed = self._prune_locked(state)
        self._state = state
        self._loaded_path = path
        if created or changed:
            _atomic_json_write(path, state)
        return state

    @staticmethod
    def _prune_locked(state: dict[str, Any]) -> bool:
        now = _now()
        changed = False
        sessions = state.setdefault("sessions", {})
        for key, item in list(sessions.items()):
            if not isinstance(item, dict) or float(item.get("expires_at") or 0) <= now:
                sessions.pop(key, None)
                changed = True
        pairs = state.setdefault("pair_tokens", {})
        for key, item in list(pairs.items()):
            if not isinstance(item, dict) or float(item.get("expires_at") or 0) <= now:
                pairs.pop(key, None)
                changed = True
        return changed

    def _save_locked(self) -> None:
        assert self._state is not None
        _atomic_json_write(self._loaded_path, self._state)

    def ensure_initialized(self) -> str:
        with self._lock:
            return str(self._load_locked()["code"])

    @property
    def code(self) -> str:
        return self.ensure_initialized()

    def verify_code(self, candidate: Any) -> bool:
        normalized = "".join(ch for ch in str(candidate or "").upper() if ch.isalnum())
        if len(normalized) != 8:
            return False
        with self._lock:
            expected = "".join(ch for ch in str(self._load_locked()["code"]).upper() if ch.isalnum())
        return secrets.compare_digest(normalized, expected)

    def check_login_allowed(self, client: str) -> int:
        now = _now()
        with self._lock:
            entry = self._failures.get(client)
            if not entry:
                return 0
            blocked = float(entry.get("blocked_until") or 0)
            if blocked > now:
                return max(1, int(blocked - now))
            failures = [stamp for stamp in entry.get("stamps", []) if now - float(stamp) < LOGIN_WINDOW_SECONDS]
            if failures:
                entry["stamps"] = failures
            else:
                self._failures.pop(client, None)
            return 0

    def record_login_failure(self, client: str) -> int:
        now = _now()
        with self._lock:
            entry = self._failures.setdefault(client, {"stamps": [], "blocked_until": 0})
            stamps = [
                float(stamp)
                for stamp in entry.get("stamps", [])
                if now - float(stamp) < LOGIN_WINDOW_SECONDS
            ]
            stamps.append(now)
            entry["stamps"] = stamps
            if len(stamps) >= LOGIN_MAX_FAILURES:
                entry["blocked_until"] = now + LOGIN_LOCK_SECONDS
                entry["stamps"] = []
                return LOGIN_LOCK_SECONDS
            return 0

    def record_login_success(self, client: str) -> None:
        with self._lock:
            self._failures.pop(client, None)

    def create_session(self, label: str = "浏览器", ip: str = "") -> tuple[str, dict[str, Any]]:
        token = secrets.token_urlsafe(32)
        digest = _token_hash(token)
        now = _now()
        with self._lock:
            state = self._load_locked()
            self._prune_locked(state)
            item = {
                "label": _clean_label(label),
                "ip": str(ip or "")[:80],
                "created_at": now,
                "last_seen": now,
                "expires_at": now + SESSION_TTL_SECONDS,
            }
            state["sessions"][digest] = item
            if len(state["sessions"]) > MAX_SESSIONS:
                oldest = sorted(
                    state["sessions"].items(),
                    key=lambda pair: float(pair[1].get("last_seen") or 0),
                )
                for key, _ in oldest[: len(state["sessions"]) - MAX_SESSIONS]:
                    state["sessions"].pop(key, None)
            self._save_locked()
            return token, self._public_session(digest, item)

    @staticmethod
    def _public_session(digest: str, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": digest[:12],
            "label": str(item.get("label") or "浏览器"),
            "ip": str(item.get("ip") or ""),
            "created_at": float(item.get("created_at") or 0),
            "last_seen": float(item.get("last_seen") or 0),
            "expires_at": float(item.get("expires_at") or 0),
        }

    def validate_session(self, token: str | None) -> dict[str, Any] | None:
        if not token or len(token) > 256:
            return None
        digest = _token_hash(token)
        now = _now()
        with self._lock:
            state = self._load_locked()
            item = state["sessions"].get(digest)
            if not isinstance(item, dict):
                return None
            if float(item.get("expires_at") or 0) <= now:
                state["sessions"].pop(digest, None)
                self._save_locked()
                return None
            if now - float(item.get("last_seen") or 0) > 300:
                item["last_seen"] = now
                item["expires_at"] = now + SESSION_TTL_SECONDS
                self._save_locked()
            out = self._public_session(digest, item)
            out["token_hash"] = digest
            return out

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            state = self._load_locked()
            if self._prune_locked(state):
                self._save_locked()
            items = [self._public_session(key, item) for key, item in state["sessions"].items()]
        return sorted(items, key=lambda item: item["created_at"], reverse=True)

    def revoke_session_id(self, short_id: str) -> dict[str, Any] | None:
        prefix = str(short_id or "").strip().lower()
        if len(prefix) < 8:
            return None
        with self._lock:
            state = self._load_locked()
            for digest in list(state["sessions"]):
                if digest.startswith(prefix):
                    item = state["sessions"].pop(digest)
                    self._save_locked()
                    out = self._public_session(digest, item)
                    out["id"] = digest[:12]
                    return out
        return None

    def revoke_current(self, token: str | None) -> None:
        if not token:
            return
        digest = _token_hash(token)
        with self._lock:
            state = self._load_locked()
            if state["sessions"].pop(digest, None) is not None:
                self._save_locked()

    def revoke_others(self, current_hash: str) -> int:
        with self._lock:
            state = self._load_locked()
            keep = string_hash(current_hash)
            before = len(state["sessions"])
            state["sessions"] = {
                key: value for key, value in state["sessions"].items() if key == keep
            }
            removed = before - len(state["sessions"])
            if removed:
                self._save_locked()
            return removed

    def regenerate_code(self, keep_hash: str = "") -> str:
        with self._lock:
            state = self._load_locked()
            code = _new_code()
            state["code"] = code
            keep = string_hash(keep_hash)
            state["sessions"] = {
                key: value for key, value in state["sessions"].items() if key == keep
            }
            state["pair_tokens"] = {}
            self._save_locked()
            return code

    def create_pair_token(self) -> str:
        token = secrets.token_urlsafe(32)
        digest = _token_hash(token)
        now = _now()
        with self._lock:
            state = self._load_locked()
            self._prune_locked(state)
            tokens = state["pair_tokens"]
            tokens[digest] = {"created_at": now, "expires_at": now + PAIR_TTL_SECONDS}
            if len(tokens) > MAX_PAIR_TOKENS:
                oldest = sorted(tokens.items(), key=lambda pair: float(pair[1].get("created_at") or 0))
                for key, _ in oldest[: len(tokens) - MAX_PAIR_TOKENS]:
                    tokens.pop(key, None)
            self._save_locked()
        return token

    def consume_pair_token(self, token: str | None) -> bool:
        if not token or len(token) > 256:
            return False
        digest = _token_hash(token)
        with self._lock:
            state = self._load_locked()
            item = state["pair_tokens"].pop(digest, None)
            if not isinstance(item, dict):
                return False
            valid = float(item.get("expires_at") or 0) > _now()
            self._save_locked()
            return valid


def string_hash(value: str) -> str:
    """Keep only a valid stored session hash when callers pass one through."""

    text = str(value or "").strip().lower()
    return text if re.fullmatch(r"[0-9a-f]{64}", text) else ""


class WaxaSecurity:
    """aiohttp middleware and route set for code / QR authentication."""

    def __init__(
        self,
        *,
        protected_prefixes: Iterable[str] = ("/waxa",),
        media_prefixes: Iterable[str] = ("/waxa/media", "/view", "/api/view", "/api/assets"),
        manager: AuthManager | None = None,
    ) -> None:
        self.protected_prefixes = tuple(protected_prefixes)
        self.media_prefixes = tuple(media_prefixes)
        self.manager = manager or AuthManager()

    def bind(self, app: web.Application) -> None:
        app[STATE_KEY] = self

    @staticmethod
    def _manager(request: web.Request) -> AuthManager:
        security = request.app.get(STATE_KEY)
        if isinstance(security, WaxaSecurity):
            return security.manager
        return _GLOBAL_SECURITY.manager

    def _is_protected(self, path: str) -> bool:
        for prefix in self.protected_prefixes:
            if path == prefix or path.startswith(prefix + "/"):
                return True
        return False

    def _is_media(self, path: str) -> bool:
        for prefix in self.media_prefixes:
            if path == prefix or path.startswith(prefix + "/"):
                return True
        return False

    @staticmethod
    def _request_host_parts(request: web.Request) -> tuple[str, int | None]:
        raw = (request.headers.get("Host") or "").strip()
        if not raw or any(ch in raw for ch in "\r\n\t /\\@"):
            return "", None
        try:
            parsed = urlsplit("//" + raw)
            hostname = parsed.hostname or ""
            port = parsed.port
        except ValueError:
            return "", None
        return hostname.lower().rstrip("."), port

    @classmethod
    def _request_hostname(cls, request: web.Request) -> str:
        return cls._request_host_parts(request)[0]

    @staticmethod
    def _allowed_hostname(hostname: str) -> bool:
        if not hostname:
            return False
        try:
            ipaddress.ip_address(hostname)
            return True
        except ValueError:
            pass
        extras = {
            item.strip().lower().rstrip(".")
            for item in os.environ.get("WAXA_ALLOWED_HOSTS", "").split(",")
            if item.strip()
        }
        if hostname in extras:
            return True
        if hostname == "localhost" or hostname.endswith(
            (".localhost", ".local", ".lan", ".home.arpa", ".ts.net")
        ):
            return True
        # Single-label names such as a Windows computer name cannot be used for
        # public DNS rebinding and are useful on small LANs without mDNS.
        return "." not in hostname and bool(_HOST_RE.fullmatch(hostname))

    @classmethod
    def _is_local_request(cls, request: web.Request) -> bool:
        """True for a browser/app running on the same computer as the server.

        Loopback is the common case; a browser on this machine may also open
        the machine's LAN address.  Forwarding headers always opt out so a
        local reverse proxy cannot accidentally expose remote clients.
        """

        flag = (os.environ.get("WAXA_LOCAL_BYPASS") or "1").strip().lower()
        if flag in {"0", "false", "no", "off"}:
            return False
        for name in _FORWARDED_HEADERS:
            if (request.headers.get(name) or "").strip():
                return False
        hostname, _port = cls._request_host_parts(request)
        if not _is_local_hostname(hostname):
            return False
        return _is_local_ip(request.remote or "")

    def _host_and_csrf_ok(self, request: web.Request) -> tuple[str, bool]:
        hostname, host_port = self._request_host_parts(request)
        if not self._allowed_hostname(hostname):
            return "invalid_host", False
        if request.method.upper() in SAFE_METHODS:
            return "", True
        marker = (request.headers.get(CSRF_HEADER) or "").strip()
        if marker == "1":
            return "", True
        origin = (request.headers.get("Origin") or "").strip()
        fetch_site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if origin:
            try:
                parsed = urlsplit(origin)
                origin_ok = (
                    parsed.scheme in {"http", "https"}
                    and (parsed.hostname or "").lower().rstrip(".") == hostname
                    and parsed.port == host_port
                )
            except ValueError:
                origin_ok = False
            if not origin_ok or fetch_site in {"cross-site", "same-site"}:
                return "csrf_failed", False
            return "", True
        if fetch_site == "same-origin":
            return "", True
        return "csrf_failed", False

    @staticmethod
    def _wants_html(request: web.Request, path: str) -> bool:
        if request.method not in {"GET", "HEAD"}:
            return False
        accept = (request.headers.get("Accept") or "").lower()
        if "text/html" not in accept:
            return False
        if path.startswith(("/waxa/static/", "/waxa/media/", "/api/", "/view")):
            return False
        return path == "/waxa" or path.startswith("/waxa/")

    @staticmethod
    def _safe_next(value: Any) -> str:
        candidate = str(value or "").strip()
        if not candidate:
            return "/waxa"
        parsed = urlsplit(candidate)
        if parsed.scheme or parsed.netloc or not parsed.path.startswith("/waxa"):
            return "/waxa"
        if "\\" in candidate or any(ord(ch) < 32 for ch in candidate):
            return "/waxa"
        return candidate

    def _apply_headers(self, request: web.Request, response: web.StreamResponse) -> None:
        path = request.path
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("Referrer-Policy", "no-referrer")
        headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if self._is_protected(path):
            headers.setdefault("X-Frame-Options", "DENY")
        if (
            self._is_protected(path)
            and (response.content_type == "text/html" or str(headers.get("Content-Type", "")).lower().startswith("text/html"))
        ):
            headers.setdefault("Content-Security-Policy", _PAGE_CSP)
        if self._is_media(path):
            content_type = str(headers.get("Content-Type", "")).split(";", 1)[0].strip().lower()
            if not content_type or content_type == "application/octet-stream":
                file_path = getattr(response, "_path", None)
                if file_path:
                    content_type = str(mimetypes.guess_type(str(file_path))[0] or "").lower()
            if content_type.startswith("text/") or content_type in _UNSAFE_INLINE_TYPES:
                headers["Content-Disposition"] = "attachment"
                headers["Content-Security-Policy"] = "sandbox; default-src 'none'; frame-ancestors 'none'"
                headers["Cache-Control"] = "no-store"

    @web.middleware
    async def middleware(self, request: web.Request, handler: Callable) -> web.StreamResponse:
        path = request.path
        if not self._is_protected(path):
            response = await handler(request)
            self._apply_headers(request, response)
            return response

        host_error, csrf_ok = self._host_and_csrf_ok(request)
        if host_error == "invalid_host":
            return self._json_error("invalid_host", "请求地址不在允许的本机 / 局域网主机范围内。", status=403)
        public = path in _PUBLIC_AUTH_PATHS
        if not csrf_ok and (not public or request.method.upper() not in SAFE_METHODS):
            return self._json_error("csrf_failed", "请求来源校验失败，请刷新页面后重试。", status=403)

        request[REQUEST_SESSION] = None
        request[REQUEST_SESSION_HASH] = ""
        request[REQUEST_LOCAL] = self._is_local_request(request)
        if not public:
            if not request[REQUEST_LOCAL]:
                token = request.cookies.get(COOKIE_NAME)
                session = self._manager(request).validate_session(token)
                if session is None:
                    if self._wants_html(request, path):
                        next_url = request.rel_url.raw_path_qs
                        query = urlencode({"next": next_url})
                        raise web.HTTPFound(
                            f"/waxa/auth?{query}",
                            headers={"Cache-Control": "no-store"},
                        )
                    return self._json_error(
                        "auth_required",
                        "需要先验证 Waxa 安全认证码，或从已登录设备扫码。",
                        status=401,
                        extra={"auth_url": "/waxa/auth"},
                    )
                request[REQUEST_SESSION] = {
                    key: value for key, value in session.items() if key != "token_hash"
                }
                request[REQUEST_SESSION_HASH] = session["token_hash"]

        try:
            response = await handler(request)
        except web.HTTPException as exc:
            self._apply_headers(request, exc)
            raise
        self._apply_headers(request, response)
        return response

    @staticmethod
    def _json_error(
        code: str,
        message: str,
        *,
        status: int = 400,
        extra: dict[str, Any] | None = None,
    ) -> web.Response:
        return web.json_response(
            {"error": code, "code": code, "message": message, **(extra or {})},
            status=status,
            headers={"Cache-Control": "no-store"},
        )

    @staticmethod
    def _set_session_cookie(response: web.Response, request: web.Request, token: str) -> None:
        response.set_cookie(
            COOKIE_NAME,
            token,
            max_age=SESSION_TTL_SECONDS,
            path="/",
            httponly=True,
            secure=request.secure,
            samesite="Strict",
        )

    @staticmethod
    def _clear_session_cookie(response: web.Response) -> None:
        response.del_cookie(COOKIE_NAME, path="/")

    async def _read_json(self, request: web.Request) -> dict[str, Any] | None:
        try:
            payload = await request.json()
        except Exception:  # noqa: BLE001
            return None
        return payload if isinstance(payload, dict) else None

    @staticmethod
    def _page_html(page: str) -> str:
        try:
            from . import waxa_version
        except ImportError:  # standalone top-level import
            import waxa_version  # type: ignore

        return waxa_version.render_page(_PAGE_TEMPLATE).replace("__PAGE__", page)

    async def page_login(self, request: web.Request) -> web.Response:
        next_url = self._safe_next(request.query.get("next"))
        token = request.cookies.get(COOKIE_NAME)
        if self._is_local_request(request) or self._manager(request).validate_session(token) is not None:
            raise web.HTTPFound(next_url, headers={"Cache-Control": "no-store"})
        return web.Response(
            text=self._page_html("login"),
            content_type="text/html",
            charset="utf-8",
            headers={"Cache-Control": "no-store"},
        )

    async def page_pair(self, request: web.Request) -> web.Response:
        return web.Response(
            text=self._page_html("pair"),
            content_type="text/html",
            charset="utf-8",
            headers={"Cache-Control": "no-store"},
        )

    async def redirect_security(self, _request: web.Request) -> web.Response:
        raise web.HTTPFound("/waxa/settings?tab=security", headers={"Cache-Control": "no-store"})

    async def login(self, request: web.Request) -> web.Response:
        payload = await self._read_json(request)
        if payload is None:
            return self._json_error("invalid_json", "请提交合法的登录信息。")
        manager = self._manager(request)
        client = request.remote or "unknown"
        retry_after = manager.check_login_allowed(client)
        if retry_after:
            return self._json_error(
                "rate_limited",
                f"尝试次数过多，请在 {retry_after} 秒后重试。",
                status=429,
                extra={"retry_after": retry_after},
            )
        if not manager.verify_code(payload.get("code")):
            lock = manager.record_login_failure(client)
            extra = {"retry_after": lock} if lock else None
            return self._json_error("invalid_code", "安全认证码不正确。", status=401, extra=extra)
        manager.record_login_success(client)
        token, session = manager.create_session(
            label=_clean_label(payload.get("label"), "安全码登录"),
            ip=client,
        )
        response = web.json_response(
            {
                "ok": True,
                "session": session,
                "next": self._safe_next(payload.get("next")),
            },
            headers={"Cache-Control": "no-store"},
        )
        self._set_session_cookie(response, request, token)
        return response

    async def pair(self, request: web.Request) -> web.Response:
        payload = await self._read_json(request)
        if payload is None:
            return self._json_error("invalid_json", "扫码配对信息不完整。")
        manager = self._manager(request)
        if not manager.consume_pair_token(str(payload.get("token") or "")):
            return self._json_error(
                "qr_expired",
                "二维码已过期或已使用，请在已登录设备上重新生成。",
                status=410,
            )
        token, session = manager.create_session(
            label=_clean_label(payload.get("label"), "扫码设备"),
            ip=request.remote or "",
        )
        response = web.json_response(
            {"ok": True, "session": session, "next": "/waxa"},
            headers={"Cache-Control": "no-store"},
        )
        self._set_session_cookie(response, request, token)
        return response

    async def logout(self, request: web.Request) -> web.Response:
        self._manager(request).revoke_current(request.cookies.get(COOKIE_NAME))
        response = web.json_response({"ok": True}, headers={"Cache-Control": "no-store"})
        self._clear_session_cookie(response)
        return response

    async def status(self, request: web.Request) -> web.Response:
        local = self._is_local_request(request)
        session = self._manager(request).validate_session(request.cookies.get(COOKIE_NAME))
        payload: dict[str, Any] = {"authenticated": local or session is not None, "local": local}
        if session is not None:
            payload["session"] = {key: value for key, value in session.items() if key != "token_hash"}
        return web.json_response(payload, headers={"Cache-Control": "no-store"})

    async def code_get(self, request: web.Request) -> web.Response:
        return web.json_response(
            {"code": self._manager(request).code},
            headers={"Cache-Control": "no-store"},
        )

    async def code_regenerate(self, request: web.Request) -> web.Response:
        code = self._manager(request).regenerate_code(str(request.get(REQUEST_SESSION_HASH) or ""))
        return web.json_response({"ok": True, "code": code}, headers={"Cache-Control": "no-store"})

    @staticmethod
    def _pair_base_url(request: web.Request) -> str:
        override = (os.environ.get("WAXA_PAIR_BASE_URL") or "").strip().rstrip("/")
        if override:
            parsed_override = urlsplit(override)
            if parsed_override.scheme in {"http", "https"} and parsed_override.netloc:
                return f"{parsed_override.scheme}://{parsed_override.netloc}"
        host_header = (request.headers.get("Host") or "").strip()
        parsed = urlsplit("//" + host_header)
        hostname = (parsed.hostname or "").lower()
        port = parsed.port
        try:
            loopback = ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            loopback = hostname == "localhost"
        if loopback or hostname in {"", "0.0.0.0", "::"}:
            lan_ip = _detect_lan_ip()
            if lan_ip:
                hostname = lan_ip
        if ":" in hostname and not hostname.startswith("["):
            hostname = f"[{hostname}]"
        scheme = "https" if request.secure else "http"
        netloc = f"{hostname}:{port}" if port else hostname
        return f"{scheme}://{netloc}"

    async def qr_create(self, request: web.Request) -> web.Response:
        manager = self._manager(request)
        token = manager.create_pair_token()
        url = f"{self._pair_base_url(request)}/waxa/auth/pair?{urlencode({'token': token})}"
        try:
            svg = render_qr_svg(url)
        except Exception as error:  # noqa: BLE001
            _common().log_exception("qr_create", error)
            return self._json_error(
                "qr_unavailable",
                "当前环境无法生成二维码，请继续使用安全认证码登录。",
                status=503,
            )
        return web.json_response(
            {"ok": True, "url": url, "svg": svg, "expires_in": PAIR_TTL_SECONDS},
            headers={"Cache-Control": "no-store"},
        )

    async def sessions_get(self, request: web.Request) -> web.Response:
        current_id = str((request.get(REQUEST_SESSION) or {}).get("id") or "")
        items = self._manager(request).list_sessions()
        for item in items:
            item["current"] = item["id"] == current_id
        return web.json_response(
            {"sessions": items, "local": bool(request.get(REQUEST_LOCAL))},
            headers={"Cache-Control": "no-store"},
        )

    async def session_revoke(self, request: web.Request) -> web.Response:
        payload = await self._read_json(request)
        if payload is None:
            return self._json_error("invalid_json", "请求内容无效。")
        current_id = str((request.get(REQUEST_SESSION) or {}).get("id") or "")
        revoked = self._manager(request).revoke_session_id(str(payload.get("id") or ""))
        if revoked is None:
            return self._json_error("not_found", "没有找到该设备。", status=404)
        response = web.json_response(
            {"ok": True, "revoked": revoked["id"], "current": revoked["id"] == current_id},
            headers={"Cache-Control": "no-store"},
        )
        if revoked["id"] == current_id:
            self._clear_session_cookie(response)
        return response

    async def sessions_revoke_others(self, request: web.Request) -> web.Response:
        removed = self._manager(request).revoke_others(
            str(request.get(REQUEST_SESSION_HASH) or "")
        )
        return web.json_response({"ok": True, "removed": removed}, headers={"Cache-Control": "no-store"})

    async def redirect_home(self, _request: web.Request) -> web.Response:
        raise web.HTTPFound("/waxa", headers={"Cache-Control": "no-store"})

    def register_routes(self, router: Any, *, standalone: bool = False) -> None:
        routes = [
            ("GET", "/waxa/", self.redirect_home),
            ("GET", "/waxa/home", self.redirect_home),
            ("GET", "/waxa/auth", self.page_login),
            ("GET", "/waxa/auth/", self.page_login),
            ("GET", "/waxa/auth/pair", self.page_pair),
            ("POST", "/waxa/auth/login", self.login),
            ("POST", "/waxa/auth/pair", self.pair),
            ("POST", "/waxa/auth/logout", self.logout),
            ("GET", "/waxa/auth/status", self.status),
            ("GET", "/waxa/auth/code", self.code_get),
            ("POST", "/waxa/auth/code/regenerate", self.code_regenerate),
            ("POST", "/waxa/auth/qr", self.qr_create),
            ("GET", "/waxa/auth/sessions", self.sessions_get),
            ("POST", "/waxa/auth/sessions/revoke", self.session_revoke),
            ("POST", "/waxa/auth/sessions/revoke-others", self.sessions_revoke_others),
            ("GET", "/waxa/security", self.redirect_security),
            ("GET", "/waxa/security/", self.redirect_security),
        ]
        for method, path, handler in routes:
            if standalone:
                getattr(router, f"add_{method.lower()}")(path, handler)
            else:
                getattr(router, method.lower())(path)(handler)


def _lan_ip_rank(address: str) -> int:
    """Rank a local IPv4 for phone pairing; lower is better, 99 means unusable."""

    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        return 99
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        return 99
    # 198.18.0.0/15 is commonly used by proxy TUN adapters (Clash/Surge fake-IP)
    # and is not reachable from a phone on the LAN.
    if ip in ipaddress.IPv4Network("198.18.0.0/15"):
        return 99
    if ip in ipaddress.IPv4Network("192.168.0.0/16"):
        return 0
    if ip in ipaddress.IPv4Network("10.0.0.0/8"):
        return 1
    if ip in ipaddress.IPv4Network("172.16.0.0/12"):
        return 2
    if ip in ipaddress.IPv4Network("100.64.0.0/10"):
        return 5  # Tailscale / CGNAT: valid only when the phone uses Tailscale too
    if ip.is_private:
        return 3
    return 8


_LOCAL_IPS_TTL_SECONDS = 30.0
_local_ips_lock = threading.Lock()
_local_ips_cache: tuple[float, frozenset[str]] = (0.0, frozenset())


def _normalize_ip(value: str) -> str:
    raw = str(value or "").strip()
    if "%" in raw:
        raw = raw.split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return ""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return str(ip)


def _local_machine_ips() -> frozenset[str]:
    """Addresses assigned to this computer, cached briefly for request checks."""

    global _local_ips_cache
    now = time.monotonic()
    with _local_ips_lock:
        expires, cached = _local_ips_cache
        if now < expires:
            return cached
    found: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            raw = _normalize_ip(str(info[4][0]))
            if raw:
                found.add(raw)
    except OSError:
        pass
    detected = _normalize_ip(_detect_lan_ip())
    if detected:
        found.add(detected)
    cached = frozenset(found)
    with _local_ips_lock:
        _local_ips_cache = (now + _LOCAL_IPS_TTL_SECONDS, cached)
    return cached


def _is_local_ip(value: str) -> bool:
    raw = _normalize_ip(value)
    if not raw:
        return False
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    return raw in _local_machine_ips()


def _is_local_hostname(hostname: str) -> bool:
    name = (hostname or "").strip().lower().rstrip(".")
    if not name:
        return False
    if name == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        ip = None
    if ip is not None:
        return _is_local_ip(str(ip))
    try:
        machine = socket.gethostname().strip().lower().rstrip(".")
    except OSError:
        machine = ""
    return bool(machine and name in {machine, f"{machine}.local"})


def _detect_lan_ip() -> str:
    candidates: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            address = str(info[4][0])
            if address not in candidates:
                candidates.append(address)
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            address = str(sock.getsockname()[0])
            if address and address not in candidates:
                candidates.append(address)
    except OSError:
        pass
    ranked = sorted(
        (_lan_ip_rank(address), index, address)
        for index, address in enumerate(candidates)
    )
    for rank, _index, address in ranked:
        if rank < 99:
            return address
    return ""


def render_qr_matrix(text: str) -> Any:
    """Return a uint8 QR matrix (OpenCV is already part of ComfyUI)."""

    import cv2  # type: ignore

    encoder = cv2.QRCodeEncoder_create()
    return encoder.encode(str(text))


def render_qr_svg(text: str) -> str:
    matrix = render_qr_matrix(text)
    size = int(matrix.shape[0])
    border = 4
    cells: list[str] = []
    for y in range(size):
        for x in range(size):
            if int(matrix[y, x]) < 128:
                cells.append(f'<rect x="{x + border}" y="{y + border}" width="1" height="1"/>')
    total = size + border * 2
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        'shape-rendering="crispEdges">'
        f'<rect width="{total}" height="{total}" fill="#fff"/>'
        f'<g fill="#000">{"".join(cells)}</g></svg>'
    )


def qr_data_url(svg: str) -> str:
    encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return "data:image/svg+xml;base64," + encoded


def _manifest_signature(head: bytes) -> tuple[str, str, set[str]] | None:
    if len(head) < 12:
        return None
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", "image/png", {".png"}
    if head.startswith(b"\xff\xd8\xff"):
        return "image", "image/jpeg", {".jpg", ".jpeg"}
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image", "image/gif", {".gif"}
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image", "image/webp", {".webp"}
    if head.startswith(b"BM"):
        return "image", "image/bmp", {".bmp"}
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "audio", "audio/wav", {".wav"}
    if head.startswith(b"RIFF") and head[8:12] == b"AVI ":
        return "video", "video/x-msvideo", {".avi"}
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in {b"M4A ", b"M4B ", b"M4P "}:
            return "audio", "audio/mp4", {".m4a"}
        if brand == b"qt  ":
            return "video", "video/quicktime", {".mov"}
        return "video", "video/mp4", {".mp4", ".m4v"}
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "video", "video/webm", {".webm", ".mkv"}
    if head.startswith(b"fLaC"):
        return "audio", "audio/flac", {".flac"}
    if head.startswith(b"OggS"):
        return "audio", "audio/ogg", {".ogg", ".oga"}
    if head.startswith(b"ID3") or (
        len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0
    ):
        return "audio", "audio/mpeg", {".mp3"}
    return None


def detect_media_file(head: bytes) -> tuple[str, str, set[str]] | None:
    """Identify an allowed uploaded media signature.

    Returns ``(kind, mime, allowed_extensions)`` or ``None``.  HTML, SVG and
    scripts intentionally have no entry, so they cannot be stored as studio
    attachments through the upload route.
    """

    if len(head) < 4:
        return None
    # WAV / AVI / WebP have a 12-byte RIFF header; pad nothing here because the
    # caller always passes at least the first 64 bytes of a non-empty file.
    result = _manifest_signature(head)
    if result is not None:
        return result
    if head.startswith(b"\xff\xf1") or head.startswith(b"\xff\xf9"):
        return "audio", "audio/aac", {".aac"}
    return None


def filename_matches_media(filename: str, media: tuple[str, str, set[str]]) -> bool:
    ext = os.path.splitext(os.path.basename(filename))[1].lower()
    return bool(ext) and ext in media[2]


_GLOBAL_SECURITY = WaxaSecurity()


def install_comfyui_security() -> WaxaSecurity | None:
    """Install the middleware and routes on ComfyUI's PromptServer.

    Custom nodes are imported before ComfyUI freezes/starts its application, so
    appending a middleware here is safe.  If the app is already frozen we do not
    touch its middleware list; the caller logs that fact instead of pretending
    the routes are protected.
    """

    if os.environ.get("WAXA_DISABLE_ROUTES") == "1":
        return None
    try:
        from server import PromptServer
    except Exception:  # noqa: BLE001
        return None
    instance = getattr(PromptServer, "instance", None)
    app = getattr(instance, "app", None) if instance else None
    routes = getattr(instance, "routes", None) if instance else None
    if app is None or routes is None:
        return None
    existing = app.get(STATE_KEY)
    if isinstance(existing, WaxaSecurity):
        return existing
    if getattr(app, "frozen", False):
        print("[waxa-tools] access security middleware could not be installed: app is already frozen")
        return None
    security = WaxaSecurity(
        # ComfyUI mirrors every PromptServer route under /api, so /api/waxa must
        # be guarded too or a LAN client could bypass the /waxa middleware.
        protected_prefixes=("/waxa", "/api/waxa"),
        media_prefixes=("/waxa/media", "/api/waxa/media", "/view", "/api/view", "/api/assets"),
    )
    security.bind(app)
    app.middlewares.append(security.middleware)
    security.register_routes(routes, standalone=False)
    globals()["_GLOBAL_SECURITY"] = security
    code = security.manager.ensure_initialized()
    print(f"[waxa-tools] access code: {code}")
    return security


def security_for(request: web.Request) -> WaxaSecurity:
    security = request.app.get(STATE_KEY)
    if isinstance(security, WaxaSecurity):
        return security
    return _GLOBAL_SECURITY
