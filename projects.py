"""Waxa Studio — Project, Episode, Storyboard Shot, Asset & NLE Export Routes.

Replaces the lightweight JSON project store with SQLite-backed Waxa Studio
(``studio_db.py`` + ``studio_nle.py``). Every media reference points to an
existing ComfyUI asset by ``asset_id`` — no standalone project folders.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

from aiohttp import web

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


async def projects_list(_request: web.Request) -> web.Response:
    try:
        items = await asyncio.to_thread(_db().list_projects)
        # Keep both keys so the asset manager's "add to project" dialog and the
        # Studio UI both read cleanly.
        summaries = [
            {
                **item,
                "name": item["title"],
                "episodes": item["episode_count"],
                "clips": item["shot_count"],
                "resources": item["asset_count"],
            }
            for item in items
        ]
    except Exception as error:  # noqa: BLE001
        return web.json_response({"error": "read_failed", "message": str(error)}, status=500)
    return web.json_response({"projects": summaries}, headers={"Cache-Control": "no-store"})


async def project_choices(_request: web.Request) -> web.Response:
    choices = await asyncio.to_thread(_db().list_node_project_choices)
    return web.json_response({"choices": choices}, headers={"Cache-Control": "no-store"})


async def studio_asset_choices(request: web.Request) -> web.Response:
    project = request.query.get("project") or ""
    audio_only = (request.query.get("audio_only") or "").strip().lower() in ("1", "true", "yes")
    structured = (request.query.get("structured") or "").strip().lower() in ("1", "true", "yes")
    media_kind = (request.query.get("media_kind") or ("audio" if audio_only else "all")).strip().lower()
    choices = await asyncio.to_thread(_db().list_studio_asset_choices, project, audio_only=audio_only)
    payload: dict[str, Any] = {"choices": choices}
    if structured:
        payload["items"] = await asyncio.to_thread(
            _db().list_studio_assets_structured, project, media_kind=media_kind
        )
    return web.json_response(payload, headers={"Cache-Control": "no-store"})


async def project_upload_studio_asset(request: web.Request) -> web.Response:
    """Upload an external image/audio/video file directly into a project's studio_assets category."""
    import mimetypes

    db = _db()
    reader = await request.multipart()
    project_raw = ""
    asset_type = "style"
    custom_name = ""
    file_bytes: bytes | None = None
    orig_filename = ""

    while True:
        part = await reader.next()
        if part is None:
            break
        if part.name == "project":
            project_raw = (await part.text()).strip()
        elif part.name == "type":
            asset_type = (await part.text()).strip() or "style"
        elif part.name == "name":
            custom_name = (await part.text()).strip()
        elif part.name == "file":
            orig_filename = os.path.basename(part.filename or "upload.bin")
            file_bytes = await part.read(decode=False)

    project_id = db.parse_project_choice(project_raw)
    if not project_id:
        return web.json_response({"error": "project_required"}, status=400)
    if not file_bytes or not orig_filename:
        return web.json_response({"error": "file_required"}, status=400)

    proj = db.get_project_full(project_id)
    if not proj:
        return web.json_response({"error": "project_not_found"}, status=404)

    type_folder = db._STUDIO_TYPE_LABELS.get(asset_type, asset_type)
    out_root = _common().output_dir()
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
    dest_path = os.path.join(dest_dir, f"{safe_stem}{ext}")
    idx = 1
    while os.path.exists(dest_path):
        dest_path = os.path.join(dest_dir, f"{safe_stem}_{idx}{ext}")
        idx += 1

    def _save_and_register() -> dict[str, Any]:
        with open(dest_path, "wb") as fp:
            fp.write(file_bytes)
        mime, _ = mimetypes.guess_type(dest_path)
        mime = mime or "application/octet-stream"
        asset_id = ""
        try:
            from app.assets.services.ingest import register_file_in_place
            res = register_file_in_place(dest_path, os.path.basename(dest_path), ["output", "studio_ref", type_folder], mime)
            raw_id = getattr(getattr(res, "ref", None), "id", None) or getattr(getattr(res, "asset", None), "id", None)
            if raw_id:
                asset_id = str(raw_id)
                _common().strip_upload_tag(asset_id)
        except Exception:  # noqa: BLE001
            asset_id = ""
        if not asset_id:
            asset_id = db._find_or_register_asset_id(dest_path)
        title_name = (custom_name or stem or os.path.basename(dest_path)).strip()[:80]
        created = db.create_studio_asset(
            project_id,
            {"type": asset_type, "name": title_name, "active_asset_id": asset_id},
        )
        media = db.resolve_media_map([asset_id]).get(asset_id) if asset_id else None
        return {
            "id": created["id"],
            "type": asset_type,
            "type_label": db._STUDIO_TYPE_LABELS.get(asset_type, asset_type),
            "name": title_name,
            "active_asset_id": asset_id,
            "media": media,
        }

    item = await asyncio.to_thread(_save_and_register)
    return web.json_response({"ok": True, "item": item}, headers={"Cache-Control": "no-store"})


async def studio_audio_choices(request: web.Request) -> web.Response:
    project = request.query.get("project") or ""
    choices = await asyncio.to_thread(_db().list_studio_audio_choices, project)
    return web.json_response({"choices": choices}, headers={"Cache-Control": "no-store"})


async def project_audio_cues(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "create").lower()
    project_id = str(payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    if action == "create":
        episode_id = str(payload.get("episode_id") or "").strip()
        if not episode_id:
            return web.json_response({"error": "episode_id_required"}, status=400)
        cue = await asyncio.to_thread(_db().add_episode_audio_cue, project_id, episode_id, payload)
        return web.json_response({"ok": True, "cue": cue}, status=201)
    if action == "delete":
        cue_id = str(payload.get("cue_id") or "").strip()
        if not cue_id:
            return web.json_response({"error": "cue_id_required"}, status=400)
        ok = await asyncio.to_thread(_db().delete_episode_audio_cue, project_id, cue_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    return web.json_response({"error": "unknown_action"}, status=400)


async def project_import_script(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("project_id") or "").strip()
    episode_id = str(payload.get("episode_id") or "").strip()
    raw_text = str(payload.get("text") or payload.get("script") or "")
    if not project_id or not episode_id:
        return web.json_response({"error": "project_and_episode_required"}, status=400)
    res = await asyncio.to_thread(_db().import_storyboard_script, project_id, episode_id, raw_text)
    return web.json_response(res, status=200 if res.get("ok") else 400, headers={"Cache-Control": "no-store"})


async def project_plan(request: web.Request) -> web.Response:
    project_id = (request.query.get("project_id") or request.query.get("id") or "").strip()
    episode_id = (request.query.get("episode_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    if episode_id:
        plan = await asyncio.to_thread(_db().get_episode_production_plan, project_id, episode_id)
    elif (request.query.get("scope") or "").strip().lower() == "workspace":
        plan = await asyncio.to_thread(_db().get_project_workspace_plan, project_id)
    else:
        plan = await asyncio.to_thread(_db().get_episode_production_plan, project_id, "")
    if plan is None:
        return web.json_response({"error": "not_found"}, status=404)
    return web.json_response(plan, headers={"Cache-Control": "no-store"})


async def project_documents(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "create").lower()
    project_id = str(payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    db = _db()
    if action == "create":
        doc = await asyncio.to_thread(db.create_document, project_id, payload)
        return web.json_response({"ok": True, "document": doc}, status=201)
    if action == "update":
        doc_id = str(payload.get("document_id") or "").strip()
        if not doc_id:
            return web.json_response({"error": "document_id_required"}, status=400)
        ok = await asyncio.to_thread(db.update_document, project_id, doc_id, payload)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "delete":
        doc_id = str(payload.get("document_id") or "").strip()
        if not doc_id:
            return web.json_response({"error": "document_id_required"}, status=400)
        ok = await asyncio.to_thread(db.delete_document, project_id, doc_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "create_slot":
        doc_id = str(payload.get("document_id") or "").strip()
        if not doc_id:
            return web.json_response({"error": "document_id_required"}, status=400)
        slot = await asyncio.to_thread(db.create_document_slot, project_id, doc_id, payload)
        return web.json_response({"ok": True, "slot": slot}, status=201)
    if action == "update_slot":
        slot_id = str(payload.get("slot_id") or "").strip()
        if not slot_id:
            return web.json_response({"error": "slot_id_required"}, status=400)
        ok = await asyncio.to_thread(db.update_document_slot, project_id, slot_id, payload)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "delete_slot":
        slot_id = str(payload.get("slot_id") or "").strip()
        if not slot_id:
            return web.json_response({"error": "slot_id_required"}, status=400)
        ok = await asyncio.to_thread(db.delete_document_slot, project_id, slot_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "promote":
        doc_id = str(payload.get("document_id") or "").strip()
        episode_id = str(payload.get("episode_id") or "").strip()
        if not doc_id or not episode_id:
            return web.json_response({"error": "document_and_episode_required"}, status=400)
        res = await asyncio.to_thread(db.promote_document_to_storyboard, project_id, doc_id, episode_id)
        return web.json_response(res, status=200 if res.get("ok") else 400)
    return web.json_response({"error": "unknown_action"}, status=400)


async def project_cuts(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "").lower()
    project_id = str(payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    if action == "create":
        asset_id = str(payload.get("asset_id") or "").strip()
        if not asset_id:
            return web.json_response({"error": "asset_id_required"}, status=400)
        episode_id = str(payload.get("episode_id") or "").strip() or None
        title = str(payload.get("title") or "外部成片").strip()[:120]
        try:
            duration_sec = float(payload.get("duration_sec") or 0.0)
        except (TypeError, ValueError):
            duration_sec = 0.0
        cut = await asyncio.to_thread(_db().record_cut, project_id, episode_id, title, asset_id, duration_sec)
        return web.json_response({"ok": True, "cut": cut}, status=201)
    if action == "scan":
        episode_id = str(payload.get("episode_id") or "").strip()
        try:
            res = await asyncio.to_thread(_db().sync_project_cuts_from_directory, project_id, episode_id=episode_id)
        except KeyError as err:
            return web.json_response({"error": str(err)}, status=404)
        return web.json_response(res)
    cut_id = str(payload.get("cut_id") or "").strip()
    if not cut_id:
        return web.json_response({"error": "project_and_cut_required"}, status=400)
    if action == "delete":
        ok = await asyncio.to_thread(_db().delete_cut, project_id, cut_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    return web.json_response({"error": "unknown_action"}, status=400)


async def episode_choices(request: web.Request) -> web.Response:
    project = (request.query.get("project") or "").strip()
    choices = await asyncio.to_thread(_db().list_episode_choices, project)
    return web.json_response({"choices": choices}, headers={"Cache-Control": "no-store"})


async def project_get(request: web.Request) -> web.Response:
    project_id = (request.query.get("id") or "").strip()
    if not project_id:
        return web.json_response({"error": "id_required"}, status=400)
    proj = await asyncio.to_thread(_db().get_project_full, project_id)
    if proj is None:
        return web.json_response({"error": "project_not_found"}, status=404)
    # Compat alias `name` for older callers
    proj.setdefault("name", proj["title"])
    return web.json_response(proj, headers={"Cache-Control": "no-store"})


async def project_create(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        payload = {}
    if "name" in payload and "title" not in payload:
        payload["title"] = payload["name"]
    try:
        proj = await asyncio.to_thread(_db().create_project, payload)
    except Exception as error:  # noqa: BLE001
        return web.json_response({"error": "write_failed", "message": str(error)}, status=500)
    return web.json_response(proj, status=201, headers={"Cache-Control": "no-store"})


async def project_update(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("id") or "").strip()
    if not project_id:
        return web.json_response({"error": "id_required"}, status=400)
    proj = await asyncio.to_thread(_db().update_project, project_id, payload)
    if proj is None:
        return web.json_response({"error": "project_not_found"}, status=404)
    return web.json_response(proj, headers={"Cache-Control": "no-store"})


async def project_delete(request: web.Request) -> web.Response:
    project_id = (request.query.get("id") or "").strip()
    if not project_id:
        return web.json_response({"error": "id_required"}, status=400)
    removed = await asyncio.to_thread(_db().delete_project, project_id)
    if not removed:
        return web.json_response({"error": "project_not_found"}, status=404)
    return web.json_response({"deleted": project_id}, headers={"Cache-Control": "no-store"})


async def project_episodes(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "create").lower()
    project_id = str(payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)

    db = _db()
    if action == "create":
        ep = await asyncio.to_thread(db.create_episode, project_id, payload)
        return web.json_response({"ok": True, "episode": ep}, status=201)
    episode_id = str(payload.get("episode_id") or "").strip()
    if not episode_id:
        return web.json_response({"error": "episode_id_required"}, status=400)
    if action == "update":
        ok = await asyncio.to_thread(db.update_episode, project_id, episode_id, payload)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "update_publish":
        ok = await asyncio.to_thread(db.update_episode_publish, project_id, episode_id, payload)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "save_publication":
        pub = await asyncio.to_thread(db.save_episode_publication, project_id, episode_id, payload)
        return web.json_response({"ok": True, "publication": pub})
    if action == "delete_publication":
        pub_id = str(payload.get("publication_id") or "").strip()
        if not pub_id:
            return web.json_response({"error": "publication_id_required"}, status=400)
        ok = await asyncio.to_thread(db.delete_episode_publication, project_id, episode_id, pub_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "delete":
        ok = await asyncio.to_thread(db.delete_episode, project_id, episode_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    return web.json_response({"error": "unknown_action"}, status=400)


async def project_shots(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "create").lower()
    project_id = str(payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)

    db = _db()
    if action == "create":
        episode_id = str(payload.get("episode_id") or "").strip()
        if not episode_id:
            return web.json_response({"error": "episode_id_required"}, status=400)
        shot = await asyncio.to_thread(db.create_shot, project_id, episode_id, payload)
        return web.json_response({"ok": True, "shot": shot}, status=201)
    if action == "reorder":
        episode_id = str(payload.get("episode_id") or "").strip()
        shot_ids = payload.get("shot_ids")
        if not episode_id or not isinstance(shot_ids, list):
            return web.json_response({"error": "bad_input"}, status=400)
        await asyncio.to_thread(db.reorder_shots, project_id, episode_id, [str(i) for i in shot_ids])
        return web.json_response({"ok": True})
    if action == "delete_batch":
        shot_ids = payload.get("shot_ids")
        if not isinstance(shot_ids, list) or not shot_ids:
            return web.json_response({"error": "shot_ids_required"}, status=400)
        removed = await asyncio.to_thread(db.delete_shots_batch, project_id, [str(i) for i in shot_ids])
        return web.json_response({"ok": True, "removed": removed})
    if action == "archive_batch":
        shot_ids = payload.get("shot_ids")
        if not isinstance(shot_ids, list) or not shot_ids:
            return web.json_response({"error": "shot_ids_required"}, status=400)
        archived = bool(payload.get("archived", True))
        changed = await asyncio.to_thread(db.archive_shots_batch, project_id, [str(i) for i in shot_ids], archived)
        return web.json_response({"ok": True, "changed": changed})
    if action == "merge_versions":
        shot_ids = payload.get("shot_ids")
        if not isinstance(shot_ids, list) or len(shot_ids) < 2:
            return web.json_response({"error": "at_least_two_shots_required"}, status=400)
        res = await asyncio.to_thread(db.merge_shots_to_versions, project_id, [str(i) for i in shot_ids])
        if not res:
            return web.json_response({"error": "merge_failed"}, status=400)
        return web.json_response({"ok": True, **res})
    if action == "split":
        episode_id = str(payload.get("episode_id") or "").strip()
        after_shot_id = str(payload.get("after_shot_id") or "").strip()
        level = str(payload.get("level") or "scene").lower()
        if not episode_id or not after_shot_id:
            return web.json_response({"error": "bad_input"}, status=400)
        await asyncio.to_thread(db.split_at_shot, project_id, episode_id, after_shot_id, level)
        return web.json_response({"ok": True})
    if action in ("move", "copy"):
        episode_id = str(payload.get("episode_id") or "").strip()
        shot_ids = payload.get("shot_ids")
        if not episode_id or not isinstance(shot_ids, list) or not shot_ids:
            return web.json_response({"error": "bad_input"}, status=400)
        count = await asyncio.to_thread(
            db.place_shots,
            project_id,
            episode_id,
            [str(i) for i in shot_ids],
            str(payload.get("act") or "第一幕"),
            str(payload.get("scene") or "SCN 1"),
            int(payload.get("clip") or 1),
            mode=action,
        )
        return web.json_response({"ok": True, "count": count})
    if action == "replace_asset":
        shot_id = str(payload.get("shot_id") or "").strip()
        asset_id = str(payload.get("asset_id") or "").strip()
        if not shot_id or not asset_id:
            return web.json_response({"error": "bad_input"}, status=400)
        try:
            res = await asyncio.to_thread(db.replace_shot_asset, project_id, shot_id, asset_id)
        except KeyError:
            return web.json_response({"error": "shot_not_found"}, status=404)
        return web.json_response({"ok": True, **res})

    shot_id = str(payload.get("shot_id") or "").strip()
    if not shot_id:
        return web.json_response({"error": "shot_id_required"}, status=400)
    if action == "update":
        ok = await asyncio.to_thread(db.update_shot, project_id, shot_id, payload)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "add_version":
        asset_id = str(payload.get("asset_id") or "").strip()
        if not asset_id:
            return web.json_response({"error": "asset_id_required"}, status=400)
        try:
            ver = await asyncio.to_thread(
                db.add_shot_version,
                shot_id,
                asset_id,
                feedback=str(payload.get("feedback") or ""),
                workflow_name=str(payload.get("workflow_name") or ""),
            )
        except KeyError:
            return web.json_response({"error": "shot_not_found"}, status=404)
        return web.json_response({"ok": True, "version": ver})
    if action == "delete":
        ok = await asyncio.to_thread(db.delete_shot, project_id, shot_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    return web.json_response({"error": "unknown_action"}, status=400)


async def project_studio_assets(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "create").lower()
    project_id = str(payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)

    db = _db()
    if action == "create":
        item = await asyncio.to_thread(db.create_studio_asset, project_id, payload)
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
    if action == "update":
        ok = await asyncio.to_thread(db.update_studio_asset, project_id, studio_asset_id, payload)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "remove_version":
        version_id = str(payload.get("version_id") or "").strip()
        if not version_id:
            return web.json_response({"error": "version_id_required"}, status=400)
        ok = await asyncio.to_thread(db.remove_studio_asset_version, project_id, studio_asset_id, version_id)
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
    if action == "delete":
        ok = await asyncio.to_thread(db.delete_studio_asset, project_id, studio_asset_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    return web.json_response({"error": "unknown_action"}, status=400)


async def project_add_clips(request: web.Request) -> web.Response:
    """Attach selected library assets into a project's episode shots or studio assets."""
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("id") or payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "id_required"}, status=400)
    asset_ids = payload.get("asset_ids")
    if isinstance(asset_ids, str):
        asset_ids = [asset_ids]
    if not isinstance(asset_ids, list) or not asset_ids:
        return web.json_response({"error": "asset_ids_required"}, status=400)

    episode_id = str(payload.get("episode_id") or "").strip()
    target_kind = str(payload.get("target_kind") or "shot").strip()

    def _run() -> dict[str, Any]:
        db = _db()
        proj = db.get_project_full(project_id)
        if not proj:
            raise KeyError("project_not_found")
        ep_id = episode_id
        if not ep_id:
            eps = proj.get("episodes") or []
            if eps:
                ep_id = eps[0]["id"]
            else:
                ep_id = db.create_episode(project_id, {"code": "EP01", "title": "第一集"})["id"]
        media = db.resolve_media_map([str(i) for i in asset_ids])
        added = 0
        shot_ids: list[str] = []
        for aid in asset_ids:
            sid = str(aid or "").strip()
            if not sid:
                continue
            info = media.get(sid) or {}
            title = str(info.get("name") or "素材").rsplit(".", 1)[0][:60]
            if target_kind in ("character", "scene", "prop", "style"):
                db.create_studio_asset(
                    project_id,
                    {"type": target_kind, "name": title, "active_asset_id": sid},
                )
            else:
                shot_payload: dict[str, Any] = {"title": title, "asset_id": sid}
                if info.get("kind") == "image":
                    shot_payload["seconds"] = 3.0
                created = db.create_shot(
                    project_id,
                    ep_id,
                    shot_payload,
                )
                if created and created.get("id"):
                    shot_ids.append(created["id"])
            added += 1
        return {"ok": True, "added": added, "episode_id": ep_id, "shot_ids": shot_ids}

    try:
        res = await asyncio.to_thread(_run)
    except KeyError:
        return web.json_response({"error": "project_not_found"}, status=404)
    return web.json_response(res, headers={"Cache-Control": "no-store"})


async def project_sync_dir(request: web.Request) -> web.Response:
    """Scan Output/Projects/<project>/<episode>/ and sync matching clips into the episode."""
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("project_id") or payload.get("id") or "").strip()
    episode_id = str(payload.get("episode_id") or "").strip()
    if not project_id or not episode_id:
        return web.json_response({"error": "project_and_episode_required"}, status=400)
    try:
        res = await asyncio.to_thread(_db().sync_episode_from_directory, project_id, episode_id)
    except KeyError as err:
        return web.json_response({"error": str(err)}, status=404)
    return web.json_response(res)


async def project_reconcile(request: web.Request) -> web.Response:
    """Preview (dry_run) or execute 3-way directory reconciliation for an episode."""
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("project_id") or payload.get("id") or "").strip()
    episode_id = str(payload.get("episode_id") or "").strip()
    if not project_id or not episode_id:
        return web.json_response({"error": "project_and_episode_required"}, status=400)
    action = str(payload.get("action") or "reconcile").strip().lower()
    try:
        if action == "normalize":
            res = await asyncio.to_thread(
                _db().normalize_episode_filenames,
                project_id,
                episode_id,
                dry_run=bool(payload.get("dry_run", True)),
                rename_archived=bool(payload.get("rename_archived", True)),
            )
        else:
            res = await asyncio.to_thread(
                _db().reconcile_episode,
                project_id,
                episode_id,
                dry_run=bool(payload.get("dry_run", True)),
                import_matched=bool(payload.get("import_matched", True)),
                migrate_shots=bool(payload.get("migrate_shots", True)),
                copy_shared=bool(payload.get("copy_shared", False)),
                archive_unmatched=bool(payload.get("archive_unmatched", True)),
            )
    except KeyError as err:
        return web.json_response({"error": str(err)}, status=404)
    return web.json_response(res)


async def project_export(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("project_id") or "").strip()
    episode_id = str(payload.get("episode_id") or "").strip()
    fmt = str(payload.get("format") or "fcp7_xml").lower()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    try:
        fps = int(payload.get("fps") or 24)
    except (TypeError, ValueError):
        fps = 24
    if fps not in (24, 25, 30, 60):
        fps = 24

    nle = _nle()
    try:
        if fmt == "jianying":
            result = await asyncio.to_thread(nle.export_jianying_draft, project_id, episode_id)
        elif fmt == "edl":
            result = await asyncio.to_thread(nle.export_cmx3600_edl, project_id, episode_id, fps)
        else:
            result = await asyncio.to_thread(nle.export_fcp7_xmeml, project_id, episode_id, fps)
    except ValueError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    except Exception as error:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(error)}, status=500)
    return web.json_response(result, status=200 if result.get("ok") else 400, headers={"Cache-Control": "no-store"})


PROJECT_PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Waxa Studio · 项目视图</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16' fill='none' stroke='%23007AFF' stroke-width='1.6' stroke-linejoin='round'%3E%3Crect x='1.5' y='3' width='13' height='10' rx='1.6'/%3E%3Cpath d='M1.5 6.2h13M5.2 3v10M10.8 3v10'/%3E%3C/svg%3E">
<link rel="stylesheet" href="/waxa/static/waxa_project_v070.css?v=0.8.0-dev">
</head>
<body>
<div id="waxa-project-root" class="waxa-prj-app"></div>
<script type="module" src="/waxa/static/waxa_project_v070.js?v=0.8.0-dev"></script>
</body>
</html>
"""


async def projects_page(_request: web.Request) -> web.Response:
    return web.Response(
        text=PROJECT_PAGE,
        content_type="text/html",
        charset="utf-8",
        headers={"Cache-Control": "no-store"},
    )


async def inspirations_list(request: web.Request) -> web.Response:
    try:
        limit = int(request.query.get("limit") or 50)
    except ValueError:
        limit = 50
    items = await asyncio.to_thread(_db().list_inspirations, limit)
    return web.json_response({"inspirations": items}, headers={"Cache-Control": "no-store"})


async def inspirations_create(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    prompt = str(payload.get("prompt") or "").strip()
    attachments = payload.get("attachments") if isinstance(payload.get("attachments"), list) else []
    project_id = str(payload.get("project_id") or "").strip()
    intent = str(payload.get("intent") or "").strip()
    if not prompt and not attachments:
        return web.json_response({"error": "prompt_or_attachments_required"}, status=400)
    item = await asyncio.to_thread(_db().create_inspiration, prompt, attachments, project_id, intent)
    return web.json_response({"ok": True, "inspiration": item}, headers={"Cache-Control": "no-store"})


async def inspirations_delete(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    iid = str(payload.get("id") or "").strip()
    ok = await asyncio.to_thread(_db().delete_inspiration, iid)
    return web.json_response({"ok": ok}, status=200 if ok else 404)


async def inspirations_promote(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    iid = str(payload.get("id") or "").strip()
    pid = str(payload.get("project_id") or "").strip()
    title = str(payload.get("new_project_title") or "").strip()
    try:
        res = await asyncio.to_thread(_db().promote_inspiration_to_project, iid, pid, title)
    except KeyError as err:
        return web.json_response({"error": str(err)}, status=404)
    return web.json_response(res)


async def create_interpret(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    prompt = str(payload.get("prompt") or "").strip()
    attachments = payload.get("attachments") if isinstance(payload.get("attachments"), list) else []
    parsed = _db().interpret_creation_intent(prompt, attachments)
    if payload.get("save", False) and (prompt or attachments):
        item = await asyncio.to_thread(
            _db().create_inspiration,
            prompt,
            attachments,
            str(payload.get("project_id") or "").strip(),
            str(payload.get("intent") or "").strip(),
        )
        parsed["inspiration"] = item
    return web.json_response({"ok": True, **parsed}, headers={"Cache-Control": "no-store"})


def _ai():
    try:
        from . import ai_client  # type: ignore
    except ImportError:
        import ai_client  # type: ignore
    return ai_client


async def ai_settings_get(_request: web.Request) -> web.Response:
    return web.json_response(_ai().public_settings(), headers={"Cache-Control": "no-store"})


async def ai_settings_post(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    saved = await asyncio.to_thread(_ai().save_settings, payload)
    return web.json_response({"ok": True, **saved}, headers={"Cache-Control": "no-store"})


async def ai_test_post(_request: web.Request) -> web.Response:
    res = await _ai().test_connection()
    return web.json_response(res, headers={"Cache-Control": "no-store"})


async def ai_chat_post(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    prompt = str(payload.get("prompt") or "").strip()
    attachments = payload.get("attachments") if isinstance(payload.get("attachments"), list) else []
    history = payload.get("history") if isinstance(payload.get("history"), list) else []
    project_id = str(payload.get("project_id") or "").strip()
    if not prompt and not attachments:
        return web.json_response({"error": "prompt_or_attachments_required"}, status=400)
    res = await _ai().chat_complete(
        prompt,
        attachments=attachments,
        history=history,
        project_id=project_id,
        model_override=str(payload.get("model") or "").strip(),
        thinking=bool(payload.get("thinking")),
    )
    if payload.get("save", False):
        combined_text = prompt
        if res.get("ok") and res.get("reply"):
            combined_text = f"{prompt}\n\n---\nAI 回复：\n{res['reply']}" if prompt else res["reply"]
        insp = await asyncio.to_thread(
            _db().create_inspiration,
            combined_text,
            attachments,
            project_id,
            str(payload.get("intent") or res.get("intent") or "").strip(),
        )
        res["inspiration"] = insp
    return web.json_response(res, headers={"Cache-Control": "no-store"})


async def static_asset(request: web.Request) -> web.Response:
    name = request.match_info.get("name", "")
    if not name or "/" in name or "\\" in name or ".." in name:
        return web.json_response({"error": "not_found"}, status=404)
    web_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
    target = os.path.join(web_dir, name)
    if not os.path.isfile(target):
        return web.json_response({"error": "not_found"}, status=404)
    return web.FileResponse(target, headers={"Cache-Control": "no-store"})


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
    routes.get("/waxa/settings")(projects_page)
    routes.get(ROUTE_PREFIX)(projects_page)
    routes.get("/waxa/inspirations")(inspirations_list)
    routes.post("/waxa/inspirations")(inspirations_create)
    routes.post("/waxa/inspirations/delete")(inspirations_delete)
    routes.post("/waxa/inspirations/promote")(inspirations_promote)
    routes.post("/waxa/create/interpret")(create_interpret)
    routes.get("/waxa/ai/settings")(ai_settings_get)
    routes.post("/waxa/ai/settings")(ai_settings_post)
    routes.post("/waxa/ai/test")(ai_test_post)
    routes.post("/waxa/ai/chat")(ai_chat_post)
    routes.get(f"{ROUTE_PREFIX}/list")(projects_list)
    routes.get(f"{ROUTE_PREFIX}/choices")(project_choices)
    routes.get(f"{ROUTE_PREFIX}/episode_choices")(episode_choices)
    routes.get(f"{ROUTE_PREFIX}/asset_choices")(studio_asset_choices)
    routes.get(f"{ROUTE_PREFIX}/audio_choices")(studio_audio_choices)
    routes.get(f"{ROUTE_PREFIX}/get")(project_get)
    routes.get(f"{ROUTE_PREFIX}/plan")(project_plan)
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
