"""Studio asset choice, upload and version routes. (A4 split from projects.py)."""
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





async def studio_asset_choices(request: web.Request) -> web.Response:
    project = request.query.get("project") or request.query.get("project_id") or ""
    episode_id = (request.query.get("episode_id") or "").strip()
    audio_only = (request.query.get("audio_only") or "").strip().lower() in ("1", "true", "yes")
    structured = (request.query.get("structured") or "").strip().lower() in ("1", "true", "yes")
    media_kind = (request.query.get("media_kind") or ("audio" if audio_only else "all")).strip().lower()
    search = (request.query.get("q") or "").strip()
    category = (request.query.get("category") or "").strip()
    choices = await asyncio.to_thread(
        _q()._db().list_studio_asset_choices,
        project,
        audio_only=audio_only,
        episode_id=episode_id,
    )
    payload: dict[str, Any] = {"choices": choices}
    if structured:
        payload["items"] = await asyncio.to_thread(
            _q()._db().list_studio_assets_structured,
            project,
            media_kind=media_kind,
            episode_id=episode_id,
            search=search,
            category=category,
        )
    return web.json_response(payload, headers={"Cache-Control": "no-store"})




async def project_upload_studio_asset(request: web.Request) -> web.Response:
    """Upload an allowed image/audio/video file into a project's studio assets.

    The multipart body is spooled to a temporary file instead of being loaded
    into memory.  Only known media signatures with a matching extension are
    accepted; HTML, SVG, scripts and other browser-executable formats are
    rejected before anything enters the output library.
    """
    db = _q()._db()
    project_raw = ""
    episode_id = ""
    asset_type = "style_ref"
    custom_name = ""
    orig_filename = ""
    temp_path = ""
    head = b""
    size_bytes = 0
    max_bytes = _q()._common().MAX_UPLOAD_BYTES

    async def spool(part: Any, root: str) -> tuple[str, int, bytes]:
        fd, path = tempfile.mkstemp(prefix="waxa-upload-", suffix=".part", dir=root)
        os.close(fd)
        total = 0
        prefix = bytearray()
        try:
            with open(path, "wb") as fp:
                while True:
                    chunk = await part.read_chunk(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError("too_large")
                    if len(prefix) < 64:
                        prefix.extend(chunk[: 64 - len(prefix)])
                    fp.write(chunk)
            if total == 0:
                raise ValueError("file_required")
            return path, total, bytes(prefix)
        except Exception:
            try:
                os.remove(path)
            except OSError:
                pass
            raise

    try:
        reader = await request.multipart()
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "project":
                project_raw = (await part.text()).strip()
            elif part.name == "episode_id":
                episode_id = (await part.text()).strip()
            elif part.name == "type":
                asset_type = (await part.text()).strip()[:80] or "style_ref"
            elif part.name == "name":
                custom_name = (await part.text()).strip()[:80]
            elif part.name == "file":
                if temp_path:
                    try:
                        os.remove(temp_path)
                    except OSError:
                        pass
                    return web.json_response({"error": "single_file_required"}, status=400)
                raw_name = str(part.filename or "upload.bin").replace("\\", "/")
                orig_filename = raw_name.rsplit("/", 1)[-1].strip()
                try:
                    temp_path, size_bytes, head = await spool(part, _q()._common().output_dir())
                except ValueError as error:
                    code = str(error)
                    status = 413 if code == "too_large" else 400
                    limit_mb = _q()._common().UPLOAD_LIMIT_MB
                    return web.json_response(
                        {
                            "error": code,
                            "message": (
                                f"单个上传文件不能超过 {limit_mb} MB。"
                                if status == 413
                                else "请选择有效文件。"
                            ),
                        },
                        status=status,
                    )
    except Exception as error:  # noqa: BLE001 - aiohttp multipart errors share no stable base
        if temp_path:
            try:
                os.remove(temp_path)
            except OSError:
                pass
        if getattr(error, "status", 0) == 413:
            limit_mb = _q()._common().UPLOAD_LIMIT_MB
            return web.json_response(
                {"error": "too_large", "message": f"单个上传文件不能超过 {limit_mb} MB。"},
                status=413,
            )
        return web.json_response({"error": "invalid_upload"}, status=400)

    project_id = db.parse_project_choice(project_raw)
    asset_type = db._normalize_studio_asset_type(asset_type, default="style_ref")
    if not project_id:
        if temp_path:
            try:
                os.remove(temp_path)
            except OSError:
                pass
        return web.json_response({"error": "project_required"}, status=400)
    if not temp_path or not orig_filename:
        if temp_path:
            try:
                os.remove(temp_path)
            except OSError:
                pass
        return web.json_response({"error": "file_required"}, status=400)

    media = _q()._security().detect_media_file(head)
    if media is None or not _q()._security().filename_matches_media(orig_filename, media):
        try:
            os.remove(temp_path)
        except OSError:
            pass
        return web.json_response(
            {
                "error": "unsupported_file_type",
                "message": "仅支持内容与扩展名一致的常见图片、音频或视频文件；不支持 HTML、SVG 和脚本。",
            },
            status=415,
        )
    kind, mime, _allowed_extensions = media

    proj = db.get_project_full(project_id)
    if not proj:
        try:
            os.remove(temp_path)
        except OSError:
            pass
        return web.json_response({"error": "project_not_found"}, status=404)
    if episode_id:
        with db.connect() as conn:
            episode_exists = db._episode_exists(conn, project_id, episode_id)
        if not episode_exists:
            try:
                os.remove(temp_path)
            except OSError:
                pass
            return web.json_response({"error": "episode_not_found"}, status=400)

    type_folder = db._STUDIO_TYPE_LABELS.get(asset_type, asset_type)
    out_root = _q()._common().output_dir()
    dest_dir = os.path.join(
        out_root,
        "Settings",
        db._safe_path_segment(str(proj.get("title") or "Project"), "Project"),
        db._safe_path_segment(type_folder, "其他"),
    )
    os.makedirs(dest_dir, exist_ok=True)
    stem, ext = os.path.splitext(orig_filename)
    safe_stem = db._safe_path_segment(stem, "ref")
    ext = ext.lower() or ".png"

    def _save_and_register() -> dict[str, Any]:
        os.makedirs(dest_dir, exist_ok=True)
        with open(temp_path, "rb") as source:
            dest_path = ""
            idx = 0
            while True:
                candidate = os.path.join(
                    dest_dir,
                    f"{safe_stem}{ext}" if idx == 0 else f"{safe_stem}_{idx}{ext}",
                )
                try:
                    fd = os.open(
                        candidate,
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                        0o644,
                    )
                except FileExistsError:
                    idx += 1
                    continue
                dest_path = candidate
                try:
                    with os.fdopen(fd, "wb") as target:
                        shutil.copyfileobj(source, target, length=1024 * 1024)
                except Exception:
                    try:
                        os.remove(dest_path)
                    except OSError:
                        pass
                    raise
                break
        asset_id = ""
        try:
            from app.assets.services.ingest import register_file_in_place
            res = register_file_in_place(dest_path, os.path.basename(dest_path), ["output", "studio_ref", type_folder], mime)
            raw_id = getattr(getattr(res, "ref", None), "id", None) or getattr(getattr(res, "asset", None), "id", None)
            if raw_id:
                asset_id = str(raw_id)
                _q()._common().strip_upload_tag(asset_id)
        except Exception:  # noqa: BLE001
            asset_id = ""
        if not asset_id:
            asset_id = db._find_or_register_asset_id(dest_path)
        title_name = (custom_name or stem or os.path.basename(dest_path)).strip()[:80]
        created = db.create_studio_asset(
            project_id,
            {
                "type": asset_type,
                "name": title_name,
                "active_asset_id": asset_id,
                "episode_id": episode_id,
            },
        )
        media = db.resolve_media_map([asset_id]).get(asset_id) if asset_id else None
        return {
            "id": created["id"],
            "type": asset_type,
            "type_label": db._STUDIO_TYPE_LABELS.get(asset_type, asset_type),
            "name": title_name,
            "active_asset_id": asset_id,
            "episode_id": episode_id,
            "media": media,
        }

    try:
        item = await asyncio.to_thread(_save_and_register)
    finally:
        try:
            os.remove(temp_path)
        except OSError:
            pass
    return web.json_response(
        {"ok": True, "item": item, "media_kind": kind, "size": size_bytes},
        headers={"Cache-Control": "no-store"},
    )




async def studio_audio_choices(request: web.Request) -> web.Response:
    project = request.query.get("project") or request.query.get("project_id") or ""
    episode_id = (request.query.get("episode_id") or "").strip()
    choices = await asyncio.to_thread(
        _q()._db().list_studio_audio_choices, project, episode_id=episode_id
    )
    return web.json_response({"choices": choices}, headers={"Cache-Control": "no-store"})




async def project_studio_assets(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "create").lower()
    project_id = str(payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    resp = _q()._invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp

    db = _q()._db()
    if action == "create":
        try:
            item = await asyncio.to_thread(db.create_studio_asset, project_id, payload)
        except KeyError as error:
            return _q()._keyerror_response(error)
        return web.json_response({"ok": True, "asset": item}, status=201)
    if action == "group":
        ids = payload.get("studio_asset_ids") or []
        parent_id = str(payload.get("parent_id") or "").strip()
        if not isinstance(ids, list) or not ids:
            return web.json_response({"error": "studio_asset_ids_required"}, status=400)
        try:
            res = await asyncio.to_thread(db.group_studio_assets, project_id, [str(i) for i in ids], parent_id=parent_id)
        except ValueError as err:
            return web.json_response({"error": str(err)}, status=400)
        return web.json_response({"ok": True, **res})
    if action == "merge":
        ids = payload.get("studio_asset_ids") or []
        if not isinstance(ids, list) or len(ids) < 2:
            return web.json_response({"error": "need_at_least_two_assets"}, status=400)
        try:
            merged = await asyncio.to_thread(
                db.merge_studio_assets,
                project_id,
                [str(i) for i in ids],
                name=payload.get("name"),
            )
        except ValueError as err:
            return web.json_response({"error": str(err)}, status=400)
        return web.json_response({"ok": True, **merged})
    if action == "bulk_type":
        ids = [str(i) for i in (payload.get("studio_asset_ids") or []) if i]
        kind = str(payload.get("type") or "").strip()
        if not ids or not kind:
            return web.json_response({"error": "ids_and_type_required"}, status=400)
        for sid in ids:
            await asyncio.to_thread(db.update_studio_asset, project_id, sid, {"type": kind})
        return web.json_response({"ok": True, "updated": len(ids)})
    if action == "bulk_delete":
        ids = [str(i) for i in (payload.get("studio_asset_ids") or []) if i]
        for sid in ids:
            await asyncio.to_thread(db.delete_studio_asset, project_id, sid)
        return web.json_response({"ok": True, "deleted": len(ids)})

    studio_asset_id = str(payload.get("studio_asset_id") or "").strip()
    if not studio_asset_id:
        return web.json_response({"error": "studio_asset_id_required"}, status=400)
    resp = _q()._invalid_id(studio_asset_id, "invalid_studio_asset_id")
    if resp:
        return resp
    if action == "update":
        ok = await asyncio.to_thread(db.update_studio_asset, project_id, studio_asset_id, payload)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "remove_version":
        version_id = str(payload.get("version_id") or "").strip()
        if not version_id:
            return web.json_response({"error": "version_id_required"}, status=400)
        resp = _q()._invalid_id(version_id, "invalid_version_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(db.remove_studio_asset_version, project_id, studio_asset_id, version_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "set_default":
        child_id = str(
            payload.get("default_asset_id")
            or payload.get("default_child_id")
            or ""
        ).strip()
        if not child_id:
            return web.json_response({"error": "default_asset_id_required"}, status=400)
        resp = _q()._invalid_id(child_id, "invalid_studio_asset_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(
            db.set_studio_asset_default_child,
            project_id,
            studio_asset_id,
            child_id,
        )
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "add_version":
        asset_id = str(payload.get("asset_id") or "").strip()
        if not asset_id:
            return web.json_response({"error": "asset_id_required"}, status=400)
        try:
            ver = await asyncio.to_thread(
                db.add_studio_asset_version,
                studio_asset_id,
                asset_id,
                state_label=str(payload.get("state_label") or "默认"),
                notes=str(payload.get("notes") or ""),
            )
        except KeyError:
            return web.json_response({"error": "studio_asset_not_found"}, status=404)
        return web.json_response({"ok": True, "version": ver})
    if action in ("move", "copy"):
        target_pid = str(payload.get("target_project_id") or "").strip()
        target_eid = str(payload.get("target_episode_id") or "").strip()
        fn = db.move_studio_asset if action == "move" else db.copy_studio_asset
        try:
            res = await asyncio.to_thread(fn, project_id, studio_asset_id, target_pid, target_eid)
        except ValueError as err:
            return web.json_response({"error": str(err)}, status=400)
        except KeyError:
            return web.json_response({"error": "studio_asset_not_found"}, status=404)
        return web.json_response({"ok": True, "asset": res})
    if action == "delete":
        ok = await asyncio.to_thread(db.delete_studio_asset, project_id, studio_asset_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "delete_file":
        def _delete_with_media() -> dict[str, Any]:
            media_ids = db.studio_asset_media_ids(project_id, studio_asset_id)
            blocked = set(
                db.asset_ids_referenced_outside_studio_asset(
                    project_id, studio_asset_id
                )
            )
            if not db.delete_studio_asset(project_id, studio_asset_id):
                return {"ok": False}
            results: list[dict[str, Any]] = []
            assets_query = _q()._assets_query()
            for aid in media_ids:
                if aid in blocked:
                    results.append({
                        "asset_id": aid,
                        "deleted": False,
                        "file_removed": False,
                        "reason": "referenced_elsewhere",
                    })
                    continue
                try:
                    res = assets_query._delete_sync(aid, True)
                except Exception as error:  # noqa: BLE001 - report per-file failure
                    _q()._common().log_exception("delete_sync", error)
                    res = {"error": "delete_failed", "reason": "删除失败，请稍后重试。"}
                results.append({"asset_id": aid, **res})
            return {"ok": True, "media": results}

        result = await asyncio.to_thread(_delete_with_media)
        if not result.get("ok"):
            return web.json_response({"error": "studio_asset_not_found"}, status=404)
        return web.json_response(result)
    return web.json_response({"error": "unknown_action"}, status=400)

