"""aiohttp handlers and route registration for the Waxa asset browser (A2 split)."""
from __future__ import annotations

import asyncio
import os
import sqlite3
import time

from aiohttp import web

try:
    from . import waxa_version
except ImportError:  # standalone top-level import
    import waxa_version  # type: ignore


def _common():
    try:
        from . import waxa_common
    except ImportError:  # standalone top-level import
        import waxa_common  # type: ignore
    return waxa_common


def _q():
    try:
        from . import assets_query
    except ImportError:  # standalone top-level import
        import assets_query  # type: ignore
    return assets_query


_ROUTES_REGISTERED = False

#: Sidecar database, next to ComfyUI's own DB in the user directory.


async def asset_batches(request: web.Request) -> web.Response:
    query = request.query
    try:
        min_size = int(query.get("min") or 2)
        limit = int(query.get("limit") or 4000)
    except ValueError:
        return web.json_response({"error": "invalid_query"}, status=400)
    try:
        report = await asyncio.to_thread(
            _q()._batches_sync,
            min_size=min_size,
            since=query.get("since") or None,
            limit=limit,
        )
    except sqlite3.Error as error:
        return _common().internal_error_response(
            error, code="read_failed", public="批次信息读取失败，请稍后重试。", status=500
        )
    return web.json_response(report, headers={"Cache-Control": "no-store"})





async def query_assets(request: web.Request) -> web.Response:
    params = {key: request.query.get(key, "") for key in request.query}
    try:
        payload = await asyncio.to_thread(_q()._query_sync, params)
    except Exception as error:  # noqa: BLE001 - report, never 500 the loop
        return _common().internal_error_response(
            error, code="query_failed", public="资产查询失败，请稍后重试。", status=500
        )
    if payload.get("error") == "index_missing":
        return web.json_response(payload, status=409)
    return web.json_response(payload, headers={"Cache-Control": "no-store"})




async def asset_stats(_request: web.Request) -> web.Response:
    try:
        payload = await asyncio.to_thread(_q()._stats_sync)
    except Exception as error:  # noqa: BLE001 - a missing index just means no numbers
        _common().log_exception("stats", error)
        return web.json_response(
            {"error": "stats_failed", "message": "统计信息暂不可用。"}, status=200
        )
    return web.json_response(payload, headers={"Cache-Control": "no-store"})




async def index_start(_request: web.Request) -> web.Response:
    started = _q()._start_index()
    status = await asyncio.to_thread(_q()._index_status)
    return web.json_response(
        {"started": started, "status": status},
        status=202 if started else 409,
    )




async def index_status(_request: web.Request) -> web.Response:
    status = await asyncio.to_thread(_q()._index_status)
    return web.json_response(status, headers={"Cache-Control": "no-store"})




async def asset_durations(request: web.Request) -> web.Response:
    raw = request.query.get("ids") or ""
    ids = [part.strip() for part in raw.split(",") if part.strip()]
    data = await asyncio.to_thread(_q()._durations_for_asset_ids, ids)
    return web.json_response({"durations": data}, headers={"Cache-Control": "no-store"})




async def asset_meta(request: web.Request) -> web.Response:
    asset_id = request.query.get("id", "")
    light = request.query.get("light") in {"1", "true"}
    try:
        payload = await asyncio.to_thread(_q()._meta_sync, asset_id, light)
    except Exception as error:  # noqa: BLE001 - report, never 500 the loop
        return _common().internal_error_response(
            error, code="meta_failed", public="资产详情读取失败，请稍后重试。", status=500
        )
    if payload is None:
        return web.json_response({"error": "asset_not_found"}, status=404)
    return web.json_response(payload, headers={"Cache-Control": "no-store"})




async def asset_tags(request: web.Request) -> web.Response:
    try:
        limit = max(1, min(500, int(request.query.get("limit") or 200)))
    except ValueError:
        limit = 200
    try:
        payload = await asyncio.to_thread(_q()._tags_sync, limit)
    except Exception as error:  # noqa: BLE001 - autocomplete must not break the UI
        _common().log_exception("tags", error)
        return web.json_response({"tags": [], "error": "tags_unavailable"}, status=200)
    return web.json_response(payload, headers={"Cache-Control": "no-store"})




async def asset_delete(request: web.Request) -> web.Response:
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        return web.json_response({"error": "invalid_json"}, status=400)
    if not isinstance(payload, dict):
        return web.json_response({"error": "invalid_json"}, status=400)
    asset_id = str(payload.get("id") or "")
    if not asset_id:
        return web.json_response({"error": "id_required"}, status=400)
    delete_file = bool(payload.get("delete_file"))
    try:
        result = await asyncio.to_thread(_q()._delete_sync, asset_id, delete_file)
    except Exception as error:  # noqa: BLE001 - report, never 500 the loop
        return _common().internal_error_response(
            error, code="delete_failed", public="删除失败，请稍后重试。", status=500
        )
    if result.get("error") == "asset_not_found":
        return web.json_response(result, status=404)
    if result.get("error") == "forbidden":
        return web.json_response(result, status=403)
    # No rescan here: the record is already gone, so a full walk of output /
    # input / temp would only make every open tab drop and reload its asset
    # list. ComfyUI's next scan settles any leftover content row.
    return web.json_response(result, headers={"Cache-Control": "no-store"})




async def asset_move(request: web.Request) -> web.Response:
    """Batch move: ``{ids: [...], folder: "relative/to/root"}``.

    One failure must not stop the others, so a partial result is a success with
    counts; the browser turns those into a toast.
    """
    try:
        payload = await request.json()
    except ValueError:
        return web.json_response({"error": "invalid_json"}, status=400)
    ids = payload.get("ids") if isinstance(payload, dict) else None
    if not isinstance(ids, list) or not ids:
        return web.json_response({"error": "ids_required"}, status=400)
    folder = str(payload.get("folder") or "")
    if _q()._safe_folder(folder) is None:
        return web.json_response({"error": "invalid_folder"}, status=400)

    result = await asyncio.to_thread(
        _q()._move_batch_sync, [str(asset_id) for asset_id in ids], folder
    )
    return web.json_response(result, headers={"Cache-Control": "no-store"})




async def asset_download(request: web.Request) -> web.Response:
    """Pack the requested assets into one zip and hand it to the browser."""
    raw = request.query.get("ids") or ""
    ids = [part for part in raw.split(",") if part]
    if not ids:
        return web.json_response({"error": "ids_required"}, status=400)
    result = await asyncio.to_thread(_q()._zip_sync, ids[:500])
    if result.get("error"):
        status = 404 if result["error"] in {"nothing_to_pack", "asset_not_found"} else 500
        return web.json_response(result, status=status)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    response = web.FileResponse(
        result["path"],
        headers={
            "Content-Type": "application/zip",
            "Content-Disposition": f'attachment; filename="waxa-{stamp}.zip"',
            "Cache-Control": "no-store",
        },
    )
    # The file has to outlive the response, not the request: drop it a few
    # minutes later so a slow download is not truncated.
    asyncio.get_running_loop().call_later(
        300, lambda path=result["path"]: os.path.exists(path) and os.remove(path)
    )
    return response




async def asset_versions(request: web.Request) -> web.Response:
    """One asset's version strip, or many at once with ``ids=a,b,c``.

    The project editor needs a strip for every clip it draws; asking 57 times
    costs more in latency than the lookups themselves.
    """
    batch = request.query.get("ids") or ""
    if batch:
        wanted = [text.strip() for text in batch.split(",") if text.strip()][:200]
        try:
            out = await asyncio.to_thread(_q()._versions_batch_sync, wanted)
        except Exception:  # noqa: BLE001 - one bad id must not sink the strip
            out = {asset_id: {"set": None, "versions": []} for asset_id in wanted}
        return web.json_response({"versions": out}, headers={"Cache-Control": "no-store"})

    asset_id = request.query.get("id") or ""
    if not asset_id:
        return web.json_response({"error": "id_required"}, status=400)
    try:
        payload = await asyncio.to_thread(_q()._versions_sync, asset_id)
    except Exception as error:  # noqa: BLE001 - a strip is not worth a 500
        _common().log_exception("versions", error)
        return web.json_response({"set": None, "versions": [], "error": "versions_unavailable"})
    return web.json_response(payload, headers={"Cache-Control": "no-store"})




async def asset_batch(request: web.Request) -> web.Response:
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        payload = None
    if not isinstance(payload, dict):
        return web.json_response({"error": "invalid_json"}, status=400)
    try:
        result, status = await asyncio.to_thread(_q()._asset_batch_sync, payload)
    except Exception as error:  # noqa: BLE001 - report, never 500 the loop
        return _common().internal_error_response(
            error, code="batch_failed", public="批量操作失败，请稍后重试。", status=500
        )
    return web.json_response(result, status=status, headers={"Cache-Control": "no-store"})




async def asset_join_versions(request: web.Request) -> web.Response:
    """Join arbitrary asset ids into one waxa_version set (timeline etc.)."""
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        payload = None
    if not isinstance(payload, dict):
        return web.json_response({"ok": False, "error": "invalid_json"}, status=400)
    ids = payload.get("ids")
    if not isinstance(ids, list):
        return web.json_response({"ok": False, "error": "ids_required"}, status=400)
    try:
        try:
            from . import studio_db
        except ImportError:  # standalone top-level import
            import studio_db  # type: ignore

        result = await asyncio.to_thread(
            studio_db.join_asset_versions,
            [str(x) for x in ids][:200],
            str(payload.get("main_id") or ""),
        )
    except Exception as error:  # noqa: BLE001
        return _common().internal_error_response(
            error, code="join_versions_failed", public="合并版本失败，请稍后重试。", status=500
        )
    status = 200 if result.get("ok") else 400
    return web.json_response(result, status=status, headers={"Cache-Control": "no-store"})


async def asset_duplicates(_request: web.Request) -> web.Response:
    """How many records the merge would fold in; cheap enough to poll."""
    try:
        payload = await asyncio.to_thread(_q()._duplicates_report)
    except Exception as error:  # noqa: BLE001 - a count must not break the panel
        _common().log_exception("duplicates", error)
        return web.json_response({"groups": 0, "records": 0, "error": "duplicates_unavailable"})
    return web.json_response(payload, headers={"Cache-Control": "no-store"})




async def asset_merge_duplicates(_request: web.Request) -> web.Response:
    try:
        result = await asyncio.to_thread(_q()._merge_duplicate_records)
    except Exception as error:  # noqa: BLE001 - report, never 500 the loop
        return _common().internal_error_response(
            error, code="merge_failed", public="合并失败，请稍后重试。", status=500
        )
    if result.get("error"):
        status = 500 if result["error"] != "assets_unavailable" else 409
        return web.json_response(result, status=status)
    return web.json_response(result, headers={"Cache-Control": "no-store"})




async def asset_folders(request: web.Request) -> web.Response:
    payload = await asyncio.to_thread(
        _q()._folders_sync,
        request.query.get("root", "output"),
        request.query.get("path", ""),
        request.query.get("all") in {"1", "true"},
    )
    return web.json_response(payload, headers={"Cache-Control": "no-store"})




STANDALONE_PAGE = """<!doctype html>
<html lang="zh-CN" data-waxa-auth-client="1">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta name="waxa-version" content="__WAXA_VERSION__">
<title>Waxa 管理器</title>
<link rel="icon" href="/waxa/static/waxa-nav-home-fill.svg">
<script>
(function(){try{var m=localStorage.getItem("waxa_theme_mode")||"dark";if(m==="system"){m=window.matchMedia&&window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light";}document.documentElement.setAttribute("data-waxa-theme",m==="light"?"light":"dark");}catch(e){}})();
</script>
<link rel="stylesheet" href="/waxa/static/waxa_assets_v026.css?v=__WAXA_VERSION__">
<style>
    html, body { height: 100%; }
    :root { color-scheme: dark; }
    :root[data-waxa-theme="light"] { color-scheme: light; }
    body {
        margin: 0;
        background: #1b1b1b;
        color: #e8e8e8;
        font: 13px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif;
        /* Everything scrolls inside the manager; a page-level gutter would just
           shift the layout and add a second scrollbar. */
        overflow: hidden;
    }
    :root[data-waxa-theme="light"] body {
        background: #ffffff;
        color: #1d1d1f;
    }
</style>
<script src="/waxa/static/waxa_auth_client_v081.js?v=__WAXA_VERSION__"></script>
</head>
<body>
<script type="module" src="/waxa/static/waxa_assets_page_v026.js?v=__WAXA_VERSION__"></script>
</body>
</html>
"""




async def assets_page(request: web.Request) -> web.Response:
    """Serve the asset manager as a page of its own.

    Refreshing this URL only reloads this document, not ComfyUI's single page
    app, which is the difference between a sub-second reload and a full boot.
    """
    return web.Response(
        text=waxa_version.render_page(STANDALONE_PAGE),
        content_type="text/html",
        headers={"Cache-Control": "no-store"},
    )




def _web_directory() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")




async def assets_static(request: web.Request) -> web.Response:
    """Serve the page's own module and stylesheet, always revalidated.

    ``routes.static`` lets the browser hold on to the files on a heuristic, so
    a stylesheet fix could sit unread in the cache until the tab was forced to
    reload. ``no-cache`` keeps the ETag revalidation (304s stay cheap) while
    guaranteeing the next load sees the current file.
    """
    web_dir = os.path.realpath(_web_directory())
    tail = request.match_info.get("tail", "")
    target = os.path.realpath(os.path.join(web_dir, tail))
    try:
        inside = os.path.commonpath([web_dir, target]) == web_dir
    except ValueError:
        inside = False
    if not inside or not os.path.isfile(target):
        raise web.HTTPNotFound()
    return web.FileResponse(target, headers={"Cache-Control": "no-cache"})




async def asset_scan_output(_request: web.Request) -> web.Response:
    """Trigger ComfyUI's background asset seeder for the output root."""
    try:
        from app.assets.seeder import asset_seeder
    except Exception as error:  # noqa: BLE001
        return _common().internal_error_response(
            error, code="scan_unavailable", public="当前 ComfyUI 版本不支持后台扫描。", status=500
        )
    try:
        started = bool(asset_seeder.start(roots=("output",)))
    except Exception as error:  # noqa: BLE001
        return _common().internal_error_response(
            error, code="scan_failed", public="后台扫描启动失败，请稍后重试。", status=500
        )
    return web.json_response({"ok": True, "started": started}, headers={"Cache-Control": "no-store"})




async def asset_colors_status(_request: web.Request) -> web.Response:
    try:
        try:
            from . import waxa_colors
        except ImportError:
            import waxa_colors  # type: ignore

        status = await asyncio.to_thread(
            waxa_colors.color_index_status, _q()._index_path()
        )
        return web.json_response(status, headers={"Cache-Control": "no-store"})
    except Exception as error:  # noqa: BLE001
        return _common().internal_error_response(
            error, code="color_status_failed", public="获取色彩索引状态失败。", status=500
        )


def register_routes() -> None:
    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED or os.environ.get("WAXA_DISABLE_ROUTES") == "1":
        return
    try:
        from server import PromptServer
    except Exception as error:  # noqa: BLE001 - only reached outside ComfyUI
        print(f"[waxa-tools] asset query routes not registered: {error}")
        return
    instance = getattr(PromptServer, "instance", None)
    if instance is None:
        return
    routes = getattr(instance, "routes", None)
    if routes is None:
        return
    routes.get("/waxa/assets")(assets_page)
    routes.get("/waxa/assets/")(assets_page)
    # The page pulls its module and stylesheet from here instead of the
    # /extensions mount, so it can be loaded outside ComfyUI's app shell.
    web_dir = _web_directory()
    if os.path.isdir(web_dir):
        try:
            routes.get("/waxa/static/{tail:.*}")(assets_static)
        except Exception as error:  # noqa: BLE001 - route already mounted
            print(f"[waxa-tools] /waxa/static not mounted: {error}")
    routes.get("/waxa/assets/query")(query_assets)
    routes.get("/waxa/assets/stats")(asset_stats)
    routes.post("/waxa/assets/index")(index_start)
    routes.get("/waxa/assets/index/status")(index_status)
    routes.get("/waxa/assets/meta")(asset_meta)
    routes.get("/waxa/assets/durations")(asset_durations)
    routes.get("/waxa/assets/tags")(asset_tags)
    routes.post("/waxa/assets/delete")(asset_delete)
    routes.post("/waxa/assets/move")(asset_move)
    routes.get("/waxa/assets/download")(asset_download)
    routes.get("/waxa/assets/versions")(asset_versions)
    routes.post("/waxa/assets/batch")(asset_batch)
    routes.post("/waxa/assets/join_versions")(asset_join_versions)
    routes.get("/waxa/assets/batches")(asset_batches)
    routes.get("/waxa/assets/duplicates")(asset_duplicates)
    routes.post("/waxa/assets/duplicates/merge")(asset_merge_duplicates)
    routes.post("/waxa/assets/scan")(asset_scan_output)
    routes.get("/waxa/assets/folders")(asset_folders)
    routes.get("/waxa/assets/colors/status")(asset_colors_status)
    _ROUTES_REGISTERED = True
    _q().refresh_index_if_present()
    try:
        try:
            from . import waxa_assets_mv, waxa_output_watcher
        except ImportError:
            import waxa_assets_mv  # type: ignore
            import waxa_output_watcher  # type: ignore

        db_path = _q()._assets_db_path()
        out_dir = _common().output_dir()
        if db_path and os.path.isfile(db_path) and out_dir and os.path.isdir(out_dir):
            def _sync_mv() -> None:
                try:
                    idx = _q()._index_path()
                    roots = _q()._mv_roots()
                    if not waxa_assets_mv.try_sync_delta(
                        db_path, idx, roots, _q().EXTENSION_GROUPS
                    ):
                        waxa_assets_mv.start_background(
                            db_path, idx, roots, _q().EXTENSION_GROUPS
                        )
                except Exception:  # noqa: BLE001
                    pass

            waxa_output_watcher.start_output_watcher(
                db_path,
                out_dir,
                index_path=_q()._index_path(),
                debounce_seconds=1.2,
                on_ingested=_sync_mv,
                # ComfyUI already runs its own full startup seeder; running a
                # competing reconcile at startup causes SQLite write-lock contention.
                reconcile_on_start=False,
            )
    except Exception as error:  # noqa: BLE001
        print(f"[waxa-tools] output watcher not started: {error}")


