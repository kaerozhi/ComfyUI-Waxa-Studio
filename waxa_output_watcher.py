"""Real-time Output directory watcher & automatic ComfyUI asset DB ingestor.

External tools (e.g. tela, ffmpeg, manual file copies) write media directly into
ComfyUI's output directory without going through ComfyUI's save nodes, so
ComfyUI's ``comfyui.db`` only discovers them on a full restart/manual scan.
This module keeps ``comfyui.db`` and Waxa's materialized projection in sync
automatically:

1. Uses OS-level filesystem events (``watchdog`` / Windows ReadDirectoryChangesW,
   0% idle CPU) to detect new/moved media files in ``output_dir`` and ingest
   them into ``comfyui.db`` after a short write-settle debounce.
2. Runs a single non-blocking background reconcile pass at startup to catch
   files created while the service was offline and restore any existing disk
   files that were erroneously flagged ``is_missing = 1``.
"""

from __future__ import annotations

import datetime
import os
import sqlite3
import threading
import time
import uuid
from typing import Any, Callable

try:
    from .waxa_sqlite import sqlite_file_uri as _sqlite_uri
except ImportError:  # standalone top-level import
    from waxa_sqlite import sqlite_file_uri as _sqlite_uri  # type: ignore


MIME_BY_EXT: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".avif": "image/avif",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
}

MEDIA_EXTS: frozenset[str] = frozenset(MIME_BY_EXT)

_SKIP_DIRS: frozenset[str] = frozenset({".git", "__pycache__", ".venv", "node_modules"})

_WATCHER_LOCK = threading.Lock()
_WATCHERS: dict[str, "OutputDirectoryWatcher"] = {}


def _utc_now_str() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S.%f"
    )


def _is_candidate_media(path: str) -> bool:
    if not path:
        return False
    base = os.path.basename(path)
    if not base or base.startswith(".") or base.startswith("~"):
        return False
    ext = os.path.splitext(base)[1].lower()
    return ext in MEDIA_EXTS


def ingest_output_file(
    db_path: str,
    file_path: str,
    *,
    root_tag: str = "output",
) -> str:
    """Ensure ``file_path`` has an active (``is_missing = 0``) row in ``db_path``.

    Returns one of ``"inserted"``, ``"restored"``, ``"exists"``, or ``"skipped"``.
    Safe to call concurrently from multiple processes (uses ``BEGIN IMMEDIATE``
    and re-checks inside the transaction so duplicate rows are never created).
    """
    if not db_path or not os.path.isfile(db_path):
        return "skipped"
    if not _is_candidate_media(file_path):
        return "skipped"
    abs_path = os.path.abspath(file_path)
    try:
        st = os.stat(abs_path)
    except OSError:
        return "skipped"
    if not os.path.isfile(abs_path) or st.st_size <= 0:
        return "skipped"

    ext = os.path.splitext(abs_path)[1].lower()
    mime = MIME_BY_EXT.get(ext, "application/octet-stream")
    name = os.path.basename(abs_path)
    now = _utc_now_str()

    con: sqlite3.Connection | None = None
    try:
        con = sqlite3.connect(
            _sqlite_uri(db_path), uri=True, timeout=5.0, isolation_level=None
        )
        con.execute("PRAGMA busy_timeout=5000")

        # Fast indexed pre-check OUTSIDE any write lock so we never block
        # ComfyUI's seeder or user rating/editing requests.
        # A live asset_contents row (is_missing = 0) with 0 assets rows means
        # the user intentionally archived this file (keeping it on disk): skip
        # it so archived images are never re-imported!
        if con.execute(
            "SELECT 1 FROM asset_contents WHERE path = ? AND is_missing = 0 LIMIT 1",
            (abs_path,),
        ).fetchone() is not None:
            return "exists"

        rows = con.execute(
            """
            SELECT a.id, ac.id, ac.is_missing
              FROM assets a
              JOIN asset_contents ac ON ac.id = a.content_id
             WHERE ac.path = ?
             ORDER BY ac.is_missing ASC, a.created_at DESC
            """,
            (abs_path,),
        ).fetchall()
        if any(int(r[2] or 0) == 0 for r in rows):
            return "exists"

        # Acquire write lock ONLY after confirming work is needed, and only run
        # indexed queries inside BEGIN IMMEDIATE (<2ms total lock hold time).
        con.execute("BEGIN IMMEDIATE")
        if con.execute(
            "SELECT 1 FROM asset_contents WHERE path = ? AND is_missing = 0 LIMIT 1",
            (abs_path,),
        ).fetchone() is not None:
            con.execute("ROLLBACK")
            return "exists"

        rows = con.execute(
            """
            SELECT a.id, ac.id, ac.is_missing
              FROM assets a
              JOIN asset_contents ac ON ac.id = a.content_id
             WHERE ac.path = ?
             ORDER BY ac.is_missing ASC, a.created_at DESC
            """,
            (abs_path,),
        ).fetchall()

        if any(int(r[2] or 0) == 0 for r in rows):
            con.execute("ROLLBACK")
            return "exists"

        if rows:
            # File exists on disk, but its only DB record(s) are marked is_missing=1:
            # restore the newest one in place (preserving its tags/metadata).
            aid, cid, _ = rows[0]
            con.execute(
                "UPDATE asset_contents SET is_missing = 0, size_bytes = ?, mtime_ns = ?, path = ? WHERE id = ?",
                (int(st.st_size), int(st.st_mtime_ns), abs_path, cid),
            )
            con.execute(
                "DELETE FROM asset_tags WHERE asset_id = ? AND tag_name = 'missing'",
                (aid,),
            )
            con.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (root_tag,))
            con.execute(
                "INSERT OR IGNORE INTO asset_tags (asset_id, tag_name, origin, added_at) "
                "VALUES (?, ?, 'automatic', ?)",
                (aid, root_tag, now),
            )
            con.execute(
                "UPDATE assets SET updated_at = ? WHERE id = ?",
                (now, aid),
            )
            con.execute("COMMIT")
            return "restored"

        # Brand-new file not yet in ComfyUI's asset DB.
        cid = str(uuid.uuid4())
        aid = str(uuid.uuid4())
        con.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (root_tag,))
        con.execute(
            """
            INSERT INTO asset_contents (id, hash, size_bytes, path, mtime_ns, is_missing, created_at)
            VALUES (?, NULL, ?, ?, ?, 0, ?)
            """,
            (cid, int(st.st_size), abs_path, int(st.st_mtime_ns), now),
        )
        con.execute(
            """
            INSERT INTO assets (id, content_id, name, mime_type, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (aid, cid, name, mime, now, now),
        )
        con.execute(
            """
            INSERT OR IGNORE INTO asset_tags (asset_id, tag_name, origin, added_at)
            VALUES (?, ?, 'automatic', ?)
            """,
            (aid, root_tag, now),
        )
        con.execute("COMMIT")
        return "inserted"
    except sqlite3.Error:
        if con is not None and con.in_transaction:
            try:
                con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        return "skipped"
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass


def reconcile_output_directory(
    db_path: str,
    output_dir: str,
    *,
    root_tag: str = "output",
    stop_event: threading.Event | None = None,
) -> dict[str, int]:
    """Scan ``output_dir`` once and ingest/restore any missing disk media into ``db_path``."""
    stats = {"scanned": 0, "inserted": 0, "restored": 0}
    if not db_path or not os.path.isfile(db_path) or not output_dir or not os.path.isdir(output_dir):
        return stats

    # Snapshot all known paths + whether an active (is_missing=0) row exists.
    known_active: set[str] = set()
    known_missing_only: set[str] = set()
    try:
        con = sqlite3.connect(
            f"{_sqlite_uri(db_path)}?mode=ro" if "?" not in _sqlite_uri(db_path) else f"{_sqlite_uri(db_path)}&mode=ro",
            uri=True,
            timeout=10.0,
        )
        try:
            # Include all live asset_contents paths (even those with 0 assets
            # rows, i.e. intentionally archived files) so reconcile never
            # re-imports archived files back into the library.
            for (path_val,) in con.execute(
                """
                SELECT LOWER(path)
                  FROM asset_contents
                 WHERE is_missing = 0 AND path IS NOT NULL AND path != ''
                """
            ):
                known_active.add(str(path_val or "").replace("/", os.sep))

            for path_val, min_missing in con.execute(
                """
                SELECT LOWER(ac.path), MIN(ac.is_missing)
                  FROM assets a
                  JOIN asset_contents ac ON ac.id = a.content_id
                 WHERE ac.path IS NOT NULL AND ac.path != ''
                 GROUP BY LOWER(ac.path)
                """
            ):
                key = str(path_val or "").replace("/", os.sep)
                if int(min_missing or 0) == 0:
                    known_active.add(key)
                elif key not in known_active:
                    known_missing_only.add(key)
        finally:
            con.close()
    except sqlite3.Error:
        return stats

    to_process: list[str] = []
    stack = [os.path.abspath(output_dir)]
    while stack:
        if stop_event is not None and stop_event.is_set():
            return stats
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    if stop_event is not None and stop_event.is_set():
                        return stats
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name not in _SKIP_DIRS and not entry.name.startswith("."):
                                stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            if not _is_candidate_media(entry.name):
                                continue
                            stats["scanned"] += 1
                            key = os.path.abspath(entry.path).lower()
                            if key not in known_active:
                                to_process.append(entry.path)
                    except OSError:
                        continue
        except OSError:
            continue

    for idx, file_path in enumerate(to_process):
        if stop_event is not None and stop_event.is_set():
            break
        res = ingest_output_file(db_path, file_path, root_tag=root_tag)
        if res == "inserted":
            stats["inserted"] += 1
        elif res == "restored":
            stats["restored"] += 1
        # Yield briefly every 20 files so user writes (rating/tagging) never wait on locks.
        if (idx + 1) % 20 == 0:
            time.sleep(0.05)
    return stats


def restore_missing_records(
    db_path: str,
    output_dir: str,
    *,
    root_tag: str = "output",
    stop_event: threading.Event | None = None,
) -> dict[str, int]:
    """Fast startup check: restore ``is_missing = 1`` rows whose files still exist on disk.

    Unlike ``reconcile_output_directory``, this never walks 100k+ historical
    files on disk and never resurrects previously archived files whose
    ``asset_contents`` rows were deleted by older versions.
    """
    stats = {"checked": 0, "restored": 0}
    if not db_path or not os.path.isfile(db_path) or not output_dir or not os.path.isdir(output_dir):
        return stats
    out_prefix = os.path.abspath(output_dir).rstrip("\\/").lower() + os.sep
    candidates: list[str] = []
    try:
        con = sqlite3.connect(
            f"{_sqlite_uri(db_path)}?mode=ro" if "?" not in _sqlite_uri(db_path) else f"{_sqlite_uri(db_path)}&mode=ro",
            uri=True,
            timeout=10.0,
        )
        try:
            live_lower = {
                str(r[0] or "").replace("/", os.sep)
                for r in con.execute(
                    "SELECT LOWER(path) FROM asset_contents WHERE is_missing = 0 AND path IS NOT NULL AND path != ''"
                )
            }
            for (path_val,) in con.execute(
                """
                SELECT DISTINCT ac.path
                  FROM assets a
                  JOIN asset_contents ac ON ac.id = a.content_id
                 WHERE ac.is_missing != 0 AND ac.path IS NOT NULL AND ac.path != ''
                """
            ):
                p = str(path_val or "")
                norm = p.replace("/", os.sep).lower()
                if norm.startswith(out_prefix) and norm not in live_lower:
                    candidates.append(p)
        finally:
            con.close()
    except sqlite3.Error:
        return stats

    for idx, file_path in enumerate(candidates):
        if stop_event is not None and stop_event.is_set():
            break
        stats["checked"] += 1
        if os.path.isfile(file_path):
            if ingest_output_file(db_path, file_path, root_tag=root_tag) == "restored":
                stats["restored"] += 1
        if (idx + 1) % 20 == 0:
            time.sleep(0.05)
    return stats


class OutputDirectoryWatcher:
    """Watches ``output_dir`` for external media writes and syncs ``comfyui.db``."""

    def __init__(
        self,
        db_path: str,
        output_dir: str,
        *,
        index_path: str = "",
        debounce_seconds: float = 1.5,
        on_ingested: Callable[[], None] | None = None,
        reconcile_on_start: bool = True,
    ) -> None:
        self.db_path = os.path.abspath(db_path)
        self.output_dir = os.path.abspath(output_dir)
        self.index_path = os.path.abspath(index_path) if index_path else ""
        self.debounce_seconds = max(0.2, float(debounce_seconds))
        self.on_ingested = on_ingested
        self.reconcile_on_start = reconcile_on_start
        self._stop_event = threading.Event()
        self._pending_lock = threading.Lock()
        self._pending: dict[str, tuple[float, int]] = {}
        self._worker: threading.Thread | None = None
        self._reconcile_thread: threading.Thread | None = None
        self._observer: Any = None

    def _enqueue(self, path: str) -> None:
        if not path or not _is_candidate_media(path):
            return
        abs_path = os.path.abspath(path)
        try:
            size = os.path.getsize(abs_path)
        except OSError:
            size = -1
        with self._pending_lock:
            self._pending[abs_path] = (time.monotonic() + self.debounce_seconds, size)

    def _drain_loop(self) -> None:
        while not self._stop_event.wait(0.4):
            now = time.monotonic()
            ready: list[str] = []
            with self._pending_lock:
                for path, (due, prev_size) in list(self._pending.items()):
                    if now < due:
                        continue
                    try:
                        cur_size = os.path.getsize(path)
                    except OSError:
                        self._pending.pop(path, None)
                        continue
                    if cur_size <= 0 or (prev_size >= 0 and cur_size != prev_size):
                        # File is still being written by an external tool; wait another debounce window.
                        self._pending[path] = (now + self.debounce_seconds, cur_size)
                        continue
                    self._pending.pop(path, None)
                    ready.append(path)

            if not ready:
                continue
            changed = False
            auto_tag = os.environ.get("WAXA_DISABLE_AUTO_TAGGER") != "1"
            for path in ready:
                res = ingest_output_file(self.db_path, path)
                if res in ("inserted", "restored"):
                    changed = True
                if auto_tag and res in ("inserted", "restored", "exists"):
                    try:
                        try:
                            from . import waxa_auto_tagger
                        except ImportError:
                            import waxa_auto_tagger  # type: ignore

                        if waxa_auto_tagger.auto_enrich_new_asset(
                            self.db_path, self.index_path, path
                        ):
                            changed = True
                    except Exception:  # noqa: BLE001
                        pass
            if changed and self.on_ingested is not None:
                try:
                    self.on_ingested()
                except Exception:  # noqa: BLE001
                    pass

    def _run_startup_reconcile(self) -> None:
        # Short delay so server startup & initial page load finish first.
        if self._stop_event.wait(2.0):
            return
        stats = restore_missing_records(
            self.db_path,
            self.output_dir,
            stop_event=self._stop_event,
        )
        if stats["restored"] and self.on_ingested is not None:
            try:
                self.on_ingested()
            except Exception:  # noqa: BLE001
                pass

    def start(self) -> bool:
        if not os.path.isdir(self.output_dir) or not os.path.isfile(self.db_path):
            return False
        if self._worker is not None and self._worker.is_alive():
            return True

        self._worker = threading.Thread(
            target=self._drain_loop,
            name="waxa-output-watcher-drain",
            daemon=True,
        )
        self._worker.start()

        if self.reconcile_on_start:
            self._reconcile_thread = threading.Thread(
                target=self._run_startup_reconcile,
                name="waxa-output-reconcile",
                daemon=True,
            )
            self._reconcile_thread.start()

        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer

            watcher = self

            class _Handler(FileSystemEventHandler):
                def on_created(self, event: Any) -> None:
                    if not getattr(event, "is_directory", False):
                        watcher._enqueue(getattr(event, "src_path", ""))

                def on_modified(self, event: Any) -> None:
                    if not getattr(event, "is_directory", False):
                        watcher._enqueue(getattr(event, "src_path", ""))

                def on_moved(self, event: Any) -> None:
                    if not getattr(event, "is_directory", False):
                        watcher._enqueue(getattr(event, "dest_path", ""))

            observer = Observer()
            observer.daemon = True
            observer.schedule(_Handler(), self.output_dir, recursive=True)
            observer.start()
            self._observer = observer
            return True
        except Exception as exc:  # noqa: BLE001
            print(f"[waxa-tools] output watcher watchdog unavailable ({exc}); startup reconcile only")
            return False

    def stop(self) -> None:
        self._stop_event.set()
        obs = self._observer
        self._observer = None
        if obs is not None:
            try:
                obs.stop()
                obs.join(timeout=2.0)
            except Exception:  # noqa: BLE001
                pass


def start_output_watcher(
    db_path: str,
    output_dir: str,
    *,
    index_path: str = "",
    debounce_seconds: float = 1.5,
    on_ingested: Callable[[], None] | None = None,
    reconcile_on_start: bool = True,
) -> OutputDirectoryWatcher | None:
    """Start (or return existing) process-wide watcher for ``(db_path, output_dir)``."""
    if os.environ.get("WAXA_DISABLE_OUTPUT_WATCHER") == "1":
        return None
    if not db_path or not os.path.isfile(db_path) or not output_dir or not os.path.isdir(output_dir):
        return None
    key = f"{os.path.abspath(db_path).lower()}|{os.path.abspath(output_dir).lower()}"
    with _WATCHER_LOCK:
        existing = _WATCHERS.get(key)
        if existing is not None:
            return existing
        watcher = OutputDirectoryWatcher(
            db_path,
            output_dir,
            index_path=index_path,
            debounce_seconds=debounce_seconds,
            on_ingested=on_ingested,
            reconcile_on_start=reconcile_on_start,
        )
        watcher.start()
        _WATCHERS[key] = watcher
        return watcher


def stop_all_watchers() -> None:
    with _WATCHER_LOCK:
        items = list(_WATCHERS.values())
        _WATCHERS.clear()
    for watcher in items:
        watcher.stop()
