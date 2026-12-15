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

    import assets_query
    import thumbs

    async def standalone_assets_list(request: web.Request) -> web.Response:
        kind = (request.query.get("kind") or "all").strip()
        q = (request.query.get("q") or request.query.get("search") or "").strip()
        try:
            limit = int(request.query.get("limit") or 200)
        except ValueError:
            limit = 200
        items = await asyncio.to_thread(media_store.scan_local_directory, kind=kind, query=q, limit=limit)
        return web.json_response({"items": items, "assets": items, "total": len(items), "mode": "standalone"})

    def _to_asset_item(raw: dict[str, Any]) -> dict[str, Any]:
        path = raw.get("path") or ""
        out_root = waxa_common.output_dir()
        rel = ""
        try:
            if os.path.commonpath([os.path.normcase(out_root), os.path.normcase(path)]) == os.path.normcase(out_root):
                rel = os.path.relpath(path, out_root).replace("\\", "/")
        except ValueError:
            rel = ""
        subfolder, _, filename = rel.rpartition("/")
        aid = raw.get("id") or ""
        kind = raw.get("kind") or "other"
        try:
            size_bytes = os.path.getsize(path) if path and os.path.isfile(path) else 0
        except OSError:
            size_bytes = 0
        created_at = raw.get("created_at") or 0.0
        preview_url = f"/waxa/media/thumb?id={aid}&w=320" if kind == "video" else raw.get("url")
        return {
            "id": aid,
            "name": raw.get("name") or filename,
            "kind": kind,
            "source": "output",
            "filename": filename or raw.get("name") or "",
            "subfolder": subfolder,
            "mime_type": None,
            "path": path,
            "size": size_bytes,
            "mtime": int(float(created_at) * 1_000_000_000),
            "created_at": created_at,
            "rating": 0,
            "tags": [],
            "preview_url": preview_url,
            "has_metadata": False,
            "version": None,
        }

    async def standalone_assets_query(request: web.Request) -> web.Response:
        kind = (request.query.get("kind") or "all").strip().lower()
        if kind in ("", "media"):
            kind = "all"
        q = (request.query.get("q") or request.query.get("search") or "").strip()
        try:
            limit = max(1, min(int(request.query.get("limit") or 100), 500))
        except ValueError:
            limit = 100
        try:
            offset = max(0, int(request.query.get("offset") or 0))
        except ValueError:
            offset = 0
        all_items = await asyncio.to_thread(media_store.scan_local_directory, kind=kind, query=q, limit=1000)
        page_items = all_items[offset : offset + limit]
        has_more = (offset + limit) < len(all_items)
        assets = [_to_asset_item(it) for it in page_items]
        return web.json_response(
            {"assets": assets, "has_more": has_more, "has_index": False, "total": len(all_items), "mode": "standalone"},
            headers={"Cache-Control": "no-store"},
        )

    async def standalone_assets_stats(_request: web.Request) -> web.Response:
        all_items = await asyncio.to_thread(media_store.scan_local_directory, kind="all", limit=1000)
        counts = {"image": 0, "video": 0, "audio": 0}
        for it in all_items:
            k = it.get("kind") or ""
            if k in counts:
                counts[k] += 1
        counts["total"] = counts["image"] + counts["video"] + counts["audio"]
        return web.json_response(counts, headers={"Cache-Control": "no-store"})

    async def standalone_assets_tags(_request: web.Request) -> web.Response:
        return web.json_response({"tags": []}, headers={"Cache-Control": "no-store"})

    async def standalone_assets_durations(_request: web.Request) -> web.Response:
        return web.json_response({"durations": {}}, headers={"Cache-Control": "no-store"})

    async def standalone_assets_versions(request: web.Request) -> web.Response:
        if request.query.get("ids"):
            return web.json_response({"versions": {}}, headers={"Cache-Control": "no-store"})
        return web.json_response({"set": None, "versions": []}, headers={"Cache-Control": "no-store"})

    async def standalone_assets_index_status(_request: web.Request) -> web.Response:
        return web.json_response({"state": "idle", "scanned": 0, "total": 0}, headers={"Cache-Control": "no-store"})

    async def standalone_assets_folders(request: web.Request) -> web.Response:
        rel = (request.query.get("path") or "").strip().strip("/\\")
        out_root = waxa_common.output_dir()
        target = os.path.abspath(os.path.join(out_root, rel)) if rel else out_root
        folders: list[dict[str, Any]] = []
        if os.path.isdir(target):
            try:
                for entry in sorted(os.scandir(target), key=lambda e: e.name.lower()):
                    if entry.is_dir() and not entry.name.startswith("."):
                        child_rel = f"{rel}/{entry.name}" if rel else entry.name
                        folders.append({"name": entry.name, "path": child_rel})
            except OSError:
                pass
        return web.json_response({"root": "output", "path": rel, "folders": folders}, headers={"Cache-Control": "no-store"})

    async def standalone_assets_meta(request: web.Request) -> web.Response:
        asset_id = (request.query.get("id") or "").strip()
        path = studio_db._resolve_asset_path(asset_id) if asset_id else ""
        if not path or not os.path.isfile(path):
            return web.json_response({"error": "not_found"}, status=404)
        st = os.stat(path)
        return web.json_response(
            {
                "id": asset_id,
                "name": os.path.basename(path),
                "path": path,
                "size": st.st_size,
                "created_at": st.st_mtime,
                "tags": [],
                "rating": 0,
            },
            headers={"Cache-Control": "no-store"},
        )

    async def standalone_assets_scan(_request: web.Request) -> web.Response:
        items = await asyncio.to_thread(media_store.scan_local_directory, kind="all", limit=1000)
        return web.json_response({"ok": True, "started": True, "scanned": len(items)}, headers={"Cache-Control": "no-store"})

    async def standalone_api_assets(request: web.Request) -> web.Response:
        try:
            limit = max(1, min(int(request.query.get("limit") or 50), 500))
        except ValueError:
            limit = 50
        items = await asyncio.to_thread(media_store.scan_local_directory, kind="all", limit=limit)
        assets = [_to_asset_item(it) for it in items]
        return web.json_response({"assets": assets, "total": len(assets), "has_more": False, "mode": "standalone"})

    async def standalone_api_asset_detail(request: web.Request) -> web.Response:
        asset_id = (request.match_info.get("id") or "").strip()
        path = studio_db._resolve_asset_path(asset_id) if asset_id else ""
        if not path or not os.path.isfile(path):
            return web.json_response({"error": "not_found"}, status=404)
        st = os.stat(path)
        return web.json_response({
            "id": asset_id,
            "name": os.path.basename(path),
            "path": path,
            "size": st.st_size,
            "created_at": st.st_mtime,
            "tags": [],
            "user_metadata": {},
            "preview_url": media_store.standalone_view_url(path),
        })

    async def standalone_api_asset_content(request: web.Request) -> web.Response:
        asset_id = (request.match_info.get("id") or "").strip()
        path = studio_db._resolve_asset_path(asset_id) if asset_id else ""
        if not path or not os.path.isfile(path):
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    async def standalone_api_seed_status(_request: web.Request) -> web.Response:
        return web.json_response({"running": False, "state": "idle", "mode": "standalone"})

    async def standalone_assets_duplicates(_request: web.Request) -> web.Response:
        return web.json_response({"groups": [], "total": 0}, headers={"Cache-Control": "no-store"})

    async def standalone_assets_batches(_request: web.Request) -> web.Response:
        return web.json_response({"groups": [], "assets": 0}, headers={"Cache-Control": "no-store"})

    async def standalone_providers(_request: web.Request) -> web.Response:
        return web.json_response({"providers": media_store.list_providers(), "mode": "standalone"})

    # Mount all Waxa Studio project routes
    app.router.add_get("/", index_redirect)
    app.router.add_get("/view", standalone_view)
    app.router.add_get("/api/view", standalone_view)
    app.router.add_get("/api/assets", standalone_api_assets)
    app.router.add_get("/api/assets/seed/status", standalone_api_seed_status)
    app.router.add_get("/api/assets/{id}", standalone_api_asset_detail)
    app.router.add_get("/api/assets/{id}/content", standalone_api_asset_content)
    app.router.add_get("/waxa/media/file", standalone_media_file)
    app.router.add_get("/waxa/media/thumb", thumbs.media_thumb)
    app.router.add_get("/waxa/assets", assets_query.assets_page)
    app.router.add_get("/waxa/assets/list", standalone_assets_list)
    app.router.add_get("/waxa/assets/query", standalone_assets_query)
    app.router.add_get("/waxa/assets/stats", standalone_assets_stats)
    app.router.add_get("/waxa/assets/tags", standalone_assets_tags)
    app.router.add_get("/waxa/assets/durations", standalone_assets_durations)
    app.router.add_get("/waxa/assets/versions", standalone_assets_versions)
    app.router.add_get("/waxa/assets/index/status", standalone_assets_index_status)
    app.router.add_get("/waxa/assets/folders", standalone_assets_folders)
    app.router.add_get("/waxa/assets/meta", standalone_assets_meta)
    app.router.add_get("/waxa/assets/duplicates", standalone_assets_duplicates)
    app.router.add_get("/waxa/assets/batches", standalone_assets_batches)
    app.router.add_post("/waxa/assets/scan", standalone_assets_scan)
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
