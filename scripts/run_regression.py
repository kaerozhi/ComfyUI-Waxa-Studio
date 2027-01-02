"""Run the stable offline regression files one by one (CI and local use)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = (
    "test_phase2_hardening.py",
    "test_phase3_optimization.py",
    "test_projects.py",
    "test_validation.py",
    "test_v080_standalone.py",
    "test_security.py",
    "test_assets_query.py",
    "test_civitai_publish.py",
    "test_montage.py",
    "test_stitch.py",
    "test_thumbs.py",
    "test_organize.py",
    "test_group_ops.py",
    "test_tools.py",
    "test_save_prefix.py",
    "test_standalone_paths.py",
    "test_prompt_extract.py",
    "test_output_watcher_and_mv.py",
    "test_colors_and_autotagger.py",
    "test_long_take_22f.py",
)


def main() -> None:
    for pattern in PATTERNS:
        print(f"[regression] {pattern}", flush=True)
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "unittest",
                "discover",
                "-s",
                "tests",
                "-p",
                pattern,
                "-q",
            ],
            cwd=str(ROOT),
        )
        if result.returncode:
            raise SystemExit(result.returncode)
    print("[regression] all stable suites passed")


if __name__ == "__main__":
    main()
