"""Waxa Studio — Standalone Server Entry Point.

Run Waxa Studio completely decoupled from ComfyUI::

    python standalone.py --port 8199 --output-dir D:\\AI\\Output

Serves the full Waxa Studio Web UI, Project/Document/Storyboard/Audio APIs,
local media indexing, and Agent production plan endpoints without requiring
ComfyUI's PromptServer, torch, or assets.db.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import os
import re
import subprocess
from pathlib import Path

from aiohttp import web

try:
    from . import waxa_security
except ImportError:
    import waxa_security  # type: ignore


def create_standalone_app() -> web.Application:
    os.environ["WAXA_DISABLE_ROUTES"] = "1"

    def _sibling(name: str):
        """Import the same package copy that loaded this module.

        When launched via ``python standalone.py`` there is no package.  When
        imported by ComfyUI/tests as ``pkg.standalone``, mixing bare and
        package-qualified imports creates two independent module states.
        """

        qualified = f"{__package__}.{name}" if __package__ else name
        return importlib.import_module(qualified)

    media_store = _sibling("media_store")
    projects = _sibling("projects")
    studio_db = _sibling("studio_db")
    waxa_common = _sibling("waxa_common")
    assets_query = _sibling("assets_query")
    thumbs = _sibling("thumbs")
    organize = _sibling("organize")
    montage = _sibling("montage")
    stitch = _sibling("stitch")
    civitai_publish = _sibling("civitai_publish")
    publish_targets = _sibling("publish_targets")

    security = waxa_security.WaxaSecurity(
        protected_prefixes=("/waxa", "/api/waxa", "/api/assets", "/api/view", "/view"),
        media_prefixes=("/view", "/api/view", "/api/assets", "/waxa/media", "/api/waxa/media"),
    )
    app = web.Application(
        client_max_size=waxa_common.MAX_UPLOAD_BYTES,
        middlewares=[security.middleware],
    )
    security.bind(app)
    security.register_routes(app.router, standalone=True)

    async def index_redirect(_request: web.Request) -> web.Response:
        raise web.HTTPFound("/waxa")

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
        try:
            target = Path(path).resolve()
            allowed_roots = [
                Path(r).resolve()
                for r in (waxa_common.output_dir(), waxa_common.input_dir(), os.environ.get("WAXA_TEMP_DIR") or "")
                if r
            ]
            if allowed_roots and not any(target.is_relative_to(root) for root in allowed_roots):
                return web.json_response({"error": "forbidden"}, status=403)
        except Exception:  # noqa: BLE001
            return web.json_response({"error": "forbidden"}, status=403)
        return web.FileResponse(target)

    async def standalone_assets_list(request: web.Request) -> web.Response:
        kind = (request.query.get("kind") or "all").strip()
        q = (request.query.get("q") or request.query.get("search") or "").strip()
        try:
            limit = int(request.query.get("limit") or 200)
        except ValueError:
            limit = 200
        limit = max(1, min(limit, 5000))
        payload = await asyncio.to_thread(
            media_store.scan_local_media,
            None,
            kind=kind,
            query=q,
            limit=limit,
        )
        items = payload["items"]
        return web.json_response(
            {
                "items": items,
                "assets": items,
                "total": payload["total"],
                "has_more": payload["has_more"],
                "mode": "standalone",
            }
        )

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
        page = await asyncio.to_thread(
            media_store.scan_local_media,
            None,
            kind=kind,
            query=q,
            offset=offset,
            limit=limit,
        )
        assets = [_to_asset_item(it) for it in page["items"]]
        return web.json_response(
            {
                "assets": assets,
                "has_more": page["has_more"],
                "has_index": False,
                "total": page["total"],
                "mode": "standalone",
            },
            headers={"Cache-Control": "no-store"},
        )

    async def standalone_assets_stats(_request: web.Request) -> web.Response:
        page = await asyncio.to_thread(media_store.scan_local_media, None, limit=0)
        return web.json_response(page["counts"], headers={"Cache-Control": "no-store"})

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
        rel = (request.query.get("path") or "").strip()
        out_root = waxa_common.output_dir()
        target = media_store.resolve_local_path(out_root, rel)
        if target is None:
            return web.json_response({"error": "invalid_path"}, status=400)
        folders: list[dict[str, Any]] = []
        if os.path.isdir(target):
            try:
                for entry in sorted(os.scandir(target), key=lambda e: e.name.lower()):
                    if not entry.is_dir(follow_symlinks=False) or entry.name.startswith("."):
                        continue
                    try:
                        est = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if media_store._is_link_or_reparse(entry.path, est):
                        continue
                    if not media_store._inside_root(
                        os.path.realpath(out_root), os.path.realpath(entry.path)
                    ):
                        continue
                    clean_rel = rel.replace("\\", "/").strip("/")
                    if clean_rel:
                        child_rel = f"{clean_rel}/{entry.name}"
                        folders.append({"name": entry.name, "path": child_rel})
                    else:
                        folders.append({"name": entry.name, "path": entry.name})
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
        db_path = _assets_db()
        out_dir = waxa_common.output_dir()
        if db_path and out_dir and os.path.isdir(out_dir):
            import waxa_assets_mv
            import waxa_output_watcher

            stats = await asyncio.to_thread(
                waxa_output_watcher.reconcile_output_directory,
                db_path,
                out_dir,
            )
            if stats["inserted"] or stats["restored"]:
                idx = assets_query._index_path()
                roots = assets_query._mv_roots()
                if not await asyncio.to_thread(
                    waxa_assets_mv.try_sync_delta,
                    db_path,
                    idx,
                    roots,
                    assets_query.EXTENSION_GROUPS,
                ):
                    waxa_assets_mv.start_background(
                        db_path,
                        idx,
                        roots,
                        assets_query.EXTENSION_GROUPS,
                    )
            return web.json_response(
                {"ok": True, "started": True, **stats},
                headers={"Cache-Control": "no-store"},
            )
        page = await asyncio.to_thread(
            media_store.scan_local_media,
            None,
            kind="all",
            limit=0,
            force=True,
        )
        return web.json_response(
            {"ok": True, "started": True, "scanned": page["scanned"]},
            headers={"Cache-Control": "no-store"},
        )

    import json
    import sqlite3
    def _assets_db() -> str:
        path = waxa_common.assets_db_path()
        return path if path and os.path.isfile(path) else ""

    async def standalone_api_assets(request: web.Request) -> web.Response:
        db_path = _assets_db()
        if db_path:
            payload = await asyncio.to_thread(assets_query._query_sync, {"limit": request.query.get("limit") or "50"})
            return web.json_response(payload)
        try:
            limit = max(1, min(int(request.query.get("limit") or 50), 500))
        except ValueError:
            limit = 50
        try:
            offset = max(0, int(request.query.get("offset") or 0))
        except ValueError:
            offset = 0
        page = await asyncio.to_thread(
            media_store.scan_local_media,
            None,
            kind="all",
            offset=offset,
            limit=limit,
        )
        assets = [_to_asset_item(it) for it in page["items"]]
        return web.json_response(
            {
                "assets": assets,
                "total": page["total"],
                "has_more": page["has_more"],
                "mode": "standalone",
            }
        )

    def _sibling_ids(con: sqlite3.Connection, asset_id: str) -> list[str]:
        row = con.execute(
            "select lower(ac.path) from assets a join asset_contents ac on ac.id = a.content_id where a.id = ?",
            (asset_id,),
        ).fetchone()
        if not row or not row[0]:
            return [asset_id]
        sibs = [
            str(r[0])
            for r in con.execute(
                "select a.id from assets a join asset_contents ac on ac.id = a.content_id where lower(ac.path) = ?",
                (row[0],),
            ).fetchall()
        ]
        return list(dict.fromkeys([asset_id, *sibs]))

    def _read_comfy_asset(db_path: str, asset_id: str) -> dict[str, Any] | None:
        con = waxa_common.open_assets_ro(db_path, timeout=15)
        con.row_factory = sqlite3.Row
        try:
            row = con.execute(
                "select a.id, a.name, a.mime_type, a.created_at, a.user_metadata, a.system_metadata, "
                "ac.path, ac.size_bytes from assets a join asset_contents ac on ac.id = a.content_id where a.id = ?",
                (asset_id,),
            ).fetchone()
            if not row:
                return None
            sibs = _sibling_ids(con, asset_id)
            ph = ",".join("?" * len(sibs))
            tags: list[str] = []
            seen_tags: set[str] = set()
            for r in con.execute(f"select tag_name from asset_tags where asset_id in ({ph})", sibs).fetchall():
                t = str(r[0] or "").strip()
                if t and t != "missing" and t not in seen_tags:
                    seen_tags.add(t)
                    tags.append(t)
            try:
                user_meta = json.loads(row["user_metadata"] or "{}") or {}
            except (TypeError, ValueError):
                user_meta = {}
            if len(sibs) > 1:
                for sr in con.execute(f"select user_metadata from assets where id in ({ph})", sibs).fetchall():
                    try:
                        smeta = json.loads(sr["user_metadata"] or "{}") or {}
                    except (TypeError, ValueError):
                        smeta = {}
                    for k, v in smeta.items():
                        if v not in (None, "", {}) and k not in user_meta:
                            user_meta[k] = v
        finally:
            con.close()
        try:
            sys_meta = json.loads(row["system_metadata"] or "{}") or {}
        except (TypeError, ValueError):
            sys_meta = {}
        # Fallback title/description from linked storyboard shot if missing in asset user_metadata
        if not user_meta.get("waxa_title") or not user_meta.get("waxa_description"):
            try:
                with studio_db.connect() as sconn:
                    srow = sconn.execute(
                        f"select title, prompt from shots where asset_id in ({','.join('?' * len(sibs))}) "
                        "order by updated_at desc limit 1",
                        sibs,
                    ).fetchone()
                    if srow:
                        if not user_meta.get("waxa_title") and srow["title"] and not str(srow["title"]).startswith(("Clip ", "镜头 ", "空镜")):
                            user_meta["waxa_title"] = srow["title"]
                        if not user_meta.get("waxa_description") and srow["prompt"]:
                            user_meta["waxa_description"] = srow["prompt"]
            except Exception:  # noqa: BLE001
                pass
        path = row["path"] or ""
        return {
            "id": row["id"],
            "name": row["name"],
            "mime_type": row["mime_type"],
            "path": path,
            "size": row["size_bytes"],
            "created_at": row["created_at"],
            "tags": tags,
            "user_metadata": user_meta,
            "system_metadata": sys_meta,
            "preview_url": assets_query._preview_url(row["id"], path, row["mime_type"] or ""),
        }

    async def standalone_api_asset_detail(request: web.Request) -> web.Response:
        asset_id = (request.match_info.get("id") or "").strip()
        if not asset_id:
            return web.json_response({"error": "id_required"}, status=400)
        db_path = _assets_db()
        if db_path:
            item = await asyncio.to_thread(_read_comfy_asset, db_path, asset_id)
            if item is not None:
                return web.json_response(item)
        path = studio_db._resolve_asset_path(asset_id)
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

    async def standalone_api_asset_put(request: web.Request) -> web.Response:
        asset_id = (request.match_info.get("id") or "").strip()
        db_path = _assets_db()
        if not asset_id or not db_path:
            return web.json_response({"error": "not_supported"}, status=400)
        try:
            payload = await request.json()
        except Exception:
            return web.json_response({"error": "invalid_json"}, status=400)
        user_meta = payload.get("user_metadata")
        if not isinstance(user_meta, dict):
            return web.json_response({"error": "user_metadata_required"}, status=400)

        def _write() -> bool:
            con = sqlite3.connect(db_path, timeout=15)
            try:
                sibs = _sibling_ids(con, asset_id)
                ph = ",".join("?" * len(sibs))
                cur = con.execute(
                    f"update assets set user_metadata = ?, updated_at = datetime('now') where id in ({ph})",
                    [json.dumps(user_meta, ensure_ascii=False), *sibs],
                )
                con.commit()
                return cur.rowcount > 0
            finally:
                con.close()

        ok = await asyncio.to_thread(_write)
        if not ok:
            return web.json_response({"error": "not_found"}, status=404)
        await asyncio.to_thread(
            studio_db.sync_shot_attrs_from_asset,
            asset_id,
            title=str(user_meta["waxa_title"]) if "waxa_title" in user_meta else None,
            description=str(user_meta["waxa_description"]) if "waxa_description" in user_meta else None,
        )
        item = await asyncio.to_thread(_read_comfy_asset, db_path, asset_id)
        return web.json_response(item or {"id": asset_id, "user_metadata": user_meta})

    async def standalone_api_asset_tags_post(request: web.Request) -> web.Response:
        asset_id = (request.match_info.get("id") or "").strip()
        db_path = _assets_db()
        if not asset_id or not db_path:
            return web.json_response({"error": "not_supported"}, status=400)
        try:
            payload = await request.json()
        except Exception:
            return web.json_response({"error": "invalid_json"}, status=400)
        tags = [str(t).strip() for t in (payload.get("tags") or []) if str(t).strip()]

        def _add() -> None:
            con = sqlite3.connect(db_path, timeout=15)
            try:
                sibs = _sibling_ids(con, asset_id)
                for sid in sibs:
                    for tag in tags:
                        con.execute(
                            "insert or ignore into asset_tags (asset_id, tag_name, origin, added_at) "
                            "values (?, ?, 'manual', datetime('now'))",
                            (sid, tag),
                        )
                con.commit()
            finally:
                con.close()

        await asyncio.to_thread(_add)
        return web.json_response({"ok": True, "added": tags})

    async def standalone_api_asset_tags_delete(request: web.Request) -> web.Response:
        asset_id = (request.match_info.get("id") or "").strip()
        db_path = _assets_db()
        if not asset_id or not db_path:
            return web.json_response({"error": "not_supported"}, status=400)
        try:
            payload = await request.json()
        except Exception:
            return web.json_response({"error": "invalid_json"}, status=400)
        tags = [str(t).strip() for t in (payload.get("tags") or []) if str(t).strip()]

        def _del() -> None:
            con = sqlite3.connect(db_path, timeout=15)
            try:
                sibs = _sibling_ids(con, asset_id)
                ph = ",".join("?" * len(sibs))
                for tag in tags:
                    con.execute(f"delete from asset_tags where asset_id in ({ph}) and tag_name = ?", [*sibs, tag])
                con.commit()
            finally:
                con.close()

        await asyncio.to_thread(_del)
        return web.json_response({"ok": True, "removed": tags, "protected": []})

    async def standalone_api_asset_content(request: web.Request) -> web.Response:
        asset_id = (request.match_info.get("id") or "").strip()
        path = ""
        db_path = _assets_db()
        if asset_id and db_path:
            item = await asyncio.to_thread(_read_comfy_asset, db_path, asset_id)
            if item:
                path = item.get("path") or ""
        if not path and asset_id:
            path = studio_db._resolve_asset_path(asset_id)
        if not path or not os.path.isfile(path):
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    async def standalone_api_seed_status(_request: web.Request) -> web.Response:
        return web.json_response({"running": False, "state": "idle", "mode": "standalone"})

    async def standalone_assets_duplicates(_request: web.Request) -> web.Response:
        return web.json_response({"groups": [], "total": 0}, headers={"Cache-Control": "no-store"})

    async def standalone_assets_batches(_request: web.Request) -> web.Response:
        return web.json_response({"groups": [], "assets": 0}, headers={"Cache-Control": "no-store"})

    async def standalone_assets_index(_request: web.Request) -> web.Response:
        page = await asyncio.to_thread(
            media_store.scan_local_media,
            None,
            kind="all",
            limit=0,
            force=True,
        )
        return web.json_response(
            {"ok": True, "started": True, "scanned": page["scanned"]},
            headers={"Cache-Control": "no-store"},
        )

    async def standalone_assets_unsupported(_request: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": False,
                "error": "not_supported",
                "message": "该操作需要 ComfyUI 资产数据库；当前为只读本地目录模式。",
                "mode": "standalone",
            },
            headers={"Cache-Control": "no-store"},
        )

    async def standalone_providers(_request: web.Request) -> web.Response:
        return web.json_response({"providers": media_store.list_providers(), "mode": "standalone"})

    # Mount all Waxa Studio project routes
    app.router.add_get("/", index_redirect)
    app.router.add_get("/view", standalone_view)
    app.router.add_get("/api/view", standalone_view)
    app.router.add_get("/api/assets", standalone_api_assets)
    app.router.add_get("/api/assets/seed/status", standalone_api_seed_status)
    app.router.add_get("/api/assets/{id}", standalone_api_asset_detail)
    app.router.add_put("/api/assets/{id}", standalone_api_asset_put)
    app.router.add_post("/api/assets/{id}/tags", standalone_api_asset_tags_post)
    app.router.add_delete("/api/assets/{id}/tags", standalone_api_asset_tags_delete)
    app.router.add_get("/api/assets/{id}/content", standalone_api_asset_content)
    app.router.add_get("/waxa/media/file", standalone_media_file)
    app.router.add_get("/waxa/media/thumb", thumbs.media_thumb)
    app.router.add_get("/waxa/assets", assets_query.assets_page)
    app.router.add_get("/waxa/assets/", assets_query.assets_page)
    app.router.add_get("/waxa/assets/list", standalone_assets_list)

    if _assets_db():
        app.router.add_get("/waxa/assets/query", assets_query.query_assets)
        app.router.add_get("/waxa/assets/stats", assets_query.asset_stats)
        app.router.add_post("/waxa/assets/index", assets_query.index_start)
        app.router.add_get("/waxa/assets/index/status", assets_query.index_status)
        app.router.add_get("/waxa/assets/meta", assets_query.asset_meta)
        app.router.add_get("/waxa/assets/durations", assets_query.asset_durations)
        app.router.add_get("/waxa/assets/tags", assets_query.asset_tags)
        app.router.add_post("/waxa/assets/delete", assets_query.asset_delete)
        app.router.add_post("/waxa/assets/move", assets_query.asset_move)
        app.router.add_get("/waxa/assets/download", assets_query.asset_download)
        app.router.add_get("/waxa/assets/versions", assets_query.asset_versions)
        app.router.add_post("/waxa/assets/batch", assets_query.asset_batch)
        try:
            from assets_routes import asset_join_versions

            app.router.add_post("/waxa/assets/join_versions", asset_join_versions)
        except Exception as error:  # noqa: BLE001
            print(f"[waxa] join_versions route unavailable: {error}")
        app.router.add_get("/waxa/assets/batches", assets_query.asset_batches)
        app.router.add_get("/waxa/assets/duplicates", assets_query.asset_duplicates)
        app.router.add_post("/waxa/assets/duplicates/merge", assets_query.asset_merge_duplicates)
        app.router.add_get("/waxa/assets/folders", assets_query.asset_folders)
        app.router.add_get("/waxa/assets/colors/status", assets_query.asset_colors_status)
        app.router.add_post("/waxa/assets/scan", standalone_assets_scan)
    else:
        app.router.add_get("/waxa/assets/query", standalone_assets_query)
        app.router.add_get("/waxa/assets/stats", standalone_assets_stats)
        app.router.add_post("/waxa/assets/index", standalone_assets_index)
        app.router.add_get("/waxa/assets/tags", standalone_assets_tags)
        app.router.add_get("/waxa/assets/durations", standalone_assets_durations)
        app.router.add_get("/waxa/assets/versions", standalone_assets_versions)
        app.router.add_get("/waxa/assets/index/status", standalone_assets_index_status)
        app.router.add_get("/waxa/assets/folders", standalone_assets_folders)
        app.router.add_get("/waxa/assets/meta", standalone_assets_meta)
        app.router.add_get("/waxa/assets/duplicates", standalone_assets_duplicates)
        app.router.add_post(
            "/waxa/assets/duplicates/merge", standalone_assets_unsupported
        )
        app.router.add_get("/waxa/assets/batches", standalone_assets_batches)
        app.router.add_post("/waxa/assets/delete", standalone_assets_unsupported)
        app.router.add_post("/waxa/assets/move", standalone_assets_unsupported)
        app.router.add_post("/waxa/assets/batch", standalone_assets_unsupported)
        app.router.add_post("/waxa/assets/join_versions", standalone_assets_unsupported)
        app.router.add_get("/waxa/assets/download", standalone_assets_unsupported)
        app.router.add_post("/waxa/assets/scan", standalone_assets_scan)

    # Tool routes used by the asset and project pages.  These used to be
    # registered only by ComfyUI's PromptServer, so standalone answered 404.
    app.router.add_get("/waxa/organize/config", organize.get_config)
    app.router.add_post("/waxa/organize/config", organize.save_config)
    app.router.add_post("/waxa/organize/preview", organize.preview)
    app.router.add_post("/waxa/organize/run", organize.run_now)
    app.router.add_post("/waxa/organize/file", organize.organize_one)
    app.router.add_post("/waxa/montage", montage.compose)
    app.router.add_post("/waxa/video/probe", stitch.probe)
    app.router.add_post("/waxa/video/stitch", stitch.stitch)
    app.router.add_get("/waxa/video/progress", stitch.progress)
    app.router.add_post("/waxa/video/project", stitch.project)

    # Older standalone clients wrapped these paths with an extra /api prefix.
    # Keep both spellings working so a cached page does not fail with 404.
    for civitai_prefix in ("", "/api"):
        app.router.add_get(
            f"{civitai_prefix}/waxa/civitai/settings", civitai_publish.settings_get
        )
        app.router.add_post(
            f"{civitai_prefix}/waxa/civitai/settings", civitai_publish.settings_post
        )
        app.router.add_post(
            f"{civitai_prefix}/waxa/civitai/whoami", civitai_publish.whoami
        )
        app.router.add_post(
            f"{civitai_prefix}/waxa/civitai/publish", civitai_publish.publish
        )
    app.router.add_get("/waxa/publish/settings", publish_targets.settings_get)
    app.router.add_post("/waxa/publish/settings", publish_targets.settings_post)
    app.router.add_get("/waxa/settings/general", publish_targets.general_settings_get)
    app.router.add_post("/waxa/settings/general", publish_targets.general_settings_post)
    app.router.add_post("/waxa/publish/piclist/heartbeat", publish_targets.piclist_heartbeat)
    app.router.add_post("/waxa/publish/piclist/upload", publish_targets.piclist_upload)
    app.router.add_get("/waxa/providers", standalone_providers)

    prefix = projects.ROUTE_PREFIX
    app.router.add_get("/waxa", projects.projects_page)
    app.router.add_get("/waxa/tools", projects.projects_page)
    app.router.add_get("/waxa/tools/", projects.projects_page)
    app.router.add_get("/waxa/tools/list", projects.tools_list)
    app.router.add_post("/waxa/tools/settings", projects.tools_settings_post)
    app.router.add_post("/waxa/tools/scan", projects.tools_scan_post)
    app.router.add_post("/waxa/tools/save", projects.tools_save_post)
    app.router.add_post("/waxa/tools/reorder", projects.tools_reorder_post)
    app.router.add_post("/waxa/tools/delete", projects.tools_delete_post)
    app.router.add_get("/waxa/tools/cover", projects.tools_cover_get)
    app.router.add_get("/waxa/tools/lora_cover", projects.tools_lora_cover_get)
    app.router.add_get("/waxa/tools/loras", projects.tools_loras_list)
    app.router.add_post("/waxa/tools/loras/scan", projects.tools_loras_scan_post)
    app.router.add_get("/waxa/tools/bindings", projects.tools_bindings_get)
    app.router.add_post("/waxa/tools/bindings", projects.tools_bindings_post)
    app.router.add_get("/waxa/tools/resolve", projects.tools_resolve_get)
    app.router.add_get(f"{prefix}/asset_recipes", projects.asset_recipes_get)
    app.router.add_post(f"{prefix}/asset_recipes", projects.asset_recipes_post)
    app.router.add_get("/waxa/settings", projects.projects_page)
    app.router.add_get("/waxa/settings/", projects.projects_page)
    app.router.add_get("/waxa/inspirations", projects.inspirations_list)
    app.router.add_get("/waxa/inspirations/", projects.inspirations_list)
    app.router.add_post("/waxa/inspirations", projects.inspirations_create)
    app.router.add_post("/waxa/inspirations/delete", projects.inspirations_delete)
    app.router.add_post("/waxa/inspirations/promote", projects.inspirations_promote)
    app.router.add_post("/waxa/create/interpret", projects.create_interpret)
    app.router.add_get(prefix, projects.projects_page)
    app.router.add_get(f"{prefix}/", projects.projects_page)
    app.router.add_get(f"{prefix}/list", projects.projects_list)
    app.router.add_get(f"{prefix}/choices", projects.project_choices)
    app.router.add_get(f"{prefix}/episode_choices", projects.episode_choices)
    app.router.add_get(f"{prefix}/asset_choices", projects.studio_asset_choices)
    app.router.add_get(f"{prefix}/audio_choices", projects.studio_audio_choices)
    app.router.add_get(f"{prefix}/get", projects.project_get)
    app.router.add_get(f"{prefix}/summary", projects.project_summary)
    app.router.add_get(f"{prefix}/plan", projects.project_plan)
    app.router.add_post(f"{prefix}/create", projects.project_create)
    app.router.add_post(f"{prefix}/update", projects.project_update)
    app.router.add_post(f"{prefix}/episodes", projects.project_episodes)
    app.router.add_post(f"{prefix}/shots", projects.project_shots)
    app.router.add_post(f"{prefix}/assets", projects.project_studio_assets)
    app.router.add_post(f"{prefix}/upload_studio_asset", projects.project_upload_studio_asset)
    app.router.add_post(f"{prefix}/audio_cues", projects.project_audio_cues)
    app.router.add_post(f"{prefix}/import_script", projects.project_import_script)
    app.router.add_post(f"{prefix}/documents", projects.project_documents)
    app.router.add_post(f"{prefix}/cuts", projects.project_cuts)
    app.router.add_post(f"{prefix}/clips", projects.project_add_clips)
    app.router.add_post(f"{prefix}/sync_dir", projects.project_sync_dir)
    app.router.add_post(f"{prefix}/reconcile", projects.project_reconcile)
    app.router.add_post(f"{prefix}/export", projects.project_export)
    app.router.add_delete(f"{prefix}/delete", projects.project_delete)
    app.router.add_get("/waxa/static/{tail:.*}", assets_query.assets_static)
    return app


def _url_host(host: str) -> str:
    value = str(host or "").strip()
    if ":" in value and not value.startswith("[") and not value.endswith("]"):
        return f"[{value}]"
    return value


def startup_urls(host: str, port: int) -> dict[str, str]:
    """Return URLs a user can actually open for a given bind address.

    Binding to ``0.0.0.0``/``::`` is not itself a browsable address.  Reuse the
    LAN address ranking from the pairing page instead of printing the wildcard
    host or relying on internet reachability (the old UDP probe to 8.8.8.8
    failed on offline LANs).
    """

    bind = str(host or "0.0.0.0").strip()
    port_num = int(port)
    urls: dict[str, str] = {}
    if bind in {"0.0.0.0", "::", "[::]", ""}:
        urls["local"] = f"http://127.0.0.1:{port_num}/waxa"
        lan_ip = ""
        try:
            lan_ip = str(waxa_security._detect_lan_ip() or "").strip()
        except Exception:  # noqa: BLE001
            lan_ip = ""
        if lan_ip:
            urls["lan"] = f"http://{_url_host(lan_ip)}:{port_num}/waxa"
    else:
        urls["bind"] = f"http://{_url_host(bind)}:{port_num}/waxa"
    return urls


def _running_comfy_dir_flag(flag_name: str) -> Path | None:
    """Read a directory CLI flag (e.g. ``--user-directory``, ``--output-directory``) from a running ComfyUI process."""
    try:
        if os.name == "nt":
            out = subprocess.run(
                [
                    "powershell", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Select-Object -ExpandProperty CommandLine",
                ],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            lines = out.stdout.splitlines() if out.returncode == 0 else []
            if not lines:
                out2 = subprocess.run(
                    ["wmic", "process", "where", "name='python.exe'", "get", "CommandLine"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                lines = out2.stdout.splitlines()
        else:
            lines = []
            for pid in os.listdir("/proc"):
                if not pid.isdigit():
                    continue
                try:
                    raw = Path("/proc", pid, "cmdline").read_bytes()
                except OSError:
                    continue
                lines.append(raw.replace(b"\0", b" ").decode(errors="ignore"))
        pat = re.compile(rf"{re.escape(flag_name)}(?:=|\s+)(?:\"([^\"]+)\"|([^\s]+))")
        for line in lines:
            if flag_name not in line:
                continue
            if "main.py" not in line and "comfyui" not in line.lower():
                continue
            match = pat.search(line)
            if match:
                val = (match.group(1) or match.group(2) or "").strip()
                if val:
                    cand = Path(val)
                    if cand.is_dir():
                        return cand
    except Exception:  # noqa: BLE001 - detection is best-effort
        return None
    return None


def _running_comfy_user_dir() -> Path | None:
    """Read the ``--user-directory`` from a running ComfyUI process, if any."""
    return _running_comfy_dir_flag("--user-directory")


def _detect_output_dir(plugin_dir: Path, user_dir: str | None) -> str | None:
    """Locate the active ComfyUI output directory when ``--output-dir`` is omitted."""
    running = _running_comfy_dir_flag("--output-directory")
    if running is not None:
        return str(running)
    comfy_root = plugin_dir.parents[1] if plugin_dir.parent.name == "custom_nodes" else None
    if comfy_root is None:
        return None
    candidates: list[Path] = []
    for p in (comfy_root / "output", comfy_root.parent / "Output", comfy_root.parent / "output"):
        if p.is_dir() and p not in candidates:
            candidates.append(p)
    if not candidates:
        return None
    if len(candidates) == 1:
        return str(candidates[0])
    # Multiple output directories exist (e.g. default ComfyUI/output vs sibling D:\AI\Output):
    # prefer whichever actually holds paths recorded in waxa_studio.db.
    if user_dir:
        db_cand = Path(user_dir) / "default" / "comfyui-waxa-tools" / "waxa_studio.db"
        if db_cand.is_file():
            try:
                import sqlite3
                with sqlite3.connect(f"{db_cand.as_uri()}?mode=ro", uri=True, timeout=2) as con:
                    sample = [
                        Path(str(r[0])).resolve()
                        for r in con.execute("SELECT path FROM asset_paths WHERE path != '' LIMIT 40").fetchall()
                    ]
                if sample:
                    best = max(
                        candidates,
                        key=lambda root: sum(1 for sp in sample if sp.is_relative_to(root.resolve())),
                    )
                    if any(sp.is_relative_to(best.resolve()) for sp in sample):
                        return str(best)
            except Exception:  # noqa: BLE001
                pass
    return str(candidates[0])


def _detect_user_dir(plugin_dir: Path) -> str | None:
    """Locate the ComfyUI user directory holding the shared config and databases.

    A directory matches when it carries any known marker: ``comfyui.db``,
    ``waxa_studio_auth.json``, or ``default/comfyui-waxa-tools/waxa_studio.db``.
    Candidates are the checkout's own ``user/default``, sibling checkout
    directories, and the running ComfyUI process's ``--user-directory``.
    """
    comfy_root = plugin_dir.parents[1] if plugin_dir.parent.name == "custom_nodes" else None
    candidates: list[Path] = []
    if comfy_root is not None:
        candidates.append(comfy_root / "user" / "default")
        try:
            for sibling in comfy_root.parent.iterdir():
                if sibling.is_dir() and sibling != comfy_root:
                    candidates.append(sibling)
        except OSError:
            pass
    running = _running_comfy_user_dir()
    if running is not None:
        candidates.append(running)

    def score(path: Path) -> int:
        if not path.is_dir():
            return -1
        hits = 0
        if (path / "comfyui.db").is_file():
            hits += 1
        if (path / "waxa_studio_auth.json").is_file():
            hits += 1
        if (path / "default" / "comfyui-waxa-tools" / "waxa_studio.db").is_file():
            hits += 1
        return hits

    best: tuple[int, float, Path] | None = None
    for cand in candidates:
        hits = score(cand)
        if hits <= 0:
            continue
        try:
            mtime = cand.stat().st_mtime
        except OSError:
            mtime = 0.0
        if best is None or hits > best[0] or (hits == best[0] and mtime > best[1]):
            best = (hits, mtime, cand)
    return str(best[2]) if best is not None else None


def main() -> None:
    def _env_port() -> int:
        try:
            value = int(str(os.environ.get("WAXA_PORT") or "8199").strip())
        except ValueError:
            return 8199
        return value if 1 <= value <= 65535 else 8199

    parser = argparse.ArgumentParser(description="Waxa Studio Standalone Server")
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Bind host (default 0.0.0.0 for LAN access; access requires the security code or QR pairing).",
    )
    parser.add_argument("--port", type=int, default=_env_port())
    parser.add_argument("--output-dir", default="", help="Root media directory to index and save outputs.")
    parser.add_argument("--db", default="", help="Path to waxa_studio.db SQLite file.")
    parser.add_argument("--user-dir", default="", help="ComfyUI/Waxa user directory (holds comfyui.db, settings, flags).")
    parser.add_argument("--assets-db", default="", help="Optional path to comfyui.db assets database.")
    parser.add_argument("--comfyui-url", default="http://127.0.0.1:8188", help="Optional ComfyUI backend URL.")
    args = parser.parse_args()

    # A standard ComfyUI checkout needs no wrapper arguments at all: derive
    # the sibling output/user directories when they exist, while explicit
    # arguments and environment variables always win.
    plugin_dir = Path(__file__).resolve().parent
    comfy_root = plugin_dir.parents[1] if plugin_dir.parent.name == "custom_nodes" else None
    if comfy_root is not None:
        if (
            not args.user_dir
            and not os.environ.get("WAXA_USER_DIR")
            and not os.environ.get("WAXA_STUDIO_DB")
        ):
            detected = _detect_user_dir(plugin_dir)
            if detected:
                os.environ["WAXA_USER_DIR"] = detected
        if not args.output_dir and not os.environ.get("WAXA_OUTPUT_DIR"):
            detected_out = _detect_output_dir(plugin_dir, os.environ.get("WAXA_USER_DIR"))
            if detected_out:
                os.environ["WAXA_OUTPUT_DIR"] = detected_out
        if not os.environ.get("WAXA_INPUT_DIR"):
            running_in = _running_comfy_dir_flag("--input-directory")
            if running_in is not None:
                os.environ["WAXA_INPUT_DIR"] = str(running_in)

    if args.output_dir:
        os.environ["WAXA_OUTPUT_DIR"] = os.path.abspath(args.output_dir)
    if args.db:
        db_abs = os.path.abspath(args.db)
        os.environ["WAXA_STUDIO_DB"] = db_abs
        if not args.user_dir:
            p = Path(db_abs).resolve()
            if p.parent.name == "comfyui-waxa-tools" and p.parent.parent.name == "default":
                os.environ["WAXA_USER_DIR"] = str(p.parent.parent.parent)
    if args.user_dir:
        os.environ["WAXA_USER_DIR"] = os.path.abspath(args.user_dir)
    if args.assets_db:
        os.environ["WAXA_ASSETS_DB"] = os.path.abspath(args.assets_db)
    else:
        studio_env = os.environ.get("WAXA_STUDIO_DB")
        if studio_env and not os.environ.get("WAXA_USER_DIR"):
            studio_path = Path(studio_env).resolve()
            if (
                studio_path.parent.name == "comfyui-waxa-tools"
                and studio_path.parent.parent.name == "default"
            ):
                os.environ["WAXA_USER_DIR"] = str(studio_path.parent.parent.parent)
        if os.environ.get("WAXA_USER_DIR") and not os.environ.get("WAXA_ASSETS_DB"):
            candidate_assets = os.path.join(os.environ["WAXA_USER_DIR"], "comfyui.db")
            if os.path.isfile(candidate_assets):
                os.environ["WAXA_ASSETS_DB"] = candidate_assets
    if args.comfyui_url:
        os.environ["WAXA_COMFYUI_URL"] = args.comfyui_url

    app = create_standalone_app()
    import threading
    import assets_query
    import studio_tools
    import waxa_assets_mv
    import waxa_common
    import waxa_output_watcher

    threading.Thread(target=studio_tools.startup_auto_scan, daemon=True).start()

    db_path = waxa_common.assets_db_path()
    out_dir = waxa_common.output_dir()
    if db_path and os.path.isfile(db_path) and out_dir and os.path.isdir(out_dir):
        def _sync_mv_after_ingest() -> None:
            try:
                idx = assets_query._index_path()
                roots = assets_query._mv_roots()
                if not waxa_assets_mv.try_sync_delta(
                    db_path, idx, roots, assets_query.EXTENSION_GROUPS
                ):
                    waxa_assets_mv.start_background(
                        db_path, idx, roots, assets_query.EXTENSION_GROUPS
                    )
            except Exception:  # noqa: BLE001
                pass

        waxa_output_watcher.start_output_watcher(
            db_path,
            out_dir,
            index_path=assets_query._index_path(),
            debounce_seconds=1.8,
            on_ingested=_sync_mv_after_ingest,
        )

        async def _stop_watchers(_app: web.Application) -> None:
            waxa_output_watcher.stop_all_watchers()

        app.on_cleanup.append(_stop_watchers)
    security = app.get(waxa_security.STATE_KEY)
    if isinstance(security, waxa_security.WaxaSecurity):
        code = security.manager.ensure_initialized()
        print(f"[Waxa Studio] Access code: {code}")
    urls = startup_urls(args.host, args.port)
    if "local" in urls:
        print(f"[Waxa Studio] Local: {urls['local']}")
    if "lan" in urls:
        print(f"[Waxa Studio] LAN:   {urls['lan']}")
    if "bind" in urls:
        print(f"[Waxa Studio] Standalone server running at {urls['bind']}")
    web.run_app(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
