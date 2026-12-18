"""Civitai publish: aiohttp handlers and route registration (A3 split)."""
from __future__ import annotations

import asyncio
import os
import re
import time
from typing import Any

import aiohttp
from aiohttp import web
from urllib.parse import urlparse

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



_ROUTES_REGISTERED = False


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
    return web.json_response(_q()._public_settings(),
                             headers={"Cache-Control": "no-store"})


async def settings_post(request: web.Request) -> web.Response:
    try:
        body = await _json_body(request)
        settings = _q()._read_settings()
        current_key = str(settings.get("api_key") or "").strip()
        clear_key = body.get("clear_key") is True
        supplied_key = (
            body["api_key"].strip()
            if isinstance(body.get("api_key"), str) and body["api_key"].strip()
            else ""
        )

        next_mcp_url = str(settings.get("mcp_url") or _q().DEFAULT_MCP_URL).strip() or _q().DEFAULT_MCP_URL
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
            if not (existing_proxy and incoming_proxy == _q()._mask_proxy(existing_proxy)):
                next_proxy = _q()._normalize_proxy(incoming_proxy)

        old_origin = str(settings.get("key_mcp_origin") or "") or _q()._url_origin(settings.get("mcp_url"))
        old_proxy = str(settings.get("key_proxy") or "") if current_key else _q()._proxy_key(settings.get("proxy"))
        new_origin = _q()._url_origin(next_mcp_url)
        new_proxy = _q()._proxy_key(next_proxy)
        if (
            current_key
            and not supplied_key
            and not clear_key
            and (new_origin != old_origin or new_proxy != old_proxy)
        ):
            raise CivitaiError(
                _q()._REBIND_MESSAGE,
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
            settings["publish_immediately"] = _q()._as_bool(
                body["publish_immediately"],
                default=bool(settings.get("publish_immediately", True)),
            )

        for key in ("embed_metadata", "embed_prompt", "embed_workflow"):
            if key in body:
                settings[key] = _q()._as_bool(
                    body[key], default=bool(settings.get(key, key != "embed_workflow"))
                )

        _q()._write_settings(settings)
        return web.json_response(_q()._public_settings(settings),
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
        settings = _q()._read_settings()
        proxy, proxy_supplied = _q()._request_proxy(settings, body)
        key = _q()._resolve_key(
            body.get("api_key"),
            proxy_override=proxy if proxy_supplied else _q()._UNSET,
        )
        if not key:
            return _json_error("还没有配置 Civitai API Key。",
                               code="missing_api_key", status=401)
        # 18s is deliberate: the UI shows a per-second countdown and a timeout
        # must not look like a frozen dialog. A healthy MCP call answers in 1-3s.
        started = time.monotonic()
        print(f"[waxa-tools] Civitai whoami: start (proxy={proxy or 'auto'})")
        try:
            result = await _q()._mcp_call(
                key, "whoami", {}, timeout=18, proxy=proxy, retry_timeout=True
            )
        except CivitaiError:
            print("[waxa-tools] Civitai whoami: failed after "
                  f"{time.monotonic() - started:.2f}s")
            raise
        print("[waxa-tools] Civitai whoami: ok after "
              f"{time.monotonic() - started:.2f}s")
        payload = _q()._tool_payload(result)
        user = payload.get("user") if isinstance(payload.get("user"), dict) else {}
        status = payload.get("status") if isinstance(payload.get("status"), dict) else {}
        return web.json_response(
            {
                "ok": True,
                "verified": True,
                "id": _q()._pick(payload.get("id"), user.get("id")),
                "username": _q()._pick(payload.get("username"), user.get("username")),
                "isOnboarded": _q()._pick(
                    payload.get("isOnboarded"),
                    payload.get("is_onboarded"),
                    status.get("isOnboarded"),
                    status.get("is_onboarded"),
                ),
                "isMuted": _q()._pick(
                    payload.get("isMuted"), payload.get("muted"),
                    status.get("isMuted"), status.get("muted"),
                ),
                "isModerator": _q()._pick(
                    payload.get("isModerator"), status.get("isModerator")
                ),
                "text": _q()._tool_text(result) if not payload else "",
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


async def publish(request: web.Request) -> web.Response:
    try:
        body = await _json_body(request)
        settings = _q()._read_settings()
        proxy, proxy_supplied = _q()._request_proxy(settings, body)
        key = _q()._resolve_key(
            body.get("api_key"),
            proxy_override=proxy if proxy_supplied else _q()._UNSET,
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
            _q()._prepare_publish_media, str(filename), str(subfolder), str(asset_type), body
        )
        title = str(body.get("title") or "").strip()
        if not title:
            title = os.path.splitext(str(filename))[0]
        title = title[:100]
        detail = str(body.get("detail") or "")[:20_000]
        tags = _q()._clean_tags(body.get("tags"))
        publish_now = _q()._as_bool(body.get("publish"), default=True)

        print(f"[waxa-tools] publish: {filename} "
              f"({content_type}), embedding={embedded or 'none'}")
        upload_started = time.monotonic()
        upload = _q()._tool_payload(await _q()._mcp_call(
            key,
            "upload_image",
            {
                "data": encoded_data,
                "contentType": content_type,
            },
            timeout=120,
            proxy=proxy,
        ))
        image_uuid = _q()._extract_uuid(upload)
        print("[waxa-tools] publish: upload ok after "
              f"{time.monotonic() - upload_started:.2f}s ({image_uuid})")
        uploaded_width = _q()._as_int(upload.get("width")) or width
        uploaded_height = _q()._as_int(upload.get("height")) or height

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
        version_id = _q()._as_int(body.get("model_version_id"))
        if version_id:
            arguments["modelVersionId"] = version_id
        collection_id = _q()._as_int(body.get("collection_id"))
        if collection_id:
            arguments["collectionId"] = collection_id

        post_result = await _q()._mcp_call(
            key, "create_post", arguments, timeout=300, proxy=proxy
        )
        post = _q()._tool_payload(post_result)
        post_id, post_url = _q()._extract_post(post)
        if not post_url:
            match = re.search(
                r"https?://(?:www\.)?civitai\.com/posts/(\d+)",
                _q()._tool_text(post_result),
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
                "message": _q()._tool_text(post_result),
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
