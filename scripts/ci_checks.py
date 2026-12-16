"""Fast repository checks that do not need a running ComfyUI."""

from __future__ import annotations

import compileall
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def fail(message: str) -> None:
    print(f"[ci] {message}", file=sys.stderr)
    raise SystemExit(1)


def check_python_compile() -> None:
    if not compileall.compile_dir(
        str(ROOT),
        quiet=1,
        maxlevels=5,
        rx=re.compile(r"(?:[\\/])(?:\.git|node_modules|__pycache__)(?:[\\/])"),
    ):
        fail("Python compileall failed")


def check_versions() -> None:
    sys.path.insert(0, str(ROOT))
    import waxa_version  # noqa: PLC0415

    version = waxa_version.VERSION
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.MULTILINE)
    if not match or match.group(1) != version:
        fail(
            f"pyproject version {match.group(1) if match else '<missing>'} "
            f"!= waxa_version.VERSION {version}"
        )
    version_js = (ROOT / "web" / "waxa" / "version.js").read_text(encoding="utf-8")
    if not re.search(rf'["\']{re.escape(version)}["\']', version_js):
        fail(f"web/waxa/version.js fallback does not match {version}")

    # Query-string versions in source pages/markup must use the same value.
    for path in [
        *(ROOT / "web").glob("*.js"),
        *(ROOT / "web" / "waxa").glob("*.js"),
        *(ROOT).glob("*.py"),
    ]:
        text = path.read_text(encoding="utf-8", errors="ignore")
        for found in re.findall(r"\?v=(\d+\.\d+\.\d+)", text):
            if found != version:
                fail(f"stale version {found} in {path.relative_to(ROOT)}")


def check_javascript() -> None:
    node = "node"
    files = [
        *sorted((ROOT / "web").glob("*.js")),
        *sorted((ROOT / "web" / "waxa").glob("*.js")),
    ]
    for path in files:
        result = subprocess.run(
            [node, "--check", str(path)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            fail(
                f"node --check failed for {path.relative_to(ROOT)}:\n"
                f"{result.stderr.strip()}"
            )
    print(f"[ci] checked {len(files)} JavaScript modules")


def main() -> None:
    check_python_compile()
    check_versions()
    check_javascript()
    print("[ci] repository checks passed")


if __name__ == "__main__":
    main()
