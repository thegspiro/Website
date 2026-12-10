from __future__ import annotations

import os
import shutil
from pathlib import Path

SHA_A = "a" * 40
SHA_B = "b" * 40
HELP_CSP = "default-src 'self'; script-src 'self' 'sha256-test'"


def make_release(
    help_dir: Path, sha: str, pages: dict[str, str], csp: str = HELP_CSP, build: int = 0
) -> Path:
    name = f"{sha}-{build:016x}"
    release = help_dir / "releases" / name
    for rel, body in pages.items():
        target = release / "site" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, "utf-8")
    (release / "csp").write_text(csp, "utf-8")
    link = help_dir / "current"
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(Path("releases") / name)
    return release


def clear_help(help_dir: Path) -> None:
    link = help_dir / "current"
    if link.is_symlink() or link.exists():
        link.unlink()
    shutil.rmtree(help_dir / "releases", ignore_errors=True)
    os.makedirs(help_dir, exist_ok=True)
