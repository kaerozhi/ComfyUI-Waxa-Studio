"""Asset sidecar-index state, build coordination and materialized status (A2 split)."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Any


try:
    from . import waxa_assets_mv
except ImportError:  # standalone top-level import
    import waxa_assets_mv  # type: ignore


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


INDEX_FILENAME = "waxa_asset_flags.db"



_INDEX_LOCK = threading.Lock()
_INDEX_STATE: dict[str, Any] = {
    "state": "idle",  # idle | running | done | error
    "scanned": 0,
    "total": 0,
    "has_workflow": 0,
    "has_prompt": 0,
    "error": None,
    "started_at": None,
    "finished_at": None,
}

#: Cache for the "same file, several asset rows" cleanup. Detecting it costs a
#: couple of hundred milliseconds over ~100k rows, so it is recomputed at most
#: once per TTL instead of on every page.


def _index_path() -> str:
    return os.path.join(_q()._user_directory(), INDEX_FILENAME)




def _index_ready() -> bool:
    path = _index_path()
    if not os.path.exists(path):
        return False
    try:
        con = sqlite3.connect(path, timeout=5)
        try:
            row = con.execute(
                "select count(*) from sqlite_master where type='table' and name='flags'"
            ).fetchone()
            return bool(row and row[0])
        finally:
            con.close()
    except sqlite3.Error:
        return False




def _set_index_state(**values: Any) -> None:
    with _INDEX_LOCK:
        _INDEX_STATE.update(values)




def _index_status() -> dict[str, Any]:
    with _INDEX_LOCK:
        status = dict(_INDEX_STATE)
    path = _index_path()
    ready = _index_ready()
    status["ready"] = ready
    status["path"] = path
    # Counts live in the file, not in this process: after a restart the in-memory
    # state is idle with zeros, which would under-report an existing index.
    if ready and status["state"] != "running":
        try:
            con = sqlite3.connect(path, timeout=5)
            try:
                row = con.execute(
                    "select count(*), coalesce(sum(has_workflow), 0), "
                    "coalesce(sum(has_prompt), 0) from flags"
                ).fetchone()
            finally:
                con.close()
            status["scanned"] = int(row[0])
            status["total"] = int(row[0])
            status["has_workflow"] = int(row[1])
            status["has_prompt"] = int(row[2])
            if status["state"] == "idle":
                status["state"] = "done"
        except sqlite3.Error:
            pass
    try:
        mv_state = waxa_assets_mv.build_state(path)
        mv_state["current"] = waxa_assets_mv.is_current(_q()._assets_db_path(), path)
        status["materialized"] = mv_state
    except Exception as error:  # noqa: BLE001
        _common().log_exception("materialized_state", error)
        status["materialized"] = {
            "state": "error",
            "error": "state_unavailable",
            "message": "物化状态暂不可用。",
            "current": False,
        }
    return status




def _build_index_blocking() -> None:
    index: sqlite3.Connection | None = None
    try:
        from PIL import Image

        index_path = _index_path()
        os.makedirs(os.path.dirname(index_path), exist_ok=True)
        index = sqlite3.connect(index_path, timeout=30)
        index.execute("pragma journal_mode=wal")
        index.execute(
            """
            create table if not exists flags (
                content_id text primary key,
                path text,
                mtime_ns integer,
                has_workflow integer not null default 0,
                has_prompt integer not null default 0,
                checked_at real,
                resources text
            )
            """
        )
        fcols = {row[1] for row in index.execute("pragma table_info(flags)").fetchall()}
        if "resources" not in fcols:
            index.execute("alter table flags add column resources text")
        index.commit()

        source = sqlite3.connect(
            _q()._readonly_uri(_q()._assets_db_path()), uri=True, timeout=15
        )
        try:
            rows = source.execute(
                """
                select distinct a.content_id, ac.path, ac.mtime_ns
                  from assets a
                  join asset_contents ac on ac.id = a.content_id
                 where ac.is_missing = 0
                   and lower(ac.path) like '%.png'
                """
            ).fetchall()
            # Content rows are shared by deduplicated assets and are only
            # removed when the last reference is gone. Prune sidecar flags
            # whose content was physically deleted, but keep flags for
            # contents that still exist even if every asset row was deleted.
            all_content_ids = {
                row[0] for row in source.execute("select id from asset_contents")
            }
        finally:
            source.close()

        known = {
            row[0]: (row[1], row[2])
            for row in index.execute("select content_id, mtime_ns, resources from flags")
        }
        stale = [content_id for content_id in known if content_id not in all_content_ids]
        if stale:
            index.executemany(
                "delete from flags where content_id = ?",
                [(content_id,) for content_id in stale],
            )
            index.commit()
        _set_index_state(total=len(rows), scanned=0, state="running")

        scanned = 0
        workflows = 0
        prompts = 0
        for content_id, path, mtime_ns in rows:
            prev = known.get(content_id)
            if prev is not None and prev[0] == mtime_ns and prev[1] is not None:
                scanned += 1
                if scanned % 500 == 0:
                    _set_index_state(scanned=scanned)
                continue
            has_workflow = 0
            has_prompt = 0
            resources_text = ""
            try:
                with Image.open(path) as image:
                    info = image.info
                has_workflow = 1 if "workflow" in info else 0
                has_prompt = 1 if ("prompt" in info or "parameters" in info) else 0
                res_lines: list[str] = []
                if info.get("prompt"):
                    try:
                        graph = json.loads(info["prompt"])
                        if isinstance(graph, dict):
                            parsed: dict[str, Any] = {"params": {}}
                            _q()._extract_comfy(graph, parsed)
                            for item in parsed.get("resources") or []:
                                rtype = str(item.get("type") or "").lower()
                                rname = str(item.get("name") or "").strip().lower()
                                if rtype and rname:
                                    res_lines.append(f"{rtype}:{rname}")
                    except Exception:  # noqa: BLE001
                        pass
                resources_text = "\n".join(dict.fromkeys(res_lines))
            except Exception:  # noqa: BLE001 - unreadable files are recorded as empty
                pass
            index.execute(
                "insert or replace into flags (content_id, path, mtime_ns, has_workflow, has_prompt, checked_at, resources) "
                "values (?, ?, ?, ?, ?, ?, ?)",
                (content_id, path, mtime_ns, has_workflow, has_prompt, time.time(), resources_text),
            )
            known[content_id] = (mtime_ns, resources_text)
            scanned += 1
            workflows += has_workflow
            prompts += has_prompt
            if scanned % 100 == 0:
                index.commit()
                _set_index_state(scanned=scanned)

        index.commit()
        totals = index.execute(
            "select coalesce(sum(has_workflow),0), coalesce(sum(has_prompt),0) from flags"
        ).fetchone()
        index.execute(
            "create table if not exists waxa_meta (key text primary key, value text not null)"
        )
        index.execute(
            "insert into waxa_meta (key, value) values ('flags_version', ?) "
            "on conflict(key) do update set value=excluded.value",
            (str(time.time_ns()),),
        )
        index.commit()
        _set_index_state(
            state="done",
            scanned=scanned,
            has_workflow=int(totals[0]),
            has_prompt=int(totals[1]),
            finished_at=time.time(),
        )
        try:
            waxa_assets_mv.start_background(
                _q()._assets_db_path(),
                index_path,
                _q()._mv_roots(),
                _q().EXTENSION_GROUPS,
            )
        except Exception:  # noqa: BLE001 - canonical queries remain available
            pass
    except Exception as error:  # noqa: BLE001 - surfaced through the status route
        _common().log_exception("asset_index", error)
        _set_index_state(
            state="error", error="index_failed", message="索引构建失败，详情见本地日志。", finished_at=time.time()
        )
    finally:
        if index is not None:
            try:
                index.close()
            except sqlite3.Error:
                pass




def _start_index() -> bool:
    with _INDEX_LOCK:
        if _INDEX_STATE["state"] == "running":
            return False
        _INDEX_STATE.update(
            state="running", scanned=0, total=0, error=None, started_at=time.time()
        )
    thread = threading.Thread(
        target=_build_index_blocking, name="waxa-asset-index", daemon=True
    )
    thread.start()
    return True




def refresh_index_if_present() -> None:
    """Incremental top-up after a restart.

    Only runs when the user already built the index once: a missing sidecar is
    left alone, so nothing heavy happens until "has workflow" is first used.
    Unchanged files are skipped by mtime, so a normal start costs seconds.
    """
    try:
        if not os.path.exists(_q()._assets_db_path()):
            return
        if not _index_ready():
            return
        _start_index()
    except Exception as error:  # noqa: BLE001 - never block startup
        print(f"[waxa-tools] asset index refresh skipped: {error}")

