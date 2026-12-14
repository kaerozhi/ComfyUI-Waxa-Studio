"""Waxa Studio — Standalone Server Entry Point (v0.8.0).

Run Waxa Studio completely decoupled from ComfyUI::

    python standalone.py --port 8199 --output-dir D:\\AI\\Output

Serves the full Waxa Studio Web UI, Project/Document/Storyboard/Audio APIs,
local media indexing, and Agent production plan endpoints without requiring
ComfyUI's PromptServer, torch, or assets.db.
"""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path

from aiohttp import web


def create_standalone_app() -> web.Application:
    os.environ["WAXA_DISABLE_ROUTES"] = "1"

    try:
        from . import media_store, projects, studio_db, waxa_common
    except ImportError:
        import media_store  # type: ignore
        import projects  # type: ignore
        import studio_db  # type: ignore
        import waxa_common  # type: ignore

    app = web.Application(client_max_size=64 * 1024 * 1024)

    async def index_redirect(_request: web.Request) -> web.Response:
        raise web.HTTPFound("/waxa/projects")

    async def standalone_view(request: web.Request) -> web.Response:
        filename = (request.query.get("filename") or "").strip()
        subfolder = (request.query.get("subfolder") or "").strip()
        if not filename or ".." in filename or ".." in subfolder:
            return web.json_response({"error": "bad_path"}, status=400)
        root = Path(waxa_common.output_dir()).resolve()
        target = (root / subfolder / filename).resolve() if subfolder else (root / filename).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            return web.json_response({"error": "forbidden"}, status=403)
        if not target.is_file():
            return web.json_response({"error": "not_found"}, status=404)
        return web.FileResponse(target)

    async def standalone_media_file(request: web.Request) -> web.Response:
        aid = (request.query.get("id") or "").strip()
        if not aid:
            return web.json_response({"error": "id_required"}, status=400)
        info = (await asyncio.to_thread(studio_db.resolve_media_map, [aid])).get(aid) or {}
        path = str(info.get("path") or "")
        if not path or not os.path.isfile(path):
            return web.json_response({"error": "not_found"}, status=404)
        return web.FileResponse(path)

    async def standalone_assets_list(request: web.Request) -> web.Response:
        kind = (request.query.get("kind") or "all").strip()
        q = (request.query.get("q") or request.query.get("search") or "").strip()
        try:
            limit = int(request.query.get("limit") or 200)
        except ValueError:
            limit = 200
        items = await asyncio.to_thread(media_store.scan_local_directory, kind=kind, query=q, limit=limit)
        return web.json_response({"items": items, "assets": items, "total": len(items), "mode": "standalone"})

    async def standalone_providers(_request: web.Request) -> web.Response:
        return web.json_response({"providers": media_store.list_providers(), "mode": "standalone"})

    # Mount all Waxa Studio project routes
    app.router.add_get("/", index_redirect)
    app.router.add_get("/view", standalone_view)
    app.router.add_get("/waxa/media/file", standalone_media_file)
    app.router.add_get("/waxa/media/thumb", standalone_media_file)
    app.router.add_get("/waxa/assets", standalone_assets_list)
    app.router.add_get("/waxa/assets/list", standalone_assets_list)
    app.router.add_get("/waxa/providers", standalone_providers)

    prefix = projects.ROUTE_PREFIX
    app.router.add_get(prefix, projects.projects_page)
    app.router.add_get(f"{prefix}/list", projects.projects_list)
    app.router.add_get(f"{prefix}/choices", projects.project_choices)
    app.router.add_get(f"{prefix}/episode_choices", projects.episode_choices)
    app.router.add_get(f"{prefix}/asset_choices", projects.studio_asset_choices)
    app.router.add_get(f"{prefix}/audio_choices", projects.studio_audio_choices)
    app.router.add_get(f"{prefix}/get", projects.project_get)
    app.router.add_get(f"{prefix}/plan", projects.project_plan)
    app.router.add_post(f"{prefix}/create", projects.project_create)
    app.router.add_post(f"{prefix}/update", projects.project_update)
    app.router.add_post(f"{prefix}/episodes", projects.project_episodes)
    app.router.add_post(f"{prefix}/shots", projects.project_shots)
    app.router.add_post(f"{prefix}/assets", projects.project_studio_assets)
    app.router.add_post(f"{prefix}/audio_cues", projects.project_audio_cues)
    app.router.add_post(f"{prefix}/import_script", projects.project_import_script)
    app.router.add_post(f"{prefix}/documents", projects.project_documents)
    app.router.add_post(f"{prefix}/cuts", projects.project_cuts)
    app.router.add_post(f"{prefix}/clips", projects.project_add_clips)
    app.router.add_post(f"{prefix}/sync_dir", projects.project_sync_dir)
    app.router.add_post(f"{prefix}/reconcile", projects.project_reconcile)
    app.router.add_post(f"{prefix}/export", projects.project_export)
    app.router.add_delete(f"{prefix}/delete", projects.project_delete)
    app.router.add_get("/waxa/static/{name}", projects.static_asset)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Waxa Studio Standalone Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8199)
    parser.add_argument("--output-dir", default="", help="Root media directory to index and save outputs.")
    parser.add_argument("--db", default="", help="Path to waxa_studio.db SQLite file.")
    parser.add_argument("--comfyui-url", default="http://127.0.0.1:8188", help="Optional ComfyUI backend URL.")
    args = parser.parse_args()

    if args.output_dir:
        os.environ["WAXA_OUTPUT_DIR"] = os.path.abspath(args.output_dir)
    if args.db:
        os.environ["WAXA_STUDIO_DB"] = os.path.abspath(args.db)
    if args.comfyui_url:
        os.environ["WAXA_COMFYUI_URL"] = args.comfyui_url

    app = create_standalone_app()
    print(f"[Waxa Studio] Standalone server running at http://{args.host}:{args.port}/waxa/projects")
    web.run_app(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
