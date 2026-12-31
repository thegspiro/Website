"""Addresses for the site's stylesheets, scripts, icons and fonts that change
when any file in static/ does.

Browsers and Cloudflare keep these files for hours. With fixed addresses, the
first visits after an update draw the new page with some of the old files. The
version is a folder in the address (/static/v-1a2b3c4d5e6f/css/public.css), so
whatever a stylesheet imports or shows by a relative address gets it too.
The addresses without a version still work.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from fastapi.staticfiles import StaticFiles
from starlette.types import Scope

STATIC_DIR = Path(__file__).resolve().parent / "static"

_VERSION_FOLDER = re.compile(r"^v-[0-9a-f]{12}[/\\]")


def static_version(root: Path) -> str:
    """A short hash of every file under root, by name and content."""
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        for part in (path.relative_to(root).as_posix().encode(), path.read_bytes()):
            digest.update(len(part).to_bytes(8, "big"))
            digest.update(part)
    return digest.hexdigest()[:12]


STATIC_URL = f"/static/v-{static_version(STATIC_DIR)}"


def asset(path: str) -> str:
    """The versioned address of a file in static/, such as css/public.css."""
    return f"{STATIC_URL}/{path}"


class VersionedStaticFiles(StaticFiles):
    """Serves static/ with or without a version folder in the address. Any
    version gets the current file, so a page opened before an update works."""

    def get_path(self, scope: Scope) -> str:
        return _VERSION_FOLDER.sub("", super().get_path(scope), count=1)
