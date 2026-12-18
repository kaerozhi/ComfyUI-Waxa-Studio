"""Optional publish targets: Civitai on/off and uploads to a local PicList.

Not everybody wants publish buttons in an asset browser, so both targets are
gated by a settings file the UI can flip:

    user/default/comfyui-waxa-tools/publish_targets.json

PicList (and PicGo before it) ships an HTTP upload API on ``127.0.0.1:36677``.
The browser cannot call it directly: it is a different origin and the service
sends no CORS headers. Everything here therefore runs server side -- the page
sends asset ids, Python resolves them to real paths and posts the list to
PicList, which uploads the files it already has on disk.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import aiohttp
from aiohttp import web


def _common():
    try:
        from . import waxa_common
    except ImportError:  # standalone top-level import
        import waxa_common  # type: ignore
    return waxa_common

DEFAULT_PICLIST_URL = "http://127.0.0.1:36677"
SETTINGS_FILENAME = "publish_targets.json"
_ROUTES_REGISTERED = False


# ------------------------------------------------------------------- settings


def _settings_dir() -> str:
    if os.environ.get("WAXA_USER_DIR"):
        return os.path.join(
            os.path.abspath(os.environ["WAXA_USER_DIR"]), "default", "comfyui-waxa-tools"
        )
    import folder_paths

    return os.path.join(
        folder_paths.get_user_directory(), "default", "comfyui-waxa-tools"
    )


def _settings_path() -> str:
    return os.path.join(_settings_dir(), SETTINGS_FILENAME)


def _url_origin(value: object) -> str:
    try:
        parsed = urlparse(str(value or "").strip())
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            return ""
        return f"{parsed.scheme.lower()}://{parsed.hostname.lower()}:{port}"
    except ValueError:
        return ""


def _default_settings() -> dict[str, Any]:
    return {
        # Folders the browser pretends do not exist. Lora preview dumps and
        # scratch folders are the usual reason; they stay on disk untouched.
        "general": {
            "hidden_folders": [],
            "output_only": False,
            "hide_archived": True,
        },
        # Civitai stays on: it existed before this switch did, and hiding it from
        # existing users would look like a regression.
        "civitai": {"enabled": True},
        "piclist": {
            "enabled": False,
            "url": DEFAULT_PICLIST_URL,
            "key": "",
            "picbed": "",
            "config_name": "",
        },
    }


def _clean_folder(value: Any) -> str:
    text = str(value or "").strip().replace("\\", "/").strip("/")
    return text


def _read_settings() -> dict[str, Any]:
    settings = _default_settings()
    try:
        with open(_settings_path(), "r", encoding="utf-8") as handle:
            saved = json.load(handle)
    except FileNotFoundError:
        return settings
    except (OSError, ValueError) as error:
        print(f"[waxa-tools] could not read publish settings: {error}")
        return settings
    if not isinstance(saved, dict):
        return settings

    general = saved.get("general")
    if isinstance(general, dict):
        folders = general.get("hidden_folders")
        if isinstance(folders, list):
            cleaned = []
            for value in folders:
                folder = _clean_folder(value)
                if folder and folder not in cleaned:
                    cleaned.append(folder)
            settings["general"]["hidden_folders"] = cleaned
        if "output_only" in general:
            settings["general"]["output_only"] = bool(general["output_only"])
        if "hide_archived" in general:
            settings["general"]["hide_archived"] = bool(general["hide_archived"])

    for section in ("civitai", "piclist"):
        value = saved.get(section)
        if isinstance(value, dict):
            settings[section].update(value)
    piclist = settings["piclist"]
    if str(piclist.get("key") or "").strip() and not piclist.get("key_origin"):
        # Legacy settings had no explicit binding.  Treat the URL already on
        # disk as the key's origin; later origin changes then require re-entry.
        piclist["key_origin"] = _url_origin(piclist.get("url"))
    return settings


def hidden_folders() -> list[str]:
    """Relative folders ("samples", ".Example/sub") the browser should skip."""
    return list(_read_settings().get("general", {}).get("hidden_folders") or [])


def output_only() -> bool:
    """When True, default 'media' scope excludes /temp and /input."""
    return bool(_read_settings().get("general", {}).get("output_only", False))


def hide_archived() -> bool:
    """When True (default), archived projects/episodes/assets stay hidden."""

    general = _read_settings().get("general", {})
    if "hide_archived" not in general:
        return True
    return bool(general.get("hide_archived"))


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
        pass


def _mask_key(key: str) -> str:
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "•" * len(key)
    return f"{key[:4]}{'•' * 8}{key[-4:]}"


def _public_settings(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = settings or _read_settings()
    piclist = dict(settings.get("piclist") or {})
    key = str(piclist.get("key") or "")
    piclist["key"] = ""
    piclist.pop("key_origin", None)
    piclist["key_masked"] = _mask_key(key)
    piclist["has_key"] = bool(key)
    return {
        "civitai": {"enabled": bool((settings.get("civitai") or {}).get("enabled", True))},
        "piclist": piclist,
    }


def _normalize_url(value: str) -> str:
    url = (value or "").strip().rstrip("/")
    if not url:
        return DEFAULT_PICLIST_URL
    parsed = urlparse(url)
    try:
        _ = parsed.port
    except ValueError as error:
        raise ValueError("PicList 地址包含无效端口。") from error
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("PicList 地址必须以 http:// 或 https:// 开头。")
    if parsed.username or parsed.password:
        raise ValueError("PicList 地址不能内嵌用户名或密码。")
    if parsed.query or parsed.fragment:
        raise ValueError("PicList 地址不能包含查询参数或 # 片段。")
    return url


def _credential_rebind_message() -> dict[str, str]:
    return {
        "error": "credential_rebind_required",
        "message": "修改 PicList 地址后，需要重新填写 Key（或先清除旧 Key）。",
    }


# -------------------------------------------------------------- asset to path


def _asset_paths(ids: list[str]) -> tuple[list[str], list[str]]:
    """Map asset ids to files that exist on disk, plus the ones that do not."""

    try:  # inside ComfyUI this module is imported as part of the package
        from .assets_query import _assets_db_path
    except ImportError:  # standalone import (tests, scripts)
        from assets_query import _assets_db_path

    db_path = _assets_db_path()
    if not os.path.exists(db_path):
        return [], list(ids)

    try:
        from .waxa_sqlite import connect_readonly
    except ImportError:  # standalone top-level import
        from waxa_sqlite import connect_readonly  # type: ignore

    con = connect_readonly(db_path, timeout=15, check_same_thread=False)
    try:
        found: dict[str, str] = {}
        for asset_id in ids:
            row = con.execute(
                "select ac.path from assets a "
                "join asset_contents ac on ac.id = a.content_id where a.id = ?",
                (asset_id,),
            ).fetchone()
            if row and row[0]:
                found[asset_id] = str(row[0])
    finally:
        con.close()

    paths: list[str] = []
    missing: list[str] = []
    for asset_id in ids:
        path = found.get(asset_id, "")
        # PicList uploads files by path, so anything already gone from disk is a
        # hard failure for that id rather than something to retry.
        if path and os.path.isfile(path):
            paths.append(path)
        else:
            missing.append(asset_id)
    return paths, missing


# --------------------------------------------------------------------- PicList


def _piclist_params(piclist: dict[str, Any]) -> dict[str, str]:
    params: dict[str, str] = {}
    key = str(piclist.get("key") or "").strip()
    if key:
        params["key"] = key
    picbed = str(piclist.get("picbed") or "").strip()
    if picbed:
        params["picbed"] = picbed
    config_name = str(piclist.get("config_name") or "").strip()
    if config_name:
        params["configName"] = config_name
    return params


async def _piclist_request(
    base: str,
    method: str,
    path: str,
    *,
    params: dict[str, str],
    payload: dict[str, Any] | None = None,
    timeout: float = 20.0,
) -> tuple[bool, Any]:
    """Call PicList's local API and normalise its two shapes of failure.

    The service reports errors inside a 200 body (``{"success": false}``), so the
    status code alone never tells us whether the upload happened.
    """

    url = f"{base}{path}"
    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=timeout)
        ) as session:
            async with session.request(
                method, url, params=params or None, json=payload
            ) as response:
                text = await response.text()
                try:
                    body = json.loads(text) if text else {}
                except ValueError:
                    return False, "PicList 返回了非 JSON 内容，请检查其服务状态。"
                if not isinstance(body, dict):
                    return False, "PicList 返回了意外的内容。"
                if not body.get("success"):
                    message = body.get("message") or body.get("error")
                    return False, str(message or f"PicList 返回失败（HTTP {response.status}）")
                return True, body
    except aiohttp.ClientConnectorError as error:
        _common().log_exception("piclist_connect", error)
        return False, (
            "连不上 PicList：请确认 PicList 正在运行，并在"
            "设置 → 高级设置里开启了上传 API。"
        )
    except asyncio.TimeoutError:
        return False, f"PicList 在 {timeout:.0f} 秒内没有响应（{base}）。"
    except aiohttp.ClientError as error:
        _common().log_exception("piclist_request", error)
        return False, "请求 PicList 失败，请稍后重试。"


# ---------------------------------------------------------------------- routes


async def settings_get(_request: web.Request) -> web.Response:
    return web.json_response(_public_settings(), headers={"Cache-Control": "no-store"})


async def general_settings_get(_request: web.Request) -> web.Response:
    return web.json_response(
        {
            "hidden_folders": hidden_folders(),
            "output_only": output_only(),
            "hide_archived": hide_archived(),
        },
        headers={"Cache-Control": "no-store"},
    )


async def general_settings_post(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except (ValueError, TypeError, aiohttp.ContentTypeError):
        return web.json_response({"error": "bad_request"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"error": "bad_request"}, status=400)

    settings = _read_settings()
    folders = body.get("hidden_folders")
    if isinstance(folders, list):
        cleaned: list[str] = []
        for value in folders:
            folder = _clean_folder(value)
            if folder and folder not in cleaned:
                cleaned.append(folder)
        settings["general"]["hidden_folders"] = cleaned
    if "output_only" in body:
        settings["general"]["output_only"] = bool(body["output_only"])
    if "hide_archived" in body:
        settings["general"]["hide_archived"] = bool(body["hide_archived"])
    _write_settings(settings)
    return web.json_response(
        {
            "ok": True,
            "hidden_folders": hidden_folders(),
            "output_only": output_only(),
            "hide_archived": hide_archived(),
        },
        headers={"Cache-Control": "no-store"},
    )


async def settings_post(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except (ValueError, TypeError, aiohttp.ContentTypeError):
        return web.json_response({"error": "bad_request"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"error": "bad_request"}, status=400)

    settings = _read_settings()

    civitai = body.get("civitai")
    if isinstance(civitai, dict) and "enabled" in civitai:
        settings["civitai"]["enabled"] = bool(civitai["enabled"])

    piclist = body.get("piclist")
    if isinstance(piclist, dict):
        current = settings["piclist"]
        if "enabled" in piclist:
            current["enabled"] = bool(piclist["enabled"])
        old_origin = str(current.get("key_origin") or "") or _url_origin(current.get("url"))
        next_url = str(current.get("url") or DEFAULT_PICLIST_URL)
        if isinstance(piclist.get("url"), str):
            try:
                next_url = _normalize_url(piclist["url"])
            except ValueError as error:
                return web.json_response(
                    {"error": "invalid_url", "message": _common().public_validation_message(error)},
                    status=400,
                )
        current_key = str(current.get("key") or "").strip()
        supplied_key = (
            piclist["key"].strip()
            if isinstance(piclist.get("key"), str) and piclist["key"].strip()
            else ""
        )
        clear_key = piclist.get("clear_key") is True
        new_origin = _url_origin(next_url)
        if current_key and new_origin != old_origin and not supplied_key and not clear_key:
            return web.json_response(_credential_rebind_message(), status=400)
        current["url"] = next_url
        if piclist.get("clear_key") is True:
            current["key"] = ""
            current["key_origin"] = ""
        elif supplied_key:
            current["key"] = supplied_key
            current["key_origin"] = new_origin
        elif current_key:
            current["key_origin"] = old_origin
        for field in ("picbed", "config_name"):
            if isinstance(piclist.get(field), str):
                current[field] = piclist[field].strip()

    _write_settings(settings)
    return web.json_response(_public_settings(settings), headers={"Cache-Control": "no-store"})


async def piclist_heartbeat(_request: web.Request) -> web.Response:
    piclist = _read_settings()["piclist"]
    try:
        base = _normalize_url(str(piclist.get("url") or DEFAULT_PICLIST_URL))
    except ValueError as error:
        return web.json_response(
            {"ok": False, "message": _common().public_validation_message(error)}, status=400
        )
    if piclist.get("key") and str(piclist.get("key_origin") or "") != _url_origin(base):
        return web.json_response(_credential_rebind_message(), status=400)
    ok, result = await _piclist_request(
        base, "GET", "/heartbeat", params=_piclist_params(piclist), timeout=8
    )
    if not ok:
        return web.json_response({"ok": False, "message": result}, status=200)
    return web.json_response(
        {"ok": True, "result": result.get("result"), "url": base},
        headers={"Cache-Control": "no-store"},
    )


async def piclist_upload(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except (ValueError, TypeError, aiohttp.ContentTypeError):
        return web.json_response({"error": "bad_request"}, status=400)
    raw_ids = (body or {}).get("ids") if isinstance(body, dict) else None
    if isinstance(raw_ids, str):
        raw_ids = [raw_ids]
    ids = [str(value) for value in (raw_ids or []) if str(value).strip()]
    if not ids:
        return web.json_response({"error": "ids_required"}, status=400)
    ids = ids[:20]

    settings = _read_settings()
    piclist = settings["piclist"]
    if not piclist.get("enabled"):
        return web.json_response({"error": "disabled"}, status=403)

    paths, missing = await asyncio.to_thread(_asset_paths, ids)
    if not paths:
        return web.json_response(
            {"ok": False, "error": "asset_not_found", "failed": missing}, status=404
        )

    try:
        base = _normalize_url(str(piclist.get("url") or DEFAULT_PICLIST_URL))
    except ValueError as error:
        return web.json_response(
            {"ok": False, "message": _common().public_validation_message(error)}, status=400
        )
    if piclist.get("key") and str(piclist.get("key_origin") or "") != _url_origin(base):
        return web.json_response(_credential_rebind_message(), status=400)
    # Uploading several full-size images takes longer than a metadata call.
    ok, result = await _piclist_request(
        base,
        "POST",
        "/upload",
        params=_piclist_params(piclist),
        payload={"list": paths},
        timeout=max(30.0, 15.0 * len(paths)),
    )
    if not ok:
        return web.json_response({"ok": False, "message": result}, status=200)

    urls = [str(url) for url in (result.get("result") or []) if str(url).strip()]
    return web.json_response(
        {"ok": True, "urls": urls, "uploaded": len(paths), "failed": missing},
        headers={"Cache-Control": "no-store"},
    )


def register_routes() -> None:
    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED or os.environ.get("WAXA_DISABLE_ROUTES") == "1":
        return
    try:
        from server import PromptServer
    except Exception as error:  # noqa: BLE001 - only reached outside ComfyUI
        print(f"[waxa-tools] publish routes not registered: {error}")
        return
    instance = getattr(PromptServer, "instance", None)
    routes = getattr(instance, "routes", None) if instance is not None else None
    if routes is None:
        return
    routes.get("/waxa/publish/settings")(settings_get)
    routes.post("/waxa/publish/settings")(settings_post)
    routes.get("/waxa/settings/general")(general_settings_get)
    routes.post("/waxa/settings/general")(general_settings_post)
    routes.post("/waxa/publish/piclist/heartbeat")(piclist_heartbeat)
    routes.post("/waxa/publish/piclist/upload")(piclist_upload)
    _ROUTES_REGISTERED = True


try:  # importing the module is what registers the routes
    register_routes()
except Exception as error:  # noqa: BLE001 - never take the pack down for this
    print(f"[waxa-tools] publish routes unavailable: {error}")
