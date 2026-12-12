"""Copy app screenshots from a checkout of The Logbook into the site.

The public pages show screenshots of The Logbook's demo department (the
"Oakville Fire Department", made-up data), taken from the app's own training
guides. Run this after those guides refresh their images:

    python3 scripts/refresh_screenshots.py /path/to/the-logbook

Each picture is cropped to the top of the screen, resized and saved as WebP
in a full and a half width, so pages can offer the smaller one to phones. A
"-detail" pair leaves out the app's side menu, so the module itself is large
enough to read in the smaller tiles.
Needs Pillow with WebP support (pip install Pillow==13.0.0).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image

OUT = Path(__file__).resolve().parent.parent / "backend" / "app" / "static" / "img" / "screens"
WIDTH = 1440
HEIGHT = 900
SIDEBAR = 256  # width of the app's side menu in a 1440px screenshot
DETAIL = (WIDTH - SIDEBAR, 740)
# name -> path inside the-logbook. Change a path here when a guide renames
# its image; the page templates refer only to the names on the left.
SOURCES = {
    "dashboard": "docs/training/images/00-04-dashboard-overview.png",
    "members": "docs/training/images/01-01-member-directory.png",
    "training": "docs/training/images/02-01-my-training.png",
    "scheduling": "docs/training/images/03-01-scheduling-tabs.png",
    "events": "docs/training/images/04-01-events-list.png",
    "inventory": "docs/training/images/05-06-item-detail.png",
    "apparatus": "docs/training/images/06-03-apparatus-detail.png",
}
PHONE = ("dashboard-phone", "frontend/public/screenshots/narrow-dashboard.png")


def _save(image: Image.Image, name: str) -> None:
    image.save(OUT / f"{name}.webp", "WEBP", quality=82, method=6)


def screen(source: Path, name: str) -> None:
    with Image.open(source) as opened:
        image = opened.convert("RGB")
    if image.width != WIDTH:
        image = image.resize((WIDTH, round(image.height * WIDTH / image.width)), Image.LANCZOS)
    image = image.crop((0, 0, WIDTH, min(HEIGHT, image.height)))
    _save(image, name)
    _save(image.resize((WIDTH // 2, image.height // 2), Image.LANCZOS), f"{name}-720")
    detail = image.crop((SIDEBAR, 0, WIDTH, DETAIL[1]))
    _save(detail, f"{name}-detail")
    half = (DETAIL[0] // 2, DETAIL[1] // 2)
    _save(detail.resize(half, Image.LANCZOS), f"{name}-detail-592")


def phone(source: Path, name: str) -> None:
    with Image.open(source) as opened:
        _save(opened.convert("RGB"), name)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("logbook", type=Path, help="path to a checkout of the-logbook")
    args = parser.parse_args()
    root: Path = args.logbook.resolve()
    missing = [p for p in [*SOURCES.values(), PHONE[1]] if not (root / p).is_file()]
    if missing:
        print(
            "Not found in the checkout (update SOURCES):",
            *missing,
            sep="\n  ",
            file=sys.stderr,
        )
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    for name, rel in SOURCES.items():
        screen(root / rel, name)
    phone(root / PHONE[1], PHONE[0])
    print(f"Wrote {len(SOURCES) * 4 + 1} images to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
