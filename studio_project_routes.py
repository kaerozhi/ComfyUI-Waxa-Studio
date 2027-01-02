"""Project / episode / shot / cut / document orchestration routes. (A4 split from projects.py)."""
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





async def projects_list(_request: web.Request) -> web.Response:
    try:
        include_archived = (_request.query.get("include_archived") or "").strip().lower() in (
            "1", "true", "yes", "on",
        )
        items = await asyncio.to_thread(
            _q()._db().list_projects, include_archived=include_archived
        )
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
        return _q()._common().internal_error_response(
            error, code="read_failed", public="项目列表读取失败，请稍后重试。", status=500
        )
    return web.json_response({"projects": summaries}, headers={"Cache-Control": "no-store"})




async def project_choices(_request: web.Request) -> web.Response:
    choices = await asyncio.to_thread(_q()._db().list_node_project_choices)
    return web.json_response({"choices": choices}, headers={"Cache-Control": "no-store"})




async def project_audio_cues(request: web.Request) -> web.Response:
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
    if action == "create":
        episode_id = str(payload.get("episode_id") or "").strip()
        if not episode_id:
            return web.json_response({"error": "episode_id_required"}, status=400)
        resp = _q()._invalid_id(episode_id, "invalid_episode_id")
        if resp:
            return resp
        cue = await asyncio.to_thread(_q()._db().add_episode_audio_cue, project_id, episode_id, payload)
        return web.json_response({"ok": True, "cue": cue}, status=201)
    if action == "delete":
        cue_id = str(payload.get("cue_id") or "").strip()
        if not cue_id:
            return web.json_response({"error": "cue_id_required"}, status=400)
        resp = _q()._invalid_id(cue_id, "invalid_cue_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(_q()._db().delete_episode_audio_cue, project_id, cue_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    return web.json_response({"error": "unknown_action"}, status=400)




async def project_import_script(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("project_id") or "").strip()
    episode_id = str(payload.get("episode_id") or "").strip()
    raw_text = str(payload.get("text") or payload.get("script") or "")
    if not project_id or not episode_id:
        return web.json_response({"error": "project_and_episode_required"}, status=400)
    resp = _q()._invalid_id(project_id, "invalid_project_id") or _q()._invalid_id(episode_id, "invalid_episode_id")
    if resp:
        return resp
    res = await asyncio.to_thread(_q()._db().import_storyboard_script, project_id, episode_id, raw_text)
    return web.json_response(res, status=200 if res.get("ok") else 400, headers={"Cache-Control": "no-store"})




async def project_plan(request: web.Request) -> web.Response:
    project_id = (request.query.get("project_id") or request.query.get("id") or "").strip()
    episode_id = (request.query.get("episode_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    resp = _q()._invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    if episode_id:
        resp = _q()._invalid_id(episode_id, "invalid_episode_id")
        if resp:
            return resp
    if episode_id:
        plan = await asyncio.to_thread(_q()._db().get_episode_production_plan, project_id, episode_id)
    elif (request.query.get("scope") or "").strip().lower() == "workspace":
        plan = await asyncio.to_thread(_q()._db().get_project_workspace_plan, project_id)
    else:
        plan = await asyncio.to_thread(_q()._db().get_episode_production_plan, project_id, "")
    if plan is None:
        return web.json_response({"error": "not_found"}, status=404)
    return web.json_response(plan, headers={"Cache-Control": "no-store"})




async def project_documents(request: web.Request) -> web.Response:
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
        doc = await asyncio.to_thread(db.create_document, project_id, payload)
        return web.json_response({"ok": True, "document": doc}, status=201)
    if action == "update":
        doc_id = str(payload.get("document_id") or "").strip()
        if not doc_id:
            return web.json_response({"error": "document_id_required"}, status=400)
        resp = _q()._invalid_id(doc_id, "invalid_document_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(db.update_document, project_id, doc_id, payload)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "delete":
        doc_id = str(payload.get("document_id") or "").strip()
        if not doc_id:
            return web.json_response({"error": "document_id_required"}, status=400)
        resp = _q()._invalid_id(doc_id, "invalid_document_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(db.delete_document, project_id, doc_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "create_slot":
        doc_id = str(payload.get("document_id") or "").strip()
        if not doc_id:
            return web.json_response({"error": "document_id_required"}, status=400)
        resp = _q()._invalid_id(doc_id, "invalid_document_id")
        if resp:
            return resp
        slot = await asyncio.to_thread(db.create_document_slot, project_id, doc_id, payload)
        return web.json_response({"ok": True, "slot": slot}, status=201)
    if action == "update_slot":
        slot_id = str(payload.get("slot_id") or "").strip()
        if not slot_id:
            return web.json_response({"error": "slot_id_required"}, status=400)
        resp = _q()._invalid_id(slot_id, "invalid_slot_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(db.update_document_slot, project_id, slot_id, payload)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "delete_slot":
        slot_id = str(payload.get("slot_id") or "").strip()
        if not slot_id:
            return web.json_response({"error": "slot_id_required"}, status=400)
        resp = _q()._invalid_id(slot_id, "invalid_slot_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(db.delete_document_slot, project_id, slot_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "promote":
        doc_id = str(payload.get("document_id") or "").strip()
        episode_id = str(payload.get("episode_id") or "").strip()
        if not doc_id or not episode_id:
            return web.json_response({"error": "document_and_episode_required"}, status=400)
        resp = _q()._invalid_id(doc_id, "invalid_document_id") or _q()._invalid_id(episode_id, "invalid_episode_id")
        if resp:
            return resp
        res = await asyncio.to_thread(db.promote_document_to_storyboard, project_id, doc_id, episode_id)
        return web.json_response(res, status=200 if res.get("ok") else 400)
    return web.json_response({"error": "unknown_action"}, status=400)




async def project_cuts(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "").lower()
    project_id = str(payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    resp = _q()._invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    if action == "create":
        asset_id = str(payload.get("asset_id") or "").strip()
        if not asset_id:
            return web.json_response({"error": "asset_id_required"}, status=400)
        episode_id = str(payload.get("episode_id") or "").strip() or None
        if episode_id:
            resp = _q()._invalid_id(episode_id, "invalid_episode_id")
            if resp:
                return resp
        title = str(payload.get("title") or "外部成片").strip()[:120]
        try:
            duration_sec = float(payload.get("duration_sec") or 0.0)
        except (TypeError, ValueError):
            duration_sec = 0.0
        cut = await asyncio.to_thread(_q()._db().record_cut, project_id, episode_id, title, asset_id, duration_sec)
        return web.json_response({"ok": True, "cut": cut}, status=201)
    if action == "scan":
        episode_id = str(payload.get("episode_id") or "").strip()
        if episode_id:
            resp = _q()._invalid_id(episode_id, "invalid_episode_id")
            if resp:
                return resp
        try:
            res = await asyncio.to_thread(_q()._db().sync_project_cuts_from_directory, project_id, episode_id=episode_id)
        except KeyError as error:
            return _q()._keyerror_response(error)
        return web.json_response(res)
    if action == "scan_preview":
        episode_id = str(payload.get("episode_id") or "").strip()
        if episode_id:
            resp = _q()._invalid_id(episode_id, "invalid_episode_id")
            if resp:
                return resp
        try:
            res = await asyncio.to_thread(_q()._db().scan_episode_cuts_directory, project_id, episode_id)
        except KeyError as error:
            return _q()._keyerror_response(error)
        return web.json_response(res)
    if action == "confirm_scan":
        episode_id = str(payload.get("episode_id") or "").strip()
        if episode_id:
            resp = _q()._invalid_id(episode_id, "invalid_episode_id")
            if resp:
                return resp
        items = payload.get("items") if isinstance(payload.get("items"), list) else []
        try:
            res = await asyncio.to_thread(_q()._db().confirm_scanned_cuts, project_id, episode_id, items)
        except KeyError as error:
            return _q()._keyerror_response(error)
        return web.json_response(res)
    cut_id = str(payload.get("cut_id") or "").strip()
    if not cut_id:
        return web.json_response({"error": "project_and_cut_required"}, status=400)
    resp = _q()._invalid_id(cut_id, "invalid_cut_id")
    if resp:
        return resp
    if action == "delete":
        ok = await asyncio.to_thread(_q()._db().delete_cut, project_id, cut_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "set_active_version":
        asset_id = str(payload.get("asset_id") or "").strip()
        ok = await asyncio.to_thread(_q()._db().set_cut_active_version, project_id, cut_id, asset_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    return web.json_response({"error": "unknown_action"}, status=400)




async def episode_choices(request: web.Request) -> web.Response:
    project = (request.query.get("project") or request.query.get("project_id") or "").strip()
    choices = await asyncio.to_thread(_q()._db().list_episode_choices, project)
    payload: dict[str, Any] = {"choices": choices}
    if (request.query.get("structured") or "").strip().lower() in ("1", "true", "yes"):
        payload["items"] = await asyncio.to_thread(_q()._db().list_episode_options, project)
    return web.json_response(payload, headers={"Cache-Control": "no-store"})




async def project_get(request: web.Request) -> web.Response:
    project_id = (request.query.get("id") or "").strip()
    if not project_id:
        return web.json_response({"error": "id_required"}, status=400)
    resp = _q()._invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    view = (request.query.get("view") or "").strip().lower()
    if view in {"summary", "brief", "light"}:
        proj = await asyncio.to_thread(_q()._db().get_project_summary, project_id)
    else:
        include_archived = (request.query.get("include_archived") or "").strip().lower() in (
            "1", "true", "yes", "on",
        )
        episode_id = (request.query.get("episode_id") or "").strip()
        proj = await asyncio.to_thread(
            _q()._db().get_project_full, project_id, include_archived=include_archived, episode_id=episode_id
        )
    if proj is None:
        return web.json_response({"error": "project_not_found"}, status=404)
    # Compat alias `name` for older callers
    proj.setdefault("name", proj["title"])
    return web.json_response(proj, headers={"Cache-Control": "no-store"})




async def project_summary(request: web.Request) -> web.Response:
    project_id = (request.query.get("id") or "").strip()
    if not project_id:
        return web.json_response({"error": "id_required"}, status=400)
    resp = _q()._invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    proj = await asyncio.to_thread(_q()._db().get_project_summary, project_id)
    if proj is None:
        return web.json_response({"error": "project_not_found"}, status=404)
    proj.setdefault("name", proj["title"])
    return web.json_response(proj, headers={"Cache-Control": "no-store"})




async def project_create(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        payload = {}
    if "name" in payload and "title" not in payload:
        payload["title"] = payload["name"]
    try:
        proj = await asyncio.to_thread(_q()._db().create_project, payload)
    except Exception as error:  # noqa: BLE001
        return _q()._common().internal_error_response(
            error, code="write_failed", public="项目创建失败，请稍后重试。", status=500
        )
    return web.json_response(proj, status=201, headers={"Cache-Control": "no-store"})




async def project_update(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("id") or "").strip()
    if not project_id:
        return web.json_response({"error": "id_required"}, status=400)
    resp = _q()._invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    try:
        proj = await asyncio.to_thread(_q()._db().update_project, project_id, payload)
    except KeyError as error:
        return _q()._keyerror_response(error)
    if proj is None:
        return web.json_response({"error": "project_not_found"}, status=404)
    return web.json_response(proj, headers={"Cache-Control": "no-store"})




async def project_delete(request: web.Request) -> web.Response:
    project_id = (request.query.get("id") or "").strip()
    if not project_id:
        return web.json_response({"error": "id_required"}, status=400)
    resp = _q()._invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    removed = await asyncio.to_thread(_q()._db().delete_project, project_id)
    if not removed:
        return web.json_response({"error": "project_not_found"}, status=404)
    return web.json_response({"deleted": project_id}, headers={"Cache-Control": "no-store"})




async def project_episodes(request: web.Request) -> web.Response:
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
            ep = await asyncio.to_thread(db.create_episode, project_id, payload)
        except KeyError as error:
            return _q()._keyerror_response(error)
        return web.json_response({"ok": True, "episode": ep}, status=201)
    episode_id = str(payload.get("episode_id") or "").strip()
    if not episode_id:
        return web.json_response({"error": "episode_id_required"}, status=400)
    resp = _q()._invalid_id(episode_id, "invalid_episode_id")
    if resp:
        return resp
    if action == "update":
        try:
            ok = await asyncio.to_thread(db.update_episode, project_id, episode_id, payload)
        except KeyError as error:
            return _q()._keyerror_response(error)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "update_publish":
        ok = await asyncio.to_thread(db.update_episode_publish, project_id, episode_id, payload)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "save_publication":
        try:
            pub = await asyncio.to_thread(db.save_episode_publication, project_id, episode_id, payload)
        except KeyError as error:
            return _q()._keyerror_response(error)
        return web.json_response({"ok": True, "publication": pub})
    if action == "delete_publication":
        pub_id = str(payload.get("publication_id") or "").strip()
        if not pub_id:
            return web.json_response({"error": "publication_id_required"}, status=400)
        resp = _q()._invalid_id(pub_id, "invalid_publication_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(db.delete_episode_publication, project_id, episode_id, pub_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "delete":
        ok = await asyncio.to_thread(db.delete_episode, project_id, episode_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    return web.json_response({"error": "unknown_action"}, status=400)




async def project_shots(request: web.Request) -> web.Response:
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
        episode_id = str(payload.get("episode_id") or "").strip()
        if not episode_id:
            return web.json_response({"error": "episode_id_required"}, status=400)
        resp = _q()._invalid_id(episode_id, "invalid_episode_id")
        if resp:
            return resp
        try:
            shot = await asyncio.to_thread(db.create_shot, project_id, episode_id, payload)
        except KeyError as error:
            return _q()._keyerror_response(error)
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
    if action == "finalize_batch":
        shot_ids = payload.get("shot_ids")
        if not isinstance(shot_ids, list) or not shot_ids:
            return web.json_response({"error": "shot_ids_required"}, status=400)
        finalized = bool(payload.get("finalized", True))
        changed = await asyncio.to_thread(db.finalize_shots_batch, project_id, [str(i) for i in shot_ids], finalized)
        return web.json_response({"ok": True, "changed": changed, "finalized": finalized})
    if action in ("dissolve_group", "archive_group", "delete_group"):
        episode_id = str(payload.get("episode_id") or "").strip()
        level = str(payload.get("level") or "scene").lower()
        act = str(payload.get("act") or "").strip()
        scene = str(payload.get("scene") or "").strip()
        if not episode_id or level not in ("act", "scene") or not act:
            return web.json_response({"error": "bad_input"}, status=400)
        resp = _q()._invalid_id(episode_id, "invalid_episode_id")
        if resp:
            return resp
        if action == "dissolve_group":
            res = await asyncio.to_thread(db.dissolve_group, project_id, episode_id, level, act, scene)
            if not res.get("ok"):
                return web.json_response({"error": res.get("error", "dissolve_failed")}, status=404)
            return web.json_response({"ok": True})
        if action == "archive_group":
            res = await asyncio.to_thread(db.archive_group, project_id, episode_id, level, act, scene)
            return web.json_response({"ok": True, **res})
        removed = await asyncio.to_thread(db.delete_group, project_id, episode_id, level, act, scene)
        return web.json_response({"ok": True, "removed": removed})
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
        resp = _q()._invalid_id(episode_id, "invalid_episode_id") or _q()._invalid_id(after_shot_id, "invalid_shot_id")
        if resp:
            return resp
        await asyncio.to_thread(db.split_at_shot, project_id, episode_id, after_shot_id, level)
        return web.json_response({"ok": True})
    if action in ("link_long_take", "unlink_long_take"):
        episode_id = str(payload.get("episode_id") or "").strip()
        left_id = str(payload.get("left_shot_id") or "").strip()
        right_id = str(payload.get("right_shot_id") or "").strip()
        if not episode_id or not left_id or not right_id:
            return web.json_response({"error": "bad_input"}, status=400)
        resp = _q()._invalid_id(episode_id, "invalid_episode_id") or _q()._invalid_id(left_id, "invalid_shot_id") or _q()._invalid_id(right_id, "invalid_shot_id")
        if resp:
            return resp
        fn = db.link_long_take if action == "link_long_take" else db.unlink_long_take
        try:
            res = await asyncio.to_thread(fn, project_id, episode_id, left_id, right_id)
        except ValueError as err:
            return web.json_response({"error": str(err)}, status=400)
        return web.json_response({"ok": True, **res})
    if action == "extract_long_take_tail":
        episode_id = str(payload.get("episode_id") or "").strip()
        shot_id = str(payload.get("shot_id") or "").strip()
        if not episode_id or not shot_id:
            return web.json_response({"error": "bad_input"}, status=400)
        resp = _q()._invalid_id(episode_id, "invalid_episode_id") or _q()._invalid_id(shot_id, "invalid_shot_id")
        if resp:
            return resp
        raw_ov = payload.get("overlap_frames")
        ov = int(raw_ov) if raw_ov is not None and str(raw_ov).strip() != "" else None
        try:
            res = await asyncio.to_thread(
                db.extract_long_take_tail, project_id, episode_id, shot_id, ov
            )
        except ValueError as err:
            return web.json_response({"error": str(err)}, status=400)
        except Exception as err:  # noqa: BLE001
            return _common().internal_error_response(
                err, code="tail_extract_failed", public="提取前镜尾片段失败，请检查 FFmpeg 与前镜视频文件。", status=500
            )
        return web.json_response(res)
    if action in ("move", "copy"):
        episode_id = str(payload.get("episode_id") or "").strip()
        shot_ids = payload.get("shot_ids")
        if not episode_id or not isinstance(shot_ids, list) or not shot_ids:
            return web.json_response({"error": "bad_input"}, status=400)
        target_project_id = str(payload.get("target_project_id") or project_id).strip() or project_id
        target_episode_id = str(payload.get("target_episode_id") or episode_id).strip() or episode_id
        after_shot_id = str(payload.get("after_shot_id") or "").strip()
        resp = (
            _q()._invalid_id(episode_id, "invalid_episode_id")
            or _q()._invalid_id(target_project_id, "invalid_project_id")
            or _q()._invalid_id(target_episode_id, "invalid_episode_id")
        )
        if resp:
            return resp
        if after_shot_id:
            resp = _q()._invalid_id(after_shot_id, "invalid_shot_id")
            if resp:
                return resp
        split_new_group = payload.get("split_new_group", True)
        split_level = str(payload.get("split_level") or "scene").lower()
        try:
            count = await asyncio.to_thread(
                db.place_shots,
                project_id,
                episode_id,
                [str(i) for i in shot_ids],
                str(payload.get("act") or "第一幕"),
                str(payload.get("scene") or "SCN 1"),
                int(payload.get("clip") or 1),
                mode=action,
                target_project_id=target_project_id,
                target_episode_id=target_episode_id,
                after_shot_id=after_shot_id,
                split_new_group=bool(split_new_group),
                split_level=split_level,
            )
        except KeyError as error:
            code = str(error.args[0] if error.args else error).strip("'\"")
            message = {
                "target_project_not_found": "目标项目不存在或已归档。",
                "target_episode_not_found": "目标单集不存在或不属于目标项目。",
            }.get(code, "目标位置无效。")
            return web.json_response({"error": code, "message": message}, status=404)
        except ValueError as error:
            msg = _q()._common().public_validation_message(error, public="目标位置参数无效。")
            return web.json_response({"error": "invalid_target", "message": msg}, status=400)
        return web.json_response(
            {
                "ok": True,
                "count": count,
                "target_project_id": target_project_id,
                "target_episode_id": target_episode_id,
            }
        )
    if action == "replace_asset":
        shot_id = str(payload.get("shot_id") or "").strip()
        asset_id = str(payload.get("asset_id") or "").strip()
        if not shot_id or not asset_id:
            return web.json_response({"error": "bad_input"}, status=400)
        resp = _q()._invalid_id(shot_id, "invalid_shot_id")
        if resp:
            return resp
        try:
            res = await asyncio.to_thread(db.replace_shot_asset, project_id, shot_id, asset_id)
        except KeyError:
            return web.json_response({"error": "shot_not_found"}, status=404)
        return web.json_response({"ok": True, **res})

    shot_id = str(payload.get("shot_id") or "").strip()
    if not shot_id:
        return web.json_response({"error": "shot_id_required"}, status=400)
    resp = _q()._invalid_id(shot_id, "invalid_shot_id")
    if resp:
        return resp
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
                project_id=project_id,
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




async def project_add_clips(request: web.Request) -> web.Response:
    """Attach selected library assets into a project's episode shots or studio assets."""
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("id") or payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "id_required"}, status=400)
    resp = _q()._invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    asset_ids = payload.get("asset_ids")
    if isinstance(asset_ids, str):
        asset_ids = [asset_ids]
    if not isinstance(asset_ids, list) or not asset_ids:
        return web.json_response({"error": "asset_ids_required"}, status=400)

    episode_id = str(payload.get("episode_id") or "").strip()
    if episode_id:
        resp = _q()._invalid_id(episode_id, "invalid_episode_id")
        if resp:
            return resp
    def _run() -> dict[str, Any]:
        db = _q()._db()
        target_kind = db._normalize_studio_asset_type(
            str(payload.get("target_kind") or "shot").strip(), default="shot"
        )
        proj = db.get_project_summary(project_id)
        if not proj:
            raise KeyError("project_not_found")
        is_studio_asset = target_kind in db._STUDIO_TYPE_LABELS
        ep_id = episode_id
        if not ep_id and not is_studio_asset:
            eps = proj.get("episodes") or []
            if eps:
                ep_id = eps[0]["id"]
            else:
                ep_id = db.create_episode(project_id, {"code": "EP01", "title": "第一集"})["id"]
        position: tuple[str, str, int] | None = None
        if any(key in payload for key in ("act", "scene", "clip")):
            act_raw = payload.get("act")
            act_value = (
                "1"
                if act_raw is None or str(act_raw).strip() == ""
                else str(act_raw).strip()
            )
            scene_raw = payload.get("scene")
            scene_value = (
                "SCN 1"
                if scene_raw is None or str(scene_raw).strip() == ""
                else str(scene_raw).strip()
            )
            try:
                clip_raw = payload.get("clip")
                clip_value = int(clip_raw) if clip_raw not in (None, "") else 1
            except (TypeError, ValueError):
                raise ValueError("invalid_clip") from None
            position = (act_value, scene_value, clip_value)
        media = db.resolve_media_map([str(i) for i in asset_ids])
        added = 0
        shot_ids: list[str] = []
        for aid in asset_ids:
            sid = str(aid or "").strip()
            if not sid:
                continue
            info = media.get(sid) or {}
            title = str(info.get("name") or "素材").rsplit(".", 1)[0][:60]
            if is_studio_asset:
                asset_payload: dict[str, Any] = {
                    "type": target_kind,
                    "name": title,
                    "active_asset_id": sid,
                }
                if ep_id:
                    asset_payload["episode_id"] = ep_id
                db.create_studio_asset(project_id, asset_payload)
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
        if shot_ids and position is not None:
            act_value, scene_value, clip_value = position
            try:
                db.place_shots(
                    project_id,
                    ep_id,
                    shot_ids,
                    act_value,
                    scene_value,
                    clip_value,
                    mode="move",
                )
            except Exception:
                # Do not leave orphan imported shots when the requested
                # position is rejected by the placement layer.
                db.delete_shots_batch(project_id, shot_ids)
                raise
        return {"ok": True, "added": added, "episode_id": ep_id, "shot_ids": shot_ids}

    try:
        res = await asyncio.to_thread(_run)
    except KeyError as error:
        return _q()._keyerror_response(error)
    except ValueError as error:
        msg = _q()._common().public_validation_message(error)
        return web.json_response({"error": "invalid_parameter", "message": msg}, status=400)
    return web.json_response(res, headers={"Cache-Control": "no-store"})




async def project_sync_dir(request: web.Request) -> web.Response:
    """Scan Output/Projects/<project>/<episode>/ and sync matching clips into the episode."""
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("project_id") or payload.get("id") or "").strip()
    episode_id = str(payload.get("episode_id") or "").strip()
    if not project_id or not episode_id:
        return web.json_response({"error": "project_and_episode_required"}, status=400)
    resp = _q()._invalid_id(project_id, "invalid_project_id") or _q()._invalid_id(episode_id, "invalid_episode_id")
    if resp:
        return resp
    try:
        res = await asyncio.to_thread(_q()._db().sync_episode_from_directory, project_id, episode_id)
    except KeyError as error:
        return _q()._keyerror_response(error)
    return web.json_response(res)




async def project_reconcile(request: web.Request) -> web.Response:
    """Preview (dry_run) or execute 3-way directory reconciliation for an episode."""
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("project_id") or payload.get("id") or "").strip()
    episode_id = str(payload.get("episode_id") or "").strip()
    if not project_id or not episode_id:
        return web.json_response({"error": "project_and_episode_required"}, status=400)
    resp = _q()._invalid_id(project_id, "invalid_project_id") or _q()._invalid_id(episode_id, "invalid_episode_id")
    if resp:
        return resp
    action = str(payload.get("action") or "reconcile").strip().lower()
    try:
        if action == "normalize":
            res = await asyncio.to_thread(
                _q()._db().normalize_episode_filenames,
                project_id,
                episode_id,
                dry_run=bool(payload.get("dry_run", True)),
                rename_archived=bool(payload.get("rename_archived", True)),
            )
        else:
            res = await asyncio.to_thread(
                _q()._db().reconcile_episode,
                project_id,
                episode_id,
                dry_run=bool(payload.get("dry_run", True)),
                import_matched=bool(payload.get("import_matched", True)),
                migrate_shots=bool(payload.get("migrate_shots", True)),
                copy_shared=bool(payload.get("copy_shared", False)),
                archive_unmatched=bool(payload.get("archive_unmatched", True)),
            )
    except KeyError as error:
        return _q()._keyerror_response(error)
    return web.json_response(res)




async def project_export(request: web.Request) -> web.Response:
    payload = await _q()._common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("project_id") or "").strip()
    episode_id = str(payload.get("episode_id") or "").strip()
    export_act = str(payload.get("act") or "").strip()
    export_scene = str(payload.get("scene") or "").strip()
    fmt = str(payload.get("format") or "fcp7_xml").lower()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    resp = _q()._invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    if episode_id:
        resp = _q()._invalid_id(episode_id, "invalid_episode_id")
        if resp:
            return resp
    try:
        fps = int(payload.get("fps") or 24)
    except (TypeError, ValueError):
        fps = 24
    if fps not in (24, 25, 30, 60):
        fps = 24

    nle = _q()._nle()
    try:
        if fmt == "jianying":
            result = await asyncio.to_thread(nle.export_jianying_draft, project_id, episode_id)
        elif fmt == "edl":
            result = await asyncio.to_thread(nle.export_cmx3600_edl, project_id, episode_id, fps)
        else:
            result = await asyncio.to_thread(
                nle.export_fcp7_xmeml, project_id, episode_id, fps, export_act, export_scene
            )
    except ValueError as error:
        msg = _q()._common().public_validation_message(error, public="未找到可导出的项目内容。")
        return web.json_response({"ok": False, "error": "export_failed", "message": msg}, status=404)
    except Exception as error:  # noqa: BLE001
        return _q()._common().internal_error_response(
            error, code="export_failed", public="导出失败，请稍后重试。", status=500
        )
    return web.json_response(result, status=200 if result.get("ok") else 400, headers={"Cache-Control": "no-store"})

