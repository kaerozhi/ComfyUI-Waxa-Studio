"""Waxa Studio — Project, Episode, Storyboard Shot, Asset & NLE Export Routes.

Replaces the lightweight JSON project store with SQLite-backed Waxa Studio
(``studio_db.py`` + ``studio_nle.py``). Every media reference points to an
existing ComfyUI asset by ``asset_id`` — no standalone project folders.
"""

from __future__ import annotations

import os
from typing import Any

from aiohttp import web

try:
    from . import waxa_version
except ImportError:  # standalone top-level import
    import waxa_version  # type: ignore

ROUTE_PREFIX = "/waxa/projects"
_ROUTES_REGISTERED = False


def _db():
    try:
        from . import studio_db
    except ImportError:
        import studio_db  # type: ignore

    return studio_db


def _nle():
    try:
        from . import studio_nle
    except ImportError:
        import studio_nle  # type: ignore

    return studio_nle


def _common():
    try:
        from . import waxa_common
    except ImportError:
        import waxa_common  # type: ignore

    return waxa_common


def _security():
    try:
        from . import waxa_security
    except ImportError:
        import waxa_security  # type: ignore

    return waxa_security


def _assets_query():
    try:
        from . import assets_query
    except ImportError:
        import assets_query  # type: ignore

    return assets_query


# Local resource ids (proj/ep/shot/sa/doc/slot/cut/pub/ac/...) match the
# ``prefix_hex8`` shape; ComfyUI asset ids are UUIDs and are NOT validated here.
_NOT_FOUND_CODES = {
    "project_not_found",
    "episode_not_found",
    "shot_not_found",
    "studio_asset_not_found",
    "target_project_not_found",
    "target_episode_not_found",
    "group_not_found",
    "inspiration_not_found",
}


def _invalid_id(value: Any, code: str) -> web.Response | None:
    """Return a 400 response when ``value`` is a non-empty but malformed local id."""
    raw = _common().clean_id(value)
    if raw and not _common().is_local_id(raw):
        return web.json_response({"error": code}, status=400)
    return None


def _keyerror_response(error: KeyError) -> web.Response:
    """Map a DB-layer KeyError to 404 for missing resources, 400 otherwise."""
    code = str(error.args[0] if error.args else error).strip("'\"")
    return web.json_response({"error": code}, status=404 if code in _NOT_FOUND_CODES else 400)


def _stitch_module():
    try:
        from . import stitch
    except ImportError:
        import stitch  # type: ignore

    return stitch


def _view_url(path: str) -> str | None:
    return _db().view_url(path)


def _suffix_kind(path: str) -> str:
    try:
        try:
            from .assets_query import EXTENSION_GROUPS
        except ImportError:
            from assets_query import EXTENSION_GROUPS  # type: ignore
    except Exception:  # noqa: BLE001
        return "other"
    lowered = (path or "").lower()
    for kind, suffixes in EXTENSION_GROUPS.items():
        if lowered.endswith(tuple(suffixes)):
            return kind
    return "other"


# ---------------------------------------------------------------------- routes

try:
    from . import studio_project_routes as _project
    from . import studio_asset_routes as _asset
    from . import studio_extra_routes as _extra
except ImportError:  # standalone top-level import
    import studio_project_routes as _project
    import studio_asset_routes as _asset
    import studio_extra_routes as _extra


def _expose(mod: object) -> None:
    for name in dir(mod):
        if name.startswith("__"):
            continue
        globals()[name] = getattr(mod, name)


_expose(_project)
_expose(_asset)
_expose(_extra)


def register_routes() -> None:
    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED or os.environ.get("WAXA_DISABLE_ROUTES") == "1":
        return
    try:
        from server import PromptServer
    except Exception:  # noqa: BLE001
        return
    instance = getattr(PromptServer, "instance", None)
    routes = getattr(instance, "routes", None) if instance else None
    if routes is None:
        return
    routes.get("/waxa")(projects_page)
    routes.get("/waxa/tools")(projects_page)
    routes.get("/waxa/tools/")(projects_page)
    routes.get("/waxa/tools/list")(tools_list)
    routes.post("/waxa/tools/settings")(tools_settings_post)
    routes.post("/waxa/tools/scan")(tools_scan_post)
    routes.post("/waxa/tools/save")(tools_save_post)
    routes.post("/waxa/tools/reorder")(tools_reorder_post)
    routes.post("/waxa/tools/delete")(tools_delete_post)
    routes.get("/waxa/tools/cover")(tools_cover_get)
    routes.get("/waxa/tools/lora_cover")(tools_lora_cover_get)
    routes.get("/waxa/tools/loras")(tools_loras_list)
    routes.post("/waxa/tools/loras/scan")(tools_loras_scan_post)
    routes.get("/waxa/tools/bindings")(tools_bindings_get)
    routes.post("/waxa/tools/bindings")(tools_bindings_post)
    routes.get("/waxa/tools/resolve")(tools_resolve_get)
    routes.get(f"{ROUTE_PREFIX}/asset_recipes")(asset_recipes_get)
    routes.post(f"{ROUTE_PREFIX}/asset_recipes")(asset_recipes_post)
    routes.get("/waxa/settings")(projects_page)
    routes.get("/waxa/settings/")(projects_page)
    routes.get(ROUTE_PREFIX)(projects_page)
    routes.get(f"{ROUTE_PREFIX}/")(projects_page)
    routes.get("/waxa/inspirations")(inspirations_list)
    routes.get("/waxa/inspirations/")(inspirations_list)
    routes.post("/waxa/inspirations")(inspirations_create)
    routes.post("/waxa/inspirations/delete")(inspirations_delete)
    routes.post("/waxa/inspirations/promote")(inspirations_promote)
    routes.post("/waxa/create/interpret")(create_interpret)
    routes.get(f"{ROUTE_PREFIX}/list")(projects_list)
    routes.get(f"{ROUTE_PREFIX}/choices")(project_choices)
    routes.get(f"{ROUTE_PREFIX}/episode_choices")(episode_choices)
    routes.get(f"{ROUTE_PREFIX}/asset_choices")(studio_asset_choices)
    routes.get(f"{ROUTE_PREFIX}/audio_choices")(studio_audio_choices)
    routes.get(f"{ROUTE_PREFIX}/get")(project_get)
    routes.get(f"{ROUTE_PREFIX}/summary")(project_summary)
    routes.get(f"{ROUTE_PREFIX}/plan")(project_plan)
    import threading
    threading.Thread(target=_tools().startup_auto_scan, daemon=True).start()
    routes.post(f"{ROUTE_PREFIX}/create")(project_create)
    routes.post(f"{ROUTE_PREFIX}/update")(project_update)
    routes.post(f"{ROUTE_PREFIX}/episodes")(project_episodes)
    routes.post(f"{ROUTE_PREFIX}/shots")(project_shots)
    routes.post(f"{ROUTE_PREFIX}/assets")(project_studio_assets)
    routes.post(f"{ROUTE_PREFIX}/upload_studio_asset")(project_upload_studio_asset)
    routes.post(f"{ROUTE_PREFIX}/audio_cues")(project_audio_cues)
    routes.post(f"{ROUTE_PREFIX}/import_script")(project_import_script)
    routes.post(f"{ROUTE_PREFIX}/documents")(project_documents)
    routes.post(f"{ROUTE_PREFIX}/cuts")(project_cuts)
    routes.post(f"{ROUTE_PREFIX}/clips")(project_add_clips)
    routes.post(f"{ROUTE_PREFIX}/sync_dir")(project_sync_dir)
    routes.post(f"{ROUTE_PREFIX}/reconcile")(project_reconcile)
    routes.post(f"{ROUTE_PREFIX}/export")(project_export)
    routes.delete(f"{ROUTE_PREFIX}/delete")(project_delete)
    routes.get("/waxa/static/{name}")(static_asset)
    _ROUTES_REGISTERED = True




register_routes()

__all__ = ["register_routes"]
