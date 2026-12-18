"""Page/static, inspirations, tools bridge and asset recipe routes. (A4 split from projects.py)."""
from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from typing import Any

from aiohttp import web


def _q():
    try:
        from . import projects
    except ImportError:  # standalone top-level import
        import projects  # type: ignore
    return projects




def _tools():
    try:
        from . import studio_tools
    except ImportError:
        import studio_tools  # type: ignore
    return studio_tools



PROJECT_PAGE = """<!doctype html>
<html lang="zh-CN" data-waxa-auth-client="1">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta name="waxa-version" content="__WAXA_VERSION__">
<title>Waxa Studio · 项目视图</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16' fill='none' stroke='%23007AFF' stroke-width='1.6' stroke-linejoin='round'%3E%3Crect x='1.5' y='3' width='13' height='10' rx='1.6'/%3E%3Cpath d='M1.5 6.2h13M5.2 3v10M10.8 3v10'/%3E%3C/svg%3E">
<link rel="stylesheet" href="/waxa/static/waxa_project_v070.css?v=__WAXA_VERSION__">
<script src="/waxa/static/waxa_auth_client_v081.js?v=__WAXA_VERSION__"></script>
</head>
<body>
<div id="waxa-project-root" class="waxa-prj-app"></div>
<script type="module" src="/waxa/static/waxa_project_v070.js?v=__WAXA_VERSION__"></script>
</body>
</html>
"""




async def projects_page(_request: web.Request) -> web.Response:
    return web.Response(
        text=_q().waxa_version.render_page(PROJECT_PAGE),
        content_type="text/html",
        charset="utf-8",
        headers={"Cache-Control": "no-store"},
    )




async def inspirations_list(request: web.Request) -> web.Response:
    try:
        limit = int(request.query.get("limit") or 50)
    except ValueError:
        limit = 50
    items = await asyncio.to_thread(_q()._db().list_inspirations, limit)
    return web.json_response({"inspirations": items}, headers={"Cache-Control": "no-store"})




async def inspirations_create(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    prompt = str(payload.get("prompt") or "").strip()
    attachments = payload.get("attachments") if isinstance(payload.get("attachments"), list) else []
    project_id = str(payload.get("project_id") or "").strip()
    intent = str(payload.get("intent") or "").strip()
    if not prompt and not attachments:
        return web.json_response({"error": "prompt_or_attachments_required"}, status=400)
    item = await asyncio.to_thread(_q()._db().create_inspiration, prompt, attachments, project_id, intent)
    return web.json_response({"ok": True, "inspiration": item}, headers={"Cache-Control": "no-store"})




async def inspirations_delete(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    iid = str(payload.get("id") or "").strip()
    if not iid:
        return web.json_response({"error": "inspiration_id_required"}, status=400)
    resp = _q()._invalid_id(iid, "invalid_inspiration_id")
    if resp:
        return resp
    ok = await asyncio.to_thread(_q()._db().delete_inspiration, iid)
    return web.json_response({"ok": ok}, status=200 if ok else 404)




async def inspirations_promote(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    iid = str(payload.get("id") or "").strip()
    pid = str(payload.get("project_id") or "").strip()
    title = str(payload.get("new_project_title") or "").strip()
    if not iid:
        return web.json_response({"error": "inspiration_id_required"}, status=400)
    resp = _q()._invalid_id(iid, "invalid_inspiration_id")
    if resp:
        return resp
    if pid:
        resp = _q()._invalid_id(pid, "invalid_project_id")
        if resp:
            return resp
    try:
        res = await asyncio.to_thread(_q()._db().promote_inspiration_to_project, iid, pid, title)
    except KeyError as error:
        return _q()._keyerror_response(error)
    return web.json_response(res)




async def create_interpret(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    prompt = str(payload.get("prompt") or "").strip()
    attachments = payload.get("attachments") if isinstance(payload.get("attachments"), list) else []
    parsed = _q()._db().interpret_creation_intent(prompt, attachments)
    if payload.get("save", False) and (prompt or attachments):
        item = await asyncio.to_thread(
            _q()._db().create_inspiration,
            prompt,
            attachments,
            str(payload.get("project_id") or "").strip(),
            str(payload.get("intent") or "").strip(),
        )
        parsed["inspiration"] = item
    return web.json_response({"ok": True, **parsed}, headers={"Cache-Control": "no-store"})




async def static_asset(request: web.Request) -> web.Response:
    name = request.match_info.get("name", "")
    if not name or "/" in name or "\\" in name or ".." in name:
        return web.json_response({"error": "not_found"}, status=404)
    web_dir = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "web"))
    target = os.path.realpath(os.path.join(web_dir, name))
    try:
        inside = os.path.commonpath([web_dir, target]) == web_dir
    except ValueError:
        inside = False
    if not inside or not os.path.isfile(target):
        return web.json_response({"error": "not_found"}, status=404)
    return web.FileResponse(target, headers={"Cache-Control": "no-store"})




def _tools():
    try:
        from . import studio_tools
    except ImportError:
        import studio_tools  # type: ignore
    return studio_tools




async def tools_list(request: web.Request) -> web.Response:
    cap = (request.query.get("capability") or "").strip()
    include_disabled = (request.query.get("include_disabled") or "1").strip() != "0"
    t = _tools()
    settings = await asyncio.to_thread(t.get_tools_settings)
    workflows = await asyncio.to_thread(
        t.list_tools_workflows,
        capability=cap,
        include_disabled=include_disabled,
    )
    return web.json_response({
        "ok": True,
        "settings": settings,
        "workflows": workflows,
        "capabilities": t.CAPABILITIES,
    })




async def tools_settings_post(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    settings = await asyncio.to_thread(_tools().save_tools_settings, payload)
    return web.json_response({"ok": True, "settings": settings})




async def tools_scan_post(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request) or {}
    root_dir = payload.get("workflow_root") if "workflow_root" in payload else None
    res = await asyncio.to_thread(_tools().scan_workflows_directory, root_dir)
    return web.json_response(res, status=200 if res.get("ok") else 400)




async def tools_save_post(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    try:
        item = await asyncio.to_thread(_tools().save_tool_entry, payload)
    except ValueError as err:
        return web.json_response({"error": str(err)}, status=400)
    return web.json_response({"ok": True, "workflow": item})




async def tools_reorder_post(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    cap = str(payload.get("capability") or "").strip()
    ids = payload.get("ordered_ids") if isinstance(payload.get("ordered_ids"), list) else []
    ok = await asyncio.to_thread(_tools().reorder_tools, cap, ids)
    return web.json_response({"ok": ok}, status=200 if ok else 400)




async def tools_delete_post(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    tid = str(payload.get("id") or "").strip()
    ok = await asyncio.to_thread(_tools().delete_tool_entry, tid)
    return web.json_response({"ok": ok}, status=200 if ok else 404)




async def tools_cover_get(request: web.Request) -> web.Response:
    tid = (request.query.get("id") or "").strip()
    path = await asyncio.to_thread(_tools().get_tool_cover_path, tid)
    if not path or not os.path.isfile(path):
        return web.json_response({"error": "not_found"}, status=404)
    return web.FileResponse(path, headers={"Cache-Control": "no-store"})




async def tools_lora_cover_get(request: web.Request) -> web.Response:
    lid = (request.query.get("id") or "").strip()
    path = await asyncio.to_thread(_tools().get_lora_cover_path, lid)
    if not path or not os.path.isfile(path):
        return web.json_response({"error": "not_found"}, status=404)
    return web.FileResponse(path, headers={"Cache-Control": "no-store"})




async def tools_loras_list(request: web.Request) -> web.Response:
    cat = (request.query.get("category") or "").strip()
    sub = (request.query.get("sub_category") or "").strip()
    base = (request.query.get("base_model") or "").strip()
    t = _tools()
    items = await asyncio.to_thread(
        t.list_tools_loras,
        category=cat,
        sub_category=sub,
        base_model=base,
    )
    settings = await asyncio.to_thread(t.get_tools_settings)
    return web.json_response({
        "ok": True,
        "loras": items,
        "categories": t.LORA_CATEGORIES,
        "lora_root": settings.get("lora_root", ""),
    })




async def tools_loras_scan_post(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request) or {}
    lora_root = payload.get("lora_root") if "lora_root" in payload else None
    res = await asyncio.to_thread(_tools().scan_loras_directory, lora_root)
    return web.json_response(res, status=200 if res.get("ok") else 400)




async def tools_bindings_get(request: web.Request) -> web.Response:
    st = (request.query.get("scope_type") or "global").strip()
    sid = (request.query.get("scope_id") or "").strip()
    bindings = await asyncio.to_thread(_tools().get_scope_bindings, st, sid)
    return web.json_response({"ok": True, "bindings": bindings})




async def tools_bindings_post(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    try:
        saved = await asyncio.to_thread(_tools().save_scope_binding, payload)
    except ValueError as err:
        return web.json_response({"error": str(err)}, status=400)
    return web.json_response({"ok": True, "binding": saved})




async def tools_resolve_get(request: web.Request) -> web.Response:
    cap = (request.query.get("capability") or "image_gen").strip()
    pid = (request.query.get("project_id") or "").strip()
    epid = (request.query.get("episode_id") or "").strip()
    raw_sa = (request.query.get("asset_ids") or "").strip()
    sa_ids = [s.strip() for s in raw_sa.split(",") if s.strip()] if raw_sa else []
    res = await asyncio.to_thread(
        _tools().resolve_effective_tools,
        cap,
        project_id=pid,
        episode_id=epid,
        studio_asset_ids=sa_ids,
    )
    return web.json_response(res)




async def asset_recipes_get(request: web.Request) -> web.Response:
    sa_id = (request.query.get("studio_asset_id") or "").strip()
    if not sa_id:
        return web.json_response({"error": "studio_asset_id_required"}, status=400)
    resp = _q()._invalid_id(sa_id, "invalid_studio_asset_id")
    if resp:
        return resp
    items = await asyncio.to_thread(_tools().list_asset_lora_recipes, sa_id)
    auto_items = await asyncio.to_thread(_tools().extract_character_recipes_from_asset, sa_id, save=False)
    saved_bms = {str(r.get("base_model") or "").strip().lower() for r in items}
    auto_unpinned = [r for r in auto_items if str(r.get("base_model") or "").strip().lower() not in saved_bms]
    return web.json_response({"ok": True, "recipes": items, "auto_recipes": auto_unpinned})




async def asset_recipes_post(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "save").lower()
    if action == "delete":
        ok = await asyncio.to_thread(_tools().delete_asset_lora_recipe, str(payload.get("id") or ""))
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "extract":
        sa_id = str(payload.get("studio_asset_id") or "").strip()
        if not sa_id:
            return web.json_response({"error": "studio_asset_id_required"}, status=400)
        resp = _q()._invalid_id(sa_id, "invalid_studio_asset_id")
        if resp:
            return resp
        saved = await asyncio.to_thread(
            _tools().extract_character_recipes_from_asset,
            sa_id,
            save=True,
            overwrite=bool(payload.get("overwrite", True)),
        )
        all_recipes = await asyncio.to_thread(_tools().list_asset_lora_recipes, sa_id)
        return web.json_response({"ok": True, "extracted": saved, "recipes": all_recipes})
    try:
        item = await asyncio.to_thread(_tools().save_asset_lora_recipe, payload)
    except ValueError as err:
        return web.json_response({"error": str(err)}, status=400)
    return web.json_response({"ok": True, "recipe": item})

