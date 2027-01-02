"""Materialized asset projection + indexes in the existing sidecar database.

ComfyUI's ``assets`` schema cannot be modified by a plugin, and joins over
``assets``/``asset_contents`` plus JSON extraction get expensive at six
figures.  This module keeps a denormalized, indexed projection in the pack's
own ``waxa_asset_flags.db`` sidecar.  Queries fall back to the canonical SQL
whenever the projection is missing or stale, and a background rebuild refreshes
it without blocking a page request.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from typing import Any


def _common():
    try:
        from . import waxa_common
    except ImportError:  # standalone top-level import
        import waxa_common  # type: ignore
    return waxa_common

MV_TABLE = "waxa_asset_mv"
META_TABLE = "waxa_meta"
SEP = "\x1f"
PUBLIC_SYSTEM_TAGS = frozenset(
    {"input", "output", "temp", "models", "missing", "preview"}
)
PROJECTION_VERSION = "3"
MV_COLUMNS = (
    "asset_id",
    "content_id",
    "name",
    "name_lower",
    "mime_type",
    "created_at",
    "user_metadata",
    "job_id",
    "has_meta",
    "path",
    "path_key",
    "source",
    "kind",
    "size_bytes",
    "mtime_ns",
    "is_missing",
    "rating",
    "title_lower",
    "description_lower",
    "tags",
    "tags_keys",
    "tags_lower",
    "version_set",
    "version_index",
    "version_main",
    "has_workflow",
    "has_prompt",
    "resources",
)

_LOCK = threading.Lock()
_BUILDING: set[str] = set()
_STATES: dict[str, dict[str, Any]] = {}
_LAST_STARTED: dict[str, float] = {}
_PENDING: dict[str, tuple[Any, ...]] = {}
_TIMERS: dict[str, threading.Timer] = {}


def _sqlite_uri(path: str) -> str:
    try:
        from .waxa_sqlite import sqlite_file_uri
    except ImportError:
        from waxa_sqlite import sqlite_file_uri  # type: ignore

    return sqlite_file_uri(path)


def _readonly(path: str, *, timeout: float = 15.0) -> sqlite3.Connection:
    try:
        from .waxa_sqlite import connect_readonly
    except ImportError:
        from waxa_sqlite import connect_readonly  # type: ignore

    return connect_readonly(path, timeout=timeout)


def _file_marker(path: str) -> str:
    parts: list[str] = []
    for candidate in (path, path + "-wal"):
        try:
            stat = os.stat(candidate)
            parts.append(f"{stat.st_size}:{stat.st_mtime_ns}")
        except OSError:
            parts.append("-")
    return "|".join(parts)


def source_marker(source_path: str) -> str:
    return _file_marker(source_path)


def _meta_get(con: sqlite3.Connection, key: str) -> str | None:
    try:
        row = con.execute(
            f"SELECT value FROM {META_TABLE} WHERE key = ?", (key,)
        ).fetchone()
    except sqlite3.Error:
        return None
    return str(row[0]) if row else None


def flags_version(index_path: str) -> str:
    """Opaque marker that changes whenever the workflow/flags index rebuilds."""
    if not os.path.isfile(index_path):
        return ""
    try:
        con = _readonly(index_path, timeout=5.0)
    except sqlite3.Error:
        return ""
    try:
        value = _meta_get(con, "flags_version")
        return value if value is not None else ""
    finally:
        con.close()


def current_signature(source_path: str, index_path: str) -> str:
    return f"{source_marker(source_path)}|{flags_version(index_path)}"


def _ensure_schema(con: sqlite3.Connection) -> None:
    con.execute("PRAGMA journal_mode=WAL")
    con.execute(
        f"CREATE TABLE IF NOT EXISTS {META_TABLE} "
        "(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {MV_TABLE} (
            asset_id TEXT PRIMARY KEY,
            content_id TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL DEFAULT '',
            name_lower TEXT NOT NULL DEFAULT '',
            mime_type TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT '',
            user_metadata TEXT,
            job_id TEXT NOT NULL DEFAULT '',
            has_meta INTEGER NOT NULL DEFAULT 0,
            path TEXT NOT NULL DEFAULT '',
            path_key TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL DEFAULT 'other',
            size_bytes INTEGER,
            mtime_ns INTEGER,
            is_missing INTEGER NOT NULL DEFAULT 0,
            rating INTEGER,
            title_lower TEXT NOT NULL DEFAULT '',
            description_lower TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '',
            tags_keys TEXT NOT NULL DEFAULT '',
            tags_lower TEXT NOT NULL DEFAULT '',
            version_set TEXT NOT NULL DEFAULT '',
            version_index INTEGER NOT NULL DEFAULT 0,
            version_main INTEGER,
            has_workflow INTEGER NOT NULL DEFAULT 0,
            has_prompt INTEGER NOT NULL DEFAULT 0,
            resources TEXT NOT NULL DEFAULT '',
            fingerprint TEXT NOT NULL DEFAULT ''
        )
        """
    )
    columns = {
        str(row[1]) for row in con.execute(f"PRAGMA table_info({MV_TABLE})")
    }
    if "fingerprint" not in columns:
        con.execute(
            f"ALTER TABLE {MV_TABLE} "
            "ADD COLUMN fingerprint TEXT NOT NULL DEFAULT ''"
        )
    indexes = (
        "content_id",
        "created_at",
        "name_lower",
        "rating",
        "size_bytes",
        "mtime_ns",
        "path_key",
        "version_set, version_main",
        "kind, mtime_ns, asset_id",
        "source, kind, mtime_ns, asset_id",
    )
    for columns in indexes:
        suffix = columns.replace(", ", "_").replace(" ", "_")
        con.execute(
            f"CREATE INDEX IF NOT EXISTS ix_waxa_mv_{suffix} "
            f"ON {MV_TABLE} ({columns})"
        )
    try:
        try:
            from . import waxa_colors
        except ImportError:
            import waxa_colors  # type: ignore

        waxa_colors.ensure_color_schema(con)
    except Exception:  # noqa: BLE001
        pass


def _canon_path(value: str) -> str:
    return str(value or "").replace("\\", "/").lower()


def _canon_roots(roots: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, prefix in roots.items():
        base = _canon_path(prefix).rstrip("/")
        if base:
            out[str(name)] = base + "/"
    return out


def _roots_signature(roots: dict[str, str]) -> str:
    # Exclude ephemeral ``temp`` root: ComfyUI uses <comfy>/temp while standalone
    # uses OS %TEMP%. Hashing ``temp`` caused 8188 and 8199 to infinitely ping-pong
    # full 180k-row MV rebuilds whenever both processes shared waxa_asset_flags.db.
    canon = _canon_roots(roots)
    persistent = [(k, v) for k, v in sorted(canon.items()) if k != "temp"]
    return json.dumps(persistent, separators=(",", ":"))


def _source_aux_counts(con: sqlite3.Connection) -> tuple[int, int]:
    """Return (missing_content_count, tag_row_count) to catch updates that skip assets.updated_at."""
    missing = 0
    tags_n = 0
    try:
        row = con.execute("SELECT COALESCE(SUM(is_missing), 0) FROM asset_contents").fetchone()
        missing = int((row[0] if row else 0) or 0)
    except sqlite3.OperationalError:
        pass
    try:
        row = con.execute("SELECT COUNT(*) FROM asset_tags").fetchone()
        tags_n = int((row[0] if row else 0) or 0)
    except sqlite3.OperationalError:
        pass
    return missing, tags_n


def _parse_meta(raw: Any) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def _to_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _row_fingerprint(
    row: tuple[Any, ...],
    content_id: str,
    tags: list[str],
    flags: tuple[int, int, str],
) -> str:
    """Hash every source field that can change the materialized projection."""
    digest = hashlib.blake2b(digest_size=20, person=b"waxa-mv-v2")

    def add(value: Any) -> None:
        raw = f"{type(value).__name__}:{value}".encode("utf-8", "surrogatepass")
        digest.update(len(raw).to_bytes(4, "little"))
        digest.update(raw)

    for index, value in enumerate(row):
        # ``system_metadata`` is projected only as the has_meta boolean.
        add(value is not None if index == 7 else value)
    add(content_id)
    for tag in tags:
        add(tag)
    for value in flags:
        add(value)
    return digest.hexdigest()


def _project_row(
    row: tuple[Any, ...],
    tags: list[str],
    flags: tuple[int, int, str],
    root_keys: list[tuple[str, str]],
    ext_map: dict[str, str],
) -> tuple[Any, ...]:
    (
        asset_id,
        content_id,
        name,
        mime_type,
        created_at,
        user_metadata,
        job_id,
        system_metadata,
        path,
        size_bytes,
        mtime_ns,
        is_missing,
    ) = row
    path_text = str(path or "")
    path_key = _canon_path(path_text)
    source = ""
    for root_name, root_prefix in root_keys:
        if path_key.startswith(root_prefix):
            source = root_name
            break
    if not source and tags:
        lower_tags = {str(t).lower() for t in tags}
        for fallback_root in ("output", "input", "temp"):
            if fallback_root in lower_tags:
                source = fallback_root
                break
    ext = os.path.splitext(path_key)[1]
    kind = ext_map.get(ext, "other")
    metadata = _parse_meta(user_metadata)
    rating = _to_int(metadata.get("waxa_rating"))
    version = metadata.get("waxa_version")
    version_set = ""
    version_index = 0
    version_main: int | None = None
    if isinstance(version, dict):
        version_set = str(version.get("set") or "").strip()
        version_index = _to_int(version.get("index")) or 0
        if "main" in version:
            version_main = 1 if version.get("main") else 0
    tags_text = SEP.join(tags)
    tags_keys = f"{SEP}{tags_text}{SEP}" if tags_text else ""
    public_tags = [
        tag.lower()
        for tag in tags
        if tag.lower() not in PUBLIC_SYSTEM_TAGS
        and not tag.lower().startswith("waxa:")
    ]
    tags_lower = f"{SEP}{SEP.join(public_tags)}{SEP}" if public_tags else ""
    return (
        str(asset_id),
        str(content_id or ""),
        str(name or ""),
        str(name or "").lower(),
        str(mime_type or ""),
        str(created_at or ""),
        user_metadata if user_metadata is not None else None,
        str(job_id or ""),
        1 if system_metadata is not None else 0,
        path_text,
        path_key,
        source,
        kind,
        _to_int(size_bytes),
        _to_int(mtime_ns),
        1 if is_missing else 0,
        rating,
        str(metadata.get("waxa_title") or "").lower(),
        str(metadata.get("waxa_description") or "").lower(),
        tags_text,
        tags_keys,
        tags_lower,
        version_set,
        version_index,
        version_main,
        int(flags[0]),
        int(flags[1]),
        str(flags[2] or ""),
    )


def _set_state(index_path: str, **values: Any) -> None:
    with _LOCK:
        state = _STATES.setdefault(index_path, {})
        state.update(values)


def build_state(index_path: str) -> dict[str, Any]:
    with _LOCK:
        return dict(_STATES.get(index_path, {"state": "idle"}))


def refresh_materialized(
    source_path: str,
    index_path: str,
    roots: dict[str, str],
    extension_groups: dict[str, tuple[str, ...]],
) -> bool:
    """Synchronize changed rows into the projection and return True on success.

    ``assets.updated_at`` alone cannot detect deletions and tag removals, so a
    sync still streams the lightweight source rows.  It does not parse JSON,
    rebuild metadata or rewrite index entries for unchanged assets; only new
    or changed rows are UPSERTed and vanished ids are removed.
    """

    if not source_path or not os.path.isfile(source_path):
        return False
    os.makedirs(os.path.dirname(index_path) or ".", exist_ok=True)
    start_signature = source_marker(source_path)
    index_con: sqlite3.Connection | None = None
    source_con: sqlite3.Connection | None = None
    _set_state(index_path, state="running", started_at=time.time(), error=None)
    try:
        index_con = sqlite3.connect(
            _sqlite_uri(index_path), uri=True, timeout=30.0, isolation_level=None
        )
        index_con.execute("PRAGMA busy_timeout=30000")
        _ensure_schema(index_con)
        _set_state(index_path, state="running", started_at=time.time(), error=None)

        flags_ver = _meta_get(index_con, "flags_version")
        flags_map: dict[str, tuple[int, int, str]] = {}
        has_flags = (
            index_con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='flags'"
            ).fetchone()
            is not None
        )
        if has_flags:
            for content_id, hw, hp, resources in index_con.execute(
                "SELECT content_id, has_workflow, has_prompt, resources FROM flags"
            ):
                flags_map[str(content_id)] = (
                    int(hw or 0),
                    int(hp or 0),
                    str(resources or ""),
                )
        if flags_ver is None:
            if has_flags:
                row = index_con.execute(
                    "SELECT COUNT(*), COALESCE(MAX(checked_at), 0) FROM flags"
                ).fetchone()
                flags_ver = f"legacy:{int(row[0] or 0)}:{float(row[1] or 0):.6f}"
            else:
                flags_ver = "none"
            index_con.execute(
                f"INSERT INTO {META_TABLE} (key, value) VALUES ('flags_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (flags_ver,),
            )

        source_con = _readonly(source_path, timeout=15.0)
        # Establish one consistent read snapshot for assets, tags and flags
        # before any of the streaming queries below are executed.
        source_con.execute("BEGIN")
        tags_by_asset: dict[str, list[str]] = {}
        has_tags = (
            source_con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='asset_tags'"
            ).fetchone()
            is not None
        )
        if has_tags:
            for asset_id, tag_name in source_con.execute(
                "SELECT asset_id, tag_name FROM asset_tags"
            ):
                tag = str(tag_name or "").strip()
                if tag:
                    tags_by_asset.setdefault(str(asset_id), []).append(tag)

        try:
            rows_cursor = source_con.execute(
                """
                SELECT a.id, a.content_id, a.name, a.mime_type, a.created_at,
                       a.user_metadata, a.job_id, a.system_metadata,
                       ac.path, ac.size_bytes, ac.mtime_ns, ac.is_missing
                  FROM assets a
                  JOIN asset_contents ac ON ac.id = a.content_id
                """
            )
        except sqlite3.OperationalError:
            rows_cursor = source_con.execute(
                """
                SELECT a.id, a.content_id, a.name, a.mime_type, a.created_at,
                       a.user_metadata, a.job_id, NULL,
                       ac.path, ac.size_bytes, ac.mtime_ns, ac.is_missing
                  FROM assets a
                  JOIN asset_contents ac ON ac.id = a.content_id
                """
            )

        root_keys = sorted(_canon_roots(roots).items(), key=lambda item: -len(item[1]))
        cur_roots_sig = _roots_signature(roots)
        ext_map: dict[str, str] = {}
        for group, extensions in extension_groups.items():
            for extension in extensions:
                ext_map[str(extension).lower()] = str(group)

        index_con.execute("BEGIN IMMEDIATE")
        projection_version = _meta_get(index_con, "projection_version")
        stored_roots_sig = _meta_get(index_con, "roots_signature")
        if projection_version != PROJECTION_VERSION or stored_roots_sig != cur_roots_sig:
            index_con.execute(f"UPDATE {MV_TABLE} SET fingerprint = ''")
        existing = {
            str(row[0]): str(row[1] or "")
            for row in index_con.execute(
                f"SELECT asset_id, fingerprint FROM {MV_TABLE}"
            )
        }
        batch: list[tuple[Any, ...]] = []
        inserted = 0
        updated = 0
        unchanged = 0
        scanned = 0
        seen: set[str] = set()
        columns = ", ".join(MV_COLUMNS) + ", fingerprint"
        placeholders = ",".join("?" * (len(MV_COLUMNS) + 1))
        update_columns = [
            column for column in MV_COLUMNS if column != "asset_id"
        ] + ["fingerprint"]
        upsert_sql = (
            f"INSERT INTO {MV_TABLE} ({columns}) VALUES ({placeholders}) "
            "ON CONFLICT(asset_id) DO UPDATE SET "
            + ", ".join(
                f"{column}=excluded.{column}" for column in update_columns
            )
        )

        for row in rows_cursor:
            scanned += 1
            asset_id = str(row[0])
            content_id = str(row[1] or "")
            seen.add(asset_id)
            tags = tags_by_asset.get(asset_id, [])
            flags = flags_map.get(content_id, (0, 0, ""))
            fingerprint = _row_fingerprint(row, content_id, tags, flags)
            if existing.get(asset_id) == fingerprint:
                unchanged += 1
                continue
            projected = _project_row(
                row, tags, flags, root_keys, ext_map
            )
            batch.append((*projected, fingerprint))
            if asset_id in existing:
                updated += 1
            else:
                inserted += 1
            if len(batch) >= 1000:
                index_con.executemany(upsert_sql, batch)
                batch.clear()
        if batch:
            index_con.executemany(upsert_sql, batch)

        stale = [asset_id for asset_id in existing if asset_id not in seen]
        if stale:
            index_con.executemany(
                f"DELETE FROM {MV_TABLE} WHERE asset_id = ?",
                ((asset_id,) for asset_id in stale),
            )
        removed = len(stale)
        try:
            src_stats = source_con.execute(
                "SELECT COALESCE(MAX(rowid), 0), COALESCE(MAX(updated_at), '') FROM assets"
            ).fetchone()
        except sqlite3.OperationalError:
            src_stats = source_con.execute(
                "SELECT COALESCE(MAX(rowid), 0), '' FROM assets"
            ).fetchone()
        max_rowid = str(int((src_stats[0] if src_stats else 0) or 0))
        max_updated_at = str((src_stats[1] if src_stats else "") or "")
        src_missing, src_tag_count = _source_aux_counts(source_con)

        signature = f"{start_signature}|{flags_ver}"
        for key, value in (
            ("signature", signature),
            ("built_at", f"{time.time():.6f}"),
            ("rows", str(len(seen))),
            ("max_rowid", max_rowid),
            ("max_updated_at", max_updated_at),
            ("missing_count", str(src_missing)),
            ("tag_count", str(src_tag_count)),
            ("roots_signature", cur_roots_sig),
            ("projection_version", PROJECTION_VERSION),
            (
                "last_sync",
                json.dumps(
                    {
                        "scanned": scanned,
                        "inserted": inserted,
                        "updated": updated,
                        "removed": removed,
                        "unchanged": unchanged,
                    },
                    separators=(",", ":"),
                ),
            ),
        ):
            index_con.execute(
                f"INSERT INTO {META_TABLE} (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
        index_con.execute("COMMIT")
        try:
            index_con.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except sqlite3.Error:
            pass
        _set_state(
            index_path,
            state="done",
            signature=signature,
            rows=len(seen),
            scanned=scanned,
            inserted=inserted,
            updated=updated,
            removed=removed,
            unchanged=unchanged,
            built_at=time.time(),
            error=None,
        )
        return True
    except Exception as error:  # noqa: BLE001 - callers fall back to canonical SQL
        if index_con is not None:
            try:
                index_con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        _common().log_exception("assets_mv", error)
        _set_state(
            index_path,
            state="error",
            error="index_failed",
            message="索引构建失败，详情见本地日志。",
            finished_at=time.time(),
        )
        return False
    finally:
        if source_con is not None:
            try:
                source_con.close()
            except sqlite3.Error:
                pass
        if index_con is not None:
            try:
                index_con.close()
            except sqlite3.Error:
                pass


def _min_interval() -> float:
    try:
        return max(0.0, float(os.environ.get("WAXA_MV_MIN_INTERVAL", "0.3")))
    except ValueError:
        return 0.3


def _build_in_thread(index_path: str, args: tuple[Any, ...]) -> None:
    try:
        refresh_materialized(*args)
    finally:
        with _LOCK:
            _BUILDING.discard(index_path)


def _spawn_worker_locked(index_path: str, args: tuple[Any, ...]) -> bool:
    if index_path in _BUILDING:
        return False
    _BUILDING.add(index_path)
    _LAST_STARTED[index_path] = time.monotonic()
    _PENDING.pop(index_path, None)
    _STATES.setdefault(index_path, {}).update(
        state="running", started_at=time.time(), error=None
    )
    thread = threading.Thread(
        target=_build_in_thread,
        args=(index_path, args),
        name="waxa-asset-materialize",
        daemon=True,
    )
    thread.start()
    return True


def _fire_pending(index_path: str) -> None:
    with _LOCK:
        _TIMERS.pop(index_path, None)
        args = _PENDING.get(index_path)
        if args is None:
            return
        if index_path in _BUILDING:
            timer = threading.Timer(0.5, _fire_pending, args=(index_path,))
            timer.daemon = True
            _TIMERS[index_path] = timer
            timer.start()
            return
        _spawn_worker_locked(index_path, args)


def start_background(
    source_path: str,
    index_path: str,
    roots: dict[str, str],
    extension_groups: dict[str, tuple[str, ...]],
) -> bool:
    if not source_path or not os.path.isfile(source_path):
        return False
    args = (source_path, index_path, dict(roots), dict(extension_groups))
    with _LOCK:
        if index_path in _BUILDING:
            return False
        interval = _min_interval()
        since = time.monotonic() - _LAST_STARTED.get(index_path, -1e12)
        if interval > 0 and since < interval:
            _PENDING[index_path] = args
            if index_path not in _TIMERS:
                timer = threading.Timer(
                    interval - since, _fire_pending, args=(index_path,)
                )
                timer.daemon = True
                _TIMERS[index_path] = timer
                timer.start()
            return False
        return _spawn_worker_locked(index_path, args)


def try_sync_delta(
    source_path: str,
    index_path: str,
    roots: dict[str, str],
    extension_groups: dict[str, tuple[str, ...]],
    *,
    max_delta: int = 200,
) -> bool:
    """Fast incremental MV sync (< 20ms) when <= max_delta rows were added or updated.

    Falls back to False (triggering full background rebuild) if deletions occurred,
    metadata markers are missing, or more than max_delta rows changed.
    """
    if not source_path or not os.path.isfile(source_path) or not os.path.isfile(index_path):
        return False
    with _LOCK:
        if index_path in _BUILDING:
            return False

    start_signature = source_marker(source_path)
    index_con: sqlite3.Connection | None = None
    source_con: sqlite3.Connection | None = None
    try:
        index_con = sqlite3.connect(
            _sqlite_uri(index_path), uri=True, timeout=5.0, isolation_level=None
        )
        index_con.execute("PRAGMA busy_timeout=5000")
        if _meta_get(index_con, "projection_version") != PROJECTION_VERSION:
            return False
        cur_roots_sig = _roots_signature(roots)
        if _meta_get(index_con, "roots_signature") != cur_roots_sig:
            return False
        mv_rows_raw = _meta_get(index_con, "rows")
        mv_max_rowid_raw = _meta_get(index_con, "max_rowid")
        mv_max_updated = _meta_get(index_con, "max_updated_at")
        mv_missing_raw = _meta_get(index_con, "missing_count")
        mv_tag_count_raw = _meta_get(index_con, "tag_count")
        flags_ver = _meta_get(index_con, "flags_version") or "none"
        if mv_rows_raw is None or mv_max_rowid_raw is None or mv_max_updated is None:
            return False
        mv_rows = int(mv_rows_raw)
        mv_max_rowid = int(mv_max_rowid_raw)
        mv_missing = int(mv_missing_raw) if mv_missing_raw is not None else -1
        mv_tag_count = int(mv_tag_count_raw) if mv_tag_count_raw is not None else -1

        source_con = _readonly(source_path, timeout=5.0)
        source_con.execute("BEGIN")
        try:
            stat = source_con.execute(
                "SELECT COUNT(*), COALESCE(MAX(rowid), 0), COALESCE(MAX(updated_at), '') FROM assets"
            ).fetchone()
            has_updated_at = True
        except sqlite3.OperationalError:
            stat = source_con.execute(
                "SELECT COUNT(*), COALESCE(MAX(rowid), 0), '' FROM assets"
            ).fetchone()
            has_updated_at = False
        src_count = int((stat[0] if stat else 0) or 0)
        src_max_rowid = int((stat[1] if stat else 0) or 0)
        src_max_updated = str((stat[2] if stat else "") or "")
        src_missing, src_tag_count = _source_aux_counts(source_con)
        if src_count < mv_rows:
            return False

        if has_updated_at:
            changed = source_con.execute(
                f"""
                SELECT a.id, a.content_id, a.name, a.mime_type, a.created_at,
                       a.user_metadata, a.job_id, a.system_metadata,
                       ac.path, ac.size_bytes, ac.mtime_ns, ac.is_missing
                  FROM assets a
                  JOIN asset_contents ac ON ac.id = a.content_id
                 WHERE a.rowid > ? OR a.updated_at > ?
                 LIMIT ?
                """,
                (mv_max_rowid, mv_max_updated, max_delta + 1),
            ).fetchall()
        else:
            changed = source_con.execute(
                f"""
                SELECT a.id, a.content_id, a.name, a.mime_type, a.created_at,
                       a.user_metadata, a.job_id, NULL,
                       ac.path, ac.size_bytes, ac.mtime_ns, ac.is_missing
                  FROM assets a
                  JOIN asset_contents ac ON ac.id = a.content_id
                 WHERE a.rowid > ?
                 LIMIT ?
                """,
                (mv_max_rowid, max_delta + 1),
            ).fetchall()

        if len(changed) > max_delta:
            return False
        if not changed:
            if (
                src_count != mv_rows
                or src_missing != mv_missing
                or src_tag_count != mv_tag_count
            ):
                return False
            # Source DB file/wal touched (e.g. unrelated table or no-op); keep MV current.
            index_con.execute("BEGIN IMMEDIATE")
            index_con.execute(
                f"INSERT INTO {META_TABLE} (key, value) VALUES ('signature', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (f"{start_signature}|{flags_ver}",),
            )
            index_con.execute("COMMIT")
        try:
            index_con.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except sqlite3.Error:
            pass
            return True

        aids = [str(r[0]) for r in changed]
        cids = list({str(r[1] or "") for r in changed if r[1]})
        tags_by_asset: dict[str, list[str]] = {}
        try:
            ph = ",".join("?" * len(aids))
            for aid, tag_name in source_con.execute(
                f"SELECT asset_id, tag_name FROM asset_tags WHERE asset_id IN ({ph})", aids
            ):
                t = str(tag_name or "").strip()
                if t:
                    tags_by_asset.setdefault(str(aid), []).append(t)
        except sqlite3.OperationalError:
            pass

        flags_map: dict[str, tuple[int, int, str]] = {}
        if cids:
            try:
                ph = ",".join("?" * len(cids))
                for cid, hw, hp, res in index_con.execute(
                    f"SELECT content_id, has_workflow, has_prompt, resources FROM flags WHERE content_id IN ({ph})",
                    cids,
                ):
                    flags_map[str(cid)] = (int(hw or 0), int(hp or 0), str(res or ""))
            except sqlite3.OperationalError:
                pass

        root_keys = sorted(_canon_roots(roots).items(), key=lambda item: -len(item[1]))
        ext_map: dict[str, str] = {}
        for group, extensions in extension_groups.items():
            for extension in extensions:
                ext_map[str(extension).lower()] = str(group)

        columns = ", ".join(MV_COLUMNS) + ", fingerprint"
        placeholders = ",".join("?" * (len(MV_COLUMNS) + 1))
        update_columns = [c for c in MV_COLUMNS if c != "asset_id"] + ["fingerprint"]
        upsert_sql = (
            f"INSERT INTO {MV_TABLE} ({columns}) VALUES ({placeholders}) "
            "ON CONFLICT(asset_id) DO UPDATE SET "
            + ", ".join(f"{c}=excluded.{c}" for c in update_columns)
        )
        batch = []
        for row in changed:
            aid = str(row[0])
            cid = str(row[1] or "")
            tags = tags_by_asset.get(aid, [])
            flags = flags_map.get(cid, (0, 0, ""))
            fp = _row_fingerprint(row, cid, tags, flags)
            batch.append((*_project_row(row, tags, flags, root_keys, ext_map), fp))

        index_con.execute("BEGIN IMMEDIATE")
        index_con.executemany(upsert_sql, batch)
        for key, value in (
            ("signature", f"{start_signature}|{flags_ver}"),
            ("built_at", f"{time.time():.6f}"),
            ("rows", str(src_count)),
            ("max_rowid", str(src_max_rowid)),
            ("max_updated_at", src_max_updated),
            ("missing_count", str(src_missing)),
            ("tag_count", str(src_tag_count)),
            ("roots_signature", cur_roots_sig),
        ):
            index_con.execute(
                f"INSERT INTO {META_TABLE} (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
        index_con.execute("COMMIT")
        try:
            index_con.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except sqlite3.Error:
            pass
        return True
    except sqlite3.Error:
        if index_con is not None and index_con.in_transaction:
            try:
                index_con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        return False
    finally:
        if source_con is not None:
            try:
                source_con.close()
            except sqlite3.Error:
                pass
        if index_con is not None:
            try:
                index_con.close()
            except sqlite3.Error:
                pass


def delete_mv_rows(
    source_path: str,
    index_path: str,
    asset_ids: list[str] | set[str],
) -> bool:
    """Remove deleted asset_ids from the MV in-place and advance metadata markers.

    Avoids triggering a full 180k-row MV rebuild after archiving/deleting assets.
    """
    clean_ids = list(dict.fromkeys(str(v) for v in (asset_ids or []) if v))
    if not clean_ids or not source_path or not os.path.isfile(source_path) or not os.path.isfile(index_path):
        return False
    with _LOCK:
        if index_path in _BUILDING:
            return False

    start_signature = source_marker(source_path)
    index_con: sqlite3.Connection | None = None
    source_con: sqlite3.Connection | None = None
    try:
        index_con = sqlite3.connect(
            _sqlite_uri(index_path), uri=True, timeout=5.0, isolation_level=None
        )
        index_con.execute("PRAGMA busy_timeout=5000")
        if _meta_get(index_con, "projection_version") != PROJECTION_VERSION:
            return False
        flags_ver = _meta_get(index_con, "flags_version") or "none"

        source_con = _readonly(source_path, timeout=5.0)
        source_con.execute("BEGIN")
        try:
            stat = source_con.execute(
                "SELECT COUNT(*), COALESCE(MAX(rowid), 0), COALESCE(MAX(updated_at), '') FROM assets"
            ).fetchone()
        except sqlite3.OperationalError:
            stat = source_con.execute(
                "SELECT COUNT(*), COALESCE(MAX(rowid), 0), '' FROM assets"
            ).fetchone()
        src_count = int(stat[0] or 0)
        src_max_rowid = int(stat[1] or 0)
        src_max_updated = str(stat[2] or "")
        src_missing = int(
            source_con.execute(
                "SELECT COUNT(*) FROM asset_contents WHERE is_missing != 0"
            ).fetchone()[0]
            or 0
        )
        src_tag_count = int(
            source_con.execute("SELECT COUNT(*) FROM asset_tags").fetchone()[0] or 0
        )
        source_con.close()
        source_con = None

        index_con.execute("BEGIN IMMEDIATE")
        for offset in range(0, len(clean_ids), 400):
            chunk = clean_ids[offset : offset + 400]
            ph = ",".join("?" * len(chunk))
            index_con.execute(
                f"DELETE FROM {MV_TABLE} WHERE asset_id IN ({ph})",
                chunk,
            )
        # Only advance signature if our MV row count matches the source DB count
        # (so any concurrent unseen inserts/deletes still trigger normal sync).
        mv_after = int(
            index_con.execute(f"SELECT COUNT(*) FROM {MV_TABLE}").fetchone()[0] or 0
        )
        if mv_after == src_count:
            for key, value in (
                ("signature", f"{start_signature}|{flags_ver}"),
                ("built_at", f"{time.time():.6f}"),
                ("rows", str(src_count)),
                ("max_rowid", str(src_max_rowid)),
                ("max_updated_at", src_max_updated),
                ("missing_count", str(src_missing)),
                ("tag_count", str(src_tag_count)),
            ):
                index_con.execute(
                    f"INSERT INTO {META_TABLE} (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value),
                )
        index_con.execute("COMMIT")
        try:
            index_con.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except sqlite3.Error:
            pass
        return True
    except sqlite3.Error:
        if index_con is not None and index_con.in_transaction:
            try:
                index_con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        return False
    finally:
        if source_con is not None:
            try:
                source_con.close()
            except sqlite3.Error:
                pass
        if index_con is not None:
            try:
                index_con.close()
            except sqlite3.Error:
                pass


def is_current(
    source_path: str,
    index_path: str,
    roots: dict[str, str] | None = None,
) -> bool:
    """Cheap metadata check: does the sidecar hold this exact source version?"""
    if not os.path.isfile(index_path) or not os.path.isfile(source_path):
        return False
    try:
        con = _readonly(index_path, timeout=5.0)
    except sqlite3.Error:
        return False
    try:
        expected = (
            f"{source_marker(source_path)}|{_meta_get(con, 'flags_version') or ''}"
        )
        stored = _meta_get(con, "signature")
        if stored != expected:
            return False
        if _meta_get(con, "projection_version") != PROJECTION_VERSION:
            return False
        if roots is not None and _meta_get(con, "roots_signature") != _roots_signature(roots):
            return False
        rows = _meta_get(con, "rows")
        return rows is not None
    finally:
        con.close()


def reset_state(index_path: str = "") -> None:
    with _LOCK:
        targets = [index_path] if index_path else list(_TIMERS)
        for name in targets:
            timer = _TIMERS.pop(name, None)
            if timer is not None:
                timer.cancel()
        if index_path:
            _PENDING.pop(index_path, None)
            _LAST_STARTED.pop(index_path, None)
        else:
            _PENDING.clear()
            _LAST_STARTED.clear()
        if index_path:
            _STATES.pop(index_path, None)
        else:
            _STATES.clear()
