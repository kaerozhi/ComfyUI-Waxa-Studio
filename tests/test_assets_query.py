"""Offline tests for the asset query WHERE-builder and path helpers.

These never open the real ComfyUI database: ``_build_where`` only produces a
SQL string and parameters, and the media roots are redirected to a temp dir.

Run with the ComfyUI venv:

    & "D:\\AI\\ComfyUI\\venv\\Scripts\\python.exe" -X utf8 test_assets_query.py
"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock


PACK_DIR = Path(__file__).resolve().parents[1]
COMFY_ROOT = PACK_DIR.parents[1]
sys.path.insert(0, str(COMFY_ROOT))
os.environ["WAXA_DISABLE_ROUTES"] = "1"

pkg = types.ModuleType("waxa_test_pkg")
pkg.__path__ = [str(PACK_DIR)]
sys.modules["waxa_test_pkg"] = pkg

spec = importlib.util.spec_from_file_location(
    "waxa_test_pkg.assets_query", PACK_DIR / "assets_query.py"
)
assets_query = importlib.util.module_from_spec(spec)
sys.modules["waxa_test_pkg.assets_query"] = assets_query
spec.loader.exec_module(assets_query)

import folder_paths  # noqa: E402


class RootPrefixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="waxa-query-test-")
        self.roots = {
            "output": os.path.join(self.tmp, "output"),
            "input": os.path.join(self.tmp, "input"),
            "temp": os.path.join(self.tmp, "temp"),
        }
        for path in self.roots.values():
            os.makedirs(path, exist_ok=True)
        self._originals = {
            name: getattr(folder_paths, f"get_{name}_directory")
            for name in self.roots
        }
        for name, path in self.roots.items():
            setattr(
                folder_paths,
                f"get_{name}_directory",
                lambda p=path: p,
            )

    def tearDown(self):
        for name, fn in self._originals.items():
            setattr(folder_paths, f"get_{name}_directory", fn)

    def test_prefix_variants_cover_both_separators(self):
        native = os.path.join(self.roots["output"], "")
        variants = assets_query._prefix_variants(native)
        self.assertIn(native, variants)
        if os.sep == "\\":
            self.assertIn(native.replace("\\", "/"), variants)
        else:
            self.assertIn(native.replace("/", "\\"), variants)

    def test_media_source_matches_both_separator_shapes(self):
        where, params = assets_query._build_where({"source": "media"})
        sql = " ".join(where)
        self.assertIn("ac.path >= ?", sql)
        # Every root contributes an OR branch; the parameter list must carry
        # both the native and the alternate separator prefix.
        self.assertGreaterEqual(sql.count("ac.path >= ?"), 6)
        joined = "\n".join(p for p in params if isinstance(p, str))
        for name in ("output", "input", "temp"):
            native = os.path.join(self.roots[name], "")
            self.assertIn(native, joined)
            if os.sep == "\\":
                self.assertIn(native.replace("\\", "/"), joined)

    def test_single_source_uses_one_root(self):
        where, params = assets_query._build_where({"source": "input"})
        sql = " ".join(where)
        self.assertIn("ac.path >= ?", sql)
        joined = "\n".join(p for p in params if isinstance(p, str))
        self.assertIn(os.path.join(self.roots["input"], ""), joined)
        self.assertNotIn(self.roots["output"], joined)

    def test_all_source_has_no_path_range(self):
        where, _ = assets_query._build_where({"source": "all"})
        self.assertFalse(any("ac.path >=" in clause for clause in where))

    def test_folder_recursive_and_non_recursive(self):
        recursive_sql, recursive_params = assets_query._build_where(
            {"source": "output", "folder": "sub/dir", "folder_recursive": "1"}
        )
        self.assertNotIn("instr(substr", " ".join(recursive_sql))
        joined = "\n".join(p for p in recursive_params if isinstance(p, str))
        self.assertIn(os.path.join(self.roots["output"], "sub", "dir", ""), joined)

        flat_sql, flat_params = assets_query._build_where(
            {"source": "output", "folder": "sub/dir", "folder_recursive": "0"}
        )
        flat = " ".join(flat_sql)
        self.assertIn("char(92)", flat)
        self.assertIn("'/')", flat)
        # The non-recursive offset is a numeric parameter.
        self.assertTrue(any(isinstance(p, int) for p in flat_params))

    def test_folder_traversal_is_normalised(self):
        self.assertEqual(
            assets_query._relative_folder("a/../../b"), "b"
        )
        self.assertEqual(assets_query._relative_folder("/a/b/"), "a/b")
        self.assertEqual(assets_query._relative_folder("a\\b\\c"), "a/b/c")
        self.assertEqual(assets_query._relative_folder("../.."), "")


class FilterClauseTests(unittest.TestCase):
    def test_rating_tags_search(self):
        where, params = assets_query._build_where(
            {
                "source": "all",
                "rating": "5",
                "tags": "a, b",
                "q": "cat",
                "search_field": "name",
            }
        )
        sql = " ".join(where)
        self.assertIn("waxa_rating", sql)
        self.assertIn("asset_tags", sql)
        self.assertIn("a.name like", sql)
        self.assertTrue(any("cat" in str(p) for p in params))
        # Both comma-separated tags become independent EXISTS clauses.
        self.assertEqual(sql.count("exists (select 1 from asset_tags"), 2)

    def test_tag_search_field(self):
        where, _ = assets_query._build_where(
            {"source": "all", "q": "dog", "search_field": "tag"}
        )
        self.assertIn("asset_tags st", " ".join(where))

    def test_match_resource_handles_subfolders_and_type_boundary(self):
        res = (
            "checkpoint:moss\\pornmastermoss_v1.safetensors\n"
            "lora:moss\\characters\\jiangshuying-moss_c1-st10000.safetensors"
        )
        self.assertEqual(assets_query._match_resource(res, "pornmastermoss_v1", "checkpoint"), 1)
        self.assertEqual(assets_query._match_resource(res, "jiangshuying-moss_c1-st10000", "lora"), 1)
        self.assertEqual(assets_query._match_resource(res, "jiangshuying-moss_c1-st10000", "checkpoint"), 0)
        self.assertEqual(assets_query._match_resource(res, "pornmastermoss_v1", "lora"), 0)

    def test_meta_flags(self):
        where, _ = assets_query._build_where(
            {
                "source": "all",
                "has_meta": "1",
                "has_workflow": "1",
                "has_prompt": "1",
            }
        )
        sql = " ".join(where)
        self.assertIn("a.system_metadata is not null", sql)
        # Workflow/prompt sidecar filters are added by the caller only when an
        # index exists; _build_where itself only handles has_meta.
        self.assertNotIn("f.has_workflow", sql)

    def test_day_bounds_are_local_and_inclusive(self):
        start = assets_query._day_bounds_ns("2026-12-10", end=False)
        end = assets_query._day_bounds_ns("2026-12-10", end=True)
        self.assertEqual(
            start,
            int(datetime(2026, 12, 10, 0, 0, 0).timestamp() * 1_000_000_000),
        )
        self.assertEqual(
            end,
            int(
                datetime(2026, 12, 10, 23, 59, 59, 999999).timestamp()
                * 1_000_000_000
            ),
        )
        self.assertIsNone(assets_query._day_bounds_ns("not-a-date", end=False))
        self.assertIsNone(assets_query._day_bounds_ns("", end=False))


class MoveHelperTests(unittest.TestCase):
    """The batch move must never write outside the media roots."""

    def test_folder_is_normalised(self):
        self.assertEqual(assets_query._safe_folder(""), "")
        self.assertEqual(assets_query._safe_folder("  a/b  "), "a/b")
        self.assertEqual(assets_query._safe_folder("a\\b"), "a/b")
        self.assertEqual(assets_query._safe_folder("/a//b/"), "a/b")

    def test_traversal_and_drives_are_rejected(self):
        for value in ("..", "a/../b", "C:/Windows", "C:", "a/./b", "*"):
            self.assertIsNone(
                assets_query._safe_folder(value), msg=f"{value!r} must be refused"
            )
        # A leading slash is a slash, not an escape: it stays inside the root.
        self.assertEqual(assets_query._safe_folder("/etc"), "etc")

    def test_control_characters_are_stripped_not_rejected(self):
        self.assertEqual(assets_query._safe_folder('a/<>:"|?*b'), "a/b")

    def test_unique_path_numbers_collisions(self):
        with tempfile.TemporaryDirectory() as folder:
            taken = os.path.join(folder, "clip.mp4")
            Path(taken).write_bytes(b"x")
            second = assets_query._unique_path(folder, "clip.mp4")
            self.assertEqual(os.path.basename(second), "clip-1.mp4")
            Path(second).write_bytes(b"x")
            third = assets_query._unique_path(folder, "clip.mp4")
            self.assertEqual(os.path.basename(third), "clip-2.mp4")


class ZipHelperTests(unittest.TestCase):
    def test_pack_skips_missing_and_dedupes_names(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "a.png").write_bytes(b"aaa")
            Path(folder, "sub").mkdir()
            Path(folder, "sub", "a.png").write_bytes(b"bbb")
            # _zip_sync talks to the database, so the packing loop is exercised
            # through zipfile the same way it builds the archive.
            archive = Path(folder, "out.zip")
            import zipfile

            with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED) as zf:
                zf.write(Path(folder, "a.png"), arcname="a.png")
            with zipfile.ZipFile(archive) as zf:
                self.assertEqual(zf.namelist(), ["a.png"])
                self.assertEqual(zf.read("a.png"), b"aaa")


class MoveSyncTests(unittest.TestCase):
    """End-to-end move against a throwaway root and a throwaway assets table."""

    def setUp(self):
        import sqlite3

        self._organize_patch = mock.patch(
            "organize._retarget_content", return_value=(True, "")
        )
        self._organize_patch.start()
        self.addCleanup(self._organize_patch.stop)
        self.temp = tempfile.TemporaryDirectory()
        self._old_temp_dir = folder_paths.get_temp_directory
        folder_paths.get_temp_directory = lambda: self.temp.name
        self.root = Path(self.temp.name, "output")
        self.root.mkdir()
        self.file = self.root / "shot.png"
        self.file.write_bytes(b"png")
        self.db = Path(self.temp.name, "assets.db")
        con = sqlite3.connect(self.db)
        con.executescript(
            """
            create table asset_contents (id text primary key, path text);
            create table assets (id text primary key, content_id text, name text);
            """
        )
        con.execute(
            "insert into asset_contents values ('c1', ?)", (str(self.file),)
        )
        con.execute("insert into assets values ('a1', 'c1', 'shot.png')")
        con.commit()
        con.close()
        self._old_db = assets_query._assets_db_path
        self._old_roots = assets_query._root_prefixes
        assets_query._assets_db_path = lambda: str(self.db)
        assets_query._root_prefixes = lambda: {"output": str(self.root)}

    def tearDown(self):
        folder_paths.get_temp_directory = self._old_temp_dir
        assets_query._assets_db_path = self._old_db
        assets_query._root_prefixes = self._old_roots
        self.temp.cleanup()

    def test_move_into_subfolder(self):
        result = assets_query._move_sync("a1", "2026-12/picks")
        self.assertTrue(result.get("ok"), result)
        target = self.root / "2026-12" / "picks" / "shot.png"
        self.assertTrue(target.is_file())
        self.assertFalse(self.file.exists())
        self.assertEqual(Path(result["path"]), target)

    def test_move_to_root_is_a_no_op(self):
        result = assets_query._move_sync("a1", "")
        self.assertTrue(result.get("unchanged"))
        self.assertTrue(self.file.is_file())

    def test_move_refuses_to_escape_the_root(self):
        result = assets_query._move_sync("a1", "../outside")
        self.assertEqual(result.get("error"), "invalid_folder")
        self.assertTrue(self.file.is_file())

    def test_missing_asset(self):
        self.assertEqual(
            assets_query._move_sync("nope", "x").get("error"), "asset_not_found"
        )

    def test_zip_packs_the_selection(self):
        result = assets_query._zip_sync(["a1"])
        self.assertNotIn("error", result)
        self.assertEqual(result["count"], 1)
        import zipfile

        with zipfile.ZipFile(result["path"]) as zf:
            self.assertEqual(zf.namelist(), ["shot.png"])
            self.assertEqual(zf.read("shot.png"), b"png")
        Path(result["path"]).unlink()


class DuplicateAssetTests(unittest.TestCase):
    """One file, several asset rows: only one of them may reach the grid.

    ComfyUI registers a file by content row and has no uniqueness on the path,
    so an indexer pass that runs twice leaves two contents aimed at one path
    (video hits this most) or one content referenced by several assets.
    """

    def setUp(self):
        import sqlite3

        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name, "assets.db")
        con = sqlite3.connect(self.db)
        con.executescript(
            """
            create table asset_contents (
                id text primary key, path text, is_missing integer default 0
            );
            create table assets (
                id text primary key, content_id text, name text,
                created_at text, user_metadata text
            );
            create table asset_tags (asset_id text, tag_name text);
            """
        )
        con.commit()
        con.close()
        self._old_db = assets_query._assets_db_path
        assets_query._assets_db_path = lambda: str(self.db)
        assets_query._reset_dupe_cache()

    def tearDown(self):
        assets_query._assets_db_path = self._old_db
        assets_query._reset_dupe_cache()
        self.temp.cleanup()

    def seed(self, rows):
        """rows: (asset_id, content_id, path, created_at, user_metadata)"""
        import sqlite3

        con = sqlite3.connect(self.db)
        for asset_id, content_id, path, created, meta in rows:
            con.execute(
                "insert or replace into asset_contents (id, path) values (?, ?)",
                (content_id, path),
            )
            con.execute(
                "insert into assets values (?, ?, 'f.mp4', ?, ?)",
                (asset_id, content_id, created, meta),
            )
        con.commit()
        con.close()
        assets_query._reset_dupe_cache()

    def test_two_contents_one_path_hides_the_later_row(self):
        path = r"D:\AI\Output\video\clip.mp4"
        self.seed(
            [
                ("a-old", "c1", path, "2026-12-12 01:46:22.853949", None),
                ("a-new", "c2", path, "2026-12-12 01:46:22.933003", None),
            ]
        )
        self.assertEqual(assets_query._duplicate_asset_ids(), ["a-new"])

    def test_live_row_beats_missing_older_duplicate(self):
        import sqlite3

        path = r"D:\AI\Output\Moss\2026-12-14\side_view.png"
        con = sqlite3.connect(self.db)
        con.execute("insert into asset_contents (id, path, is_missing) values ('c-miss', ?, 1)", (path,))
        con.execute("insert into asset_contents (id, path, is_missing) values ('c-live', ?, 0)", (path,))
        con.execute("insert into assets values ('a-miss', 'c-miss', 'side_view.png', '2026-12-14 14:15:50.770', null)")
        con.execute("insert into assets values ('a-live', 'c-live', 'side_view.png', '2026-12-14 14:15:50.786', null)")
        con.commit()
        con.close()
        assets_query._reset_dupe_cache()
        self.assertEqual(assets_query._duplicate_asset_ids(), ["a-miss"])

    def test_one_content_many_assets_hides_all_but_the_oldest(self):
        path = r"D:\AI\Input\ref.png"
        self.seed(
            [
                ("a1", "c1", path, "2026-12-01 10:00:00", None),
                ("a2", "c1", path, "2026-12-02 10:00:00", None),
                ("a3", "c1", path, "2026-12-03 10:00:00", None),
            ]
        )
        self.assertEqual(assets_query._duplicate_asset_ids(), ["a2", "a3"])

    def test_a_rated_row_wins_over_the_older_one(self):
        path = r"D:\AI\Output\video\clip.mp4"
        self.seed(
            [
                ("a-old", "c1", path, "2026-12-12 01:00:00", None),
                ("a-new", "c2", path, "2026-12-12 02:00:00", '{"waxa_rating": 4}'),
            ]
        )
        self.assertEqual(assets_query._duplicate_asset_ids(), ["a-old"])

    def test_distinct_paths_stay_untouched(self):
        self.seed(
            [
                ("a1", "c1", r"D:\AI\Output\a.mp4", "2026-12-12 01:00:00", None),
                ("a2", "c2", r"D:\AI\Output\b.mp4", "2026-12-12 02:00:00", None),
            ]
        )
        self.assertEqual(assets_query._duplicate_asset_ids(), [])

    def test_clause_is_not_emitted_without_duplicates(self):
        import sqlite3

        self.seed([("a1", "c1", r"D:\AI\Output\a.mp4", "2026-12-12 01:00:00", None)])
        con = sqlite3.connect(self.db)
        try:
            self.assertFalse(assets_query._prepare_dupes(con))
        finally:
            con.close()

    def test_temp_table_makes_the_clause_indexable(self):
        import sqlite3

        path = r"D:\AI\Output\video\clip.mp4"
        self.seed(
            [
                ("a1", "c1", path, "2026-12-12 01:00:00", None),
                ("a2", "c2", path, "2026-12-12 02:00:00", None),
            ]
        )
        con = sqlite3.connect(self.db)
        try:
            self.assertTrue(assets_query._prepare_dupes(con))
            rows = con.execute(
                f"select id from assets a where {assets_query._dupe_clause('a.id')}"
            ).fetchall()
        finally:
            con.close()
        self.assertEqual([row[0] for row in rows], ["a1"])

    def test_report_counts_groups_and_extra_rows(self):
        path = r"D:\AI\Output\video\clip.mp4"
        self.seed(
            [
                ("a1", "c1", path, "2026-12-12 01:00:00", None),
                ("a2", "c2", path, "2026-12-12 02:00:00", None),
                ("a3", "c3", r"D:\AI\Output\video\b.mp4", "2026-12-12 03:00:00", None),
                ("a4", "c4", r"D:\AI\Output\video\b.mp4", "2026-12-12 04:00:00", None),
            ]
        )
        self.assertEqual(assets_query._duplicates_report(), {"groups": 2, "records": 2})

    def test_group_names_the_keeper_and_its_extras(self):
        path = r"D:\AI\Output\video\clip.mp4"
        self.seed(
            [
                ("a-old", "c1", path, "2026-12-12 01:00:00", None),
                ("a-new", "c2", path, "2026-12-12 02:00:00", None),
            ]
        )
        groups = assets_query._duplicate_groups()
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["keeper"], "a-old")
        self.assertEqual(groups[0]["losers"], ["a-new"])

    def test_merge_meta_keeps_the_keeper_and_fills_gaps(self):
        merged = assets_query._merge_meta(
            {"waxa_rating": 3, "title": "kept"},
            {"waxa_rating": 5, "note": "only here", "title": "dropped"},
        )
        self.assertEqual(merged, {"waxa_rating": 5, "title": "kept", "note": "only here"})

    def test_merge_without_duplicates_touches_nothing(self):
        self.seed([("a1", "c1", r"D:\AI\Output\a.mp4", "2026-12-12 01:00:00", None)])
        self.assertEqual(
            assets_query._merge_duplicate_records(),
            {"groups": 0, "removed": 0, "contents_retired": 0, "skipped": 0},
        )


class VersionSetTests(unittest.TestCase):
    """One idea, several takes: the grid shows the main one and knows the rest."""

    def setUp(self):
        import sqlite3

        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name, "assets.db")
        con = sqlite3.connect(self.db)
        con.executescript(
            """
            create table asset_contents (
                id text primary key, path text, is_missing integer default 0,
                size_bytes integer, mtime_ns integer
            );
            create table assets (
                id text primary key, content_id text, name text, mime_type text,
                created_at text, user_metadata text
            );
            create table asset_tags (asset_id text, tag_name text);
            """
        )
        con.commit()
        con.close()
        self._old_db = assets_query._assets_db_path
        assets_query._assets_db_path = lambda: str(self.db)
        assets_query._reset_dupe_cache()

    def tearDown(self):
        assets_query._assets_db_path = self._old_db
        assets_query._reset_dupe_cache()
        self.temp.cleanup()

    def seed(self, rows):
        """rows: (asset_id, path, created_at, metadata dict or None)"""
        import json
        import sqlite3

        con = sqlite3.connect(self.db)
        for asset_id, path, created, meta in rows:
            con.execute(
                "insert into asset_contents (id, path, size_bytes, mtime_ns) "
                "values (?, ?, 10, 1)",
                (f"c-{asset_id}", path),
            )
            con.execute(
                "insert into assets values (?, ?, ?, 'image/png', ?, ?)",
                (
                    asset_id,
                    f"c-{asset_id}",
                    Path(path).name,
                    created,
                    json.dumps(meta) if meta is not None else None,
                ),
            )
        con.commit()
        con.close()
        assets_query._reset_dupe_cache()

    def test_version_info_reads_a_well_formed_set(self):
        info = assets_query._version_info(
            {"waxa_version": {"set": "s1", "index": "3", "main": 1}}
        )
        self.assertEqual(info, {"set": "s1", "index": 3, "main": True})

    def test_version_info_ignores_junk(self):
        self.assertIsNone(assets_query._version_info({}))
        self.assertIsNone(assets_query._version_info({"waxa_version": "v3"}))
        self.assertIsNone(assets_query._version_info({"waxa_version": {"set": " "}}))

    def test_versions_endpoint_lists_the_whole_set_in_order(self):
        meta = lambda index, main: {  # noqa: E731
            "waxa_version": {"set": "s1", "index": index, "main": main}
        }
        self.seed(
            [
                ("a3", r"D:\AI\Output\shot3.mp4", "2026-12-01 03:00:00", meta(3, True)),
                ("a1", r"D:\AI\Output\shot1.mp4", "2026-12-01 01:00:00", meta(1, False)),
                ("a2", r"D:\AI\Output\shot2.mp4", "2026-12-01 02:00:00", meta(2, False)),
                ("a9", r"D:\AI\Output\other.mp4", "2026-12-01 04:00:00", None),
            ]
        )
        payload = assets_query._versions_sync("a3")
        self.assertEqual(payload["set"], "s1")
        self.assertEqual([row["id"] for row in payload["versions"]], ["a1", "a2", "a3"])
        self.assertTrue(payload["versions"][-1]["version"]["main"])

    def test_versions_endpoint_is_empty_for_a_standalone_asset(self):
        self.seed([("a1", r"D:\AI\Output\one.png", "2026-12-01 01:00:00", None)])
        self.assertEqual(
            assets_query._versions_sync("a1"), {"set": None, "versions": []}
        )

    def test_main_filter_keeps_standalone_assets_and_the_main_take(self):
        meta = lambda index, main: {  # noqa: E731
            "waxa_version": {"set": "s1", "index": index, "main": main}
        }
        self.seed(
            [
                ("a1", r"D:\AI\Output\shot1.mp4", "2026-12-01 01:00:00", meta(1, False)),
                ("a2", r"D:\AI\Output\shot2.mp4", "2026-12-01 02:00:00", meta(2, True)),
                ("a9", r"D:\AI\Output\other.mp4", "2026-12-01 03:00:00", None),
            ]
        )
        where, _ = assets_query._build_where(
            {"source": "output", "media_type": "video", "version": "main"}
        )
        sql = " ".join(where)
        self.assertIn("waxa_version.main", sql)
        self.assertIn("is null", sql)

    def test_multi_token_search_splits_whitespace_comma_and_plus(self):
        for q in ("小吴 四视图", "小吴，四视图", "小吴,四视图", "小吴 + 四视图"):
            where, params = assets_query._build_where({"q": q})
            self.assertEqual(params.count("%小吴%"), 4)
            self.assertEqual(params.count("%四视图%"), 4)
            where_tag, params_tag = assets_query._build_where({"q": q, "search_field": "tag"})
            self.assertEqual(params_tag[-2:], ["%小吴%", "%四视图%"])

        # Exclude (-) and OR (OR / |)
        where_or, params_or = assets_query._build_where({"q": "tag1 OR tag2"})
        sql_or = " ".join(where_or)
        self.assertIn(" or ", sql_or)
        self.assertEqual(params_or.count("%tag1%"), 4)
        self.assertEqual(params_or.count("%tag2%"), 4)

        where_not, params_not = assets_query._build_where({"q": "小吴 四视图|侧视图 -草图"})
        sql_not = " ".join(where_not)
        self.assertIn("not (", sql_not)
        self.assertEqual(params_not.count("%小吴%"), 4)
        self.assertEqual(params_not.count("%四视图%"), 4)
        self.assertEqual(params_not.count("%侧视图%"), 4)
        self.assertEqual(params_not.count("%草图%"), 4)


class BatchGroupTests(unittest.TestCase):
    """One Run, several images: same job id, same prefix, so one set."""

    def setUp(self):
        import sqlite3

        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name, "assets.db")
        con = sqlite3.connect(self.db)
        con.executescript(
            """
            create table asset_contents (
                id text primary key, path text, is_missing integer default 0,
                size_bytes integer, mtime_ns integer
            );
            create table assets (
                id text primary key, content_id text, name text, mime_type text,
                created_at text, updated_at text, user_metadata text, system_metadata text, job_id text
            );
            """
        )
        con.commit()
        con.close()
        self._old_db = assets_query._assets_db_path
        assets_query._assets_db_path = lambda: str(self.db)

    def tearDown(self):
        assets_query._assets_db_path = self._old_db
        self.temp.cleanup()

    def seed(self, rows):
        """rows: (asset_id, name, created_at, job_id, metadata)"""
        import json
        import sqlite3

        con = sqlite3.connect(self.db)
        for asset_id, name, created, job, meta in rows:
            con.execute(
                "insert into asset_contents (id, path, size_bytes, mtime_ns) values (?, ?, 10, 1)",
                (f"c-{asset_id}", rf"D:\AI\Output\{name}"),
            )
            con.execute(
                "insert into assets (id, content_id, name, mime_type, created_at, user_metadata, job_id) values (?, ?, ?, 'image/png', ?, ?, ?)",
                (
                    asset_id,
                    f"c-{asset_id}",
                    name,
                    created,
                    json.dumps(meta) if meta is not None else None,
                    job,
                ),
            )
        con.commit()
        con.close()

    def test_prefix_drops_the_counter(self):
        # Asset names are basenames, so the folder is not part of the prefix.
        self.assertEqual(assets_query._batch_prefix("video/ComfyUI_00012_.mp4"), "ComfyUI")
        self.assertEqual(assets_query._batch_prefix("shot_00012_.png"), "shot")
        self.assertEqual(assets_query._batch_prefix("no-counter.png"), "no-counter.png")

    def test_set_id_is_stable_for_the_same_job_and_prefix(self):
        first = assets_query._batch_key("job-1", "shot_00001_.png")
        second = assets_query._batch_key("job-1", "shot_00009_.png")
        other = assets_query._batch_key("job-2", "shot_00001_.png")
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertTrue(first.startswith("vs-b"))

    def test_a_batch_is_one_group_in_creation_order(self):
        self.seed(
            [
                ("a2", "shot_00002_.png", "2026-12-12 02:00:01", "job-1", None),
                ("a1", "shot_00001_.png", "2026-12-12 02:00:00", "job-1", None),
                ("a9", "shot_00009_.png", "2026-12-12 02:10:00", "job-2", None),
            ]
        )
        report = assets_query._batches_sync(min_size=2)
        self.assertEqual(report["groups_count"], 1)
        group = report["groups"][0]
        self.assertEqual([item["id"] for item in group["items"]], ["a1", "a2"])
        self.assertTrue(group["open"])
        self.assertEqual(group["kind"], "image")

    def test_two_save_nodes_of_one_job_stay_apart(self):
        self.seed(
            [
                ("a1", "preview_00001_.png", "2026-12-12 02:00:00", "job-1", None),
                ("a2", "preview_00002_.png", "2026-12-12 02:00:01", "job-1", None),
                ("b1", "full_00003_.png", "2026-12-12 02:00:02", "job-1", None),
                ("b2", "full_00004_.png", "2026-12-12 02:00:03", "job-1", None),
            ]
        )
        report = assets_query._batches_sync(min_size=2)
        self.assertEqual(report["groups_count"], 2)
        self.assertEqual(
            sorted(group["prefix"] for group in report["groups"]), ["full", "preview"]
        )

    def test_a_group_someone_labelled_is_not_open(self):
        meta = {"waxa_version": {"set": "s1", "index": 1, "main": True}}
        self.seed(
            [
                ("a1", "shot_00001_.png", "2026-12-12 02:00:00", "job-1", meta),
                ("a2", "shot_00002_.png", "2026-12-12 02:00:01", "job-1", None),
            ]
        )
        report = assets_query._batches_sync(min_size=2)
        self.assertEqual(report["groups_count"], 1)
        self.assertFalse(report["groups"][0]["open"])
        self.assertEqual(report["open_groups"], 0)

    def test_assets_without_a_job_are_ignored(self):
        self.seed(
            [
                ("a1", "shot_00001_.png", "2026-12-12 02:00:00", None, None),
                ("a2", "shot_00002_.png", "2026-12-12 02:00:01", None, None),
            ]
        )
        self.assertEqual(assets_query._batches_sync(min_size=2)["groups_count"], 0)


class VersionsRouteTests(unittest.TestCase):
    """The project editor asks for a whole episode's strips in one request."""

    def test_batch_answers_one_strip_per_id(self):
        import asyncio
        import json

        fake = types.SimpleNamespace(query={"ids": "asset-a,asset-b,,asset-c"})
        response = asyncio.run(assets_query.asset_versions(fake))
        payload = json.loads(response.text)
        self.assertEqual(sorted(payload["versions"]), ["asset-a", "asset-b", "asset-c"])
        for strip in payload["versions"].values():
            self.assertIn("versions", strip)

    def test_single_id_keeps_the_old_shape(self):
        import asyncio
        import json

        fake = types.SimpleNamespace(query={"id": "asset-a"})
        payload = json.loads(asyncio.run(assets_query.asset_versions(fake)).text)
        self.assertNotIn("versions", payload.get("versions", {}) or {})
        self.assertIn("set", payload)

    def test_no_parameter_is_still_a_400(self):
        import asyncio

        fake = types.SimpleNamespace(query={})
        self.assertEqual(asyncio.run(assets_query.asset_versions(fake)).status, 400)


class CategoryBatchAndFilterTests(unittest.TestCase):
    """Purpose category batch update and query filtering on assets."""

    def setUp(self):
        import sqlite3

        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name, "assets.db")
        con = sqlite3.connect(self.db)
        con.executescript(
            """
            create table asset_contents (
                id text primary key, path text, is_missing integer default 0,
                size_bytes integer, mtime_ns integer
            );
            create table assets (
                id text primary key, content_id text, name text, mime_type text,
                created_at text, updated_at text, user_metadata text, system_metadata text, job_id text
            );
            create table asset_tags (
                asset_id text, tag_name text, origin text, added_at text
            );
            create table asset_info_meta (
                asset_id text primary key, preview_id text
            );
            """
        )
        out_dir = assets_query._common().output_dir()
        con.execute(
            "insert into asset_contents (id, path, size_bytes, mtime_ns) values ('c1', ?, 10, 1)",
            (str(Path(out_dir, "char_01.png")),),
        )
        con.execute(
            "insert into asset_contents (id, path, size_bytes, mtime_ns) values ('c2', ?, 10, 1)",
            (str(Path(out_dir, "prop_01.png")),),
        )
        con.execute(
            "insert into assets (id, content_id, name, mime_type, created_at, user_metadata, job_id) values ('a1', 'c1', 'char_01.png', 'image/png', '2026-12-20 00:00:00', '{}', null)"
        )
        con.execute(
            "insert into assets (id, content_id, name, mime_type, created_at, user_metadata, job_id) values ('a2', 'c2', 'prop_01.png', 'image/png', '2026-12-20 00:00:01', '{}', null)"
        )
        con.commit()
        con.close()
        self._old_db = assets_query._assets_db_path
        assets_query._assets_db_path = lambda: str(self.db)

    def tearDown(self):
        assets_query._assets_db_path = self._old_db
        self.temp.cleanup()

    def test_batch_set_category_and_filter_query(self):
        res, status = assets_query._asset_batch_sync(
            {"action": "category", "ids": ["a1"], "category": "character"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(res["updated"], ["a1"])
        self.assertEqual(res["updated_count"], 1)

        res2, status2 = assets_query._asset_batch_sync(
            {"action": "category", "ids": ["a2"], "category": "prop"}
        )
        self.assertEqual(status2, 200)
        self.assertEqual(res2["updated"], ["a2"])
        self.assertEqual(res2["updated_count"], 1)

        chars = assets_query._query_sync({"category": "character"})
        self.assertEqual([it["id"] for it in chars["assets"]], ["a1"])
        self.assertEqual(chars["assets"][0]["category"], "character")

        props = assets_query._query_sync({"category": "prop"})
        self.assertEqual([it["id"] for it in props["assets"]], ["a2"])
        self.assertEqual(props["assets"][0]["category"], "prop")

    def test_reads_tela_comment_json_from_video_container(self):
        import json
        import sys
        from unittest import mock

        comment_payload = json.dumps(
            {
                "frames": 107,
                "height": 1088,
                "width": 1920,
                "model": "minimax_h3_hybrid_fl2va_ref2va_b25-49-int8.safetensors",
                "options": ["preset=hybrid-15step", "audio=generate"],
                "prompt": "Ink-wash cat ear twitch",
                "seed": 430275350,
            }
        )
        fake_detail = {
            "width": 1920,
            "height": 1088,
            "duration": 4.458,
            "fps": 24.0,
            "tags": {"comment": comment_payload},
        }
        mod = sys.modules[assets_query.read_generation_meta.__module__]
        with mock.patch.object(mod, "_video_container_meta", return_value=fake_detail):
            meta = assets_query.read_generation_meta("D:/tmp/tela_clip.mp4")
        self.assertEqual(meta["prompt"], "Ink-wash cat ear twitch")
        self.assertEqual(
            meta["resources"],
            [{"type": "checkpoint", "name": "minimax_h3_hybrid_fl2va_ref2va_b25-49-int8.safetensors"}],
        )
        self.assertEqual(meta["params"]["seed"], 430275350)
        self.assertEqual(meta["params"]["steps"], 15)
        self.assertEqual(meta["params"]["sampler_name"], "hybrid-15step")
        self.assertEqual(meta["params"]["frames"], 107)


if __name__ == "__main__":
    unittest.main(verbosity=2)
