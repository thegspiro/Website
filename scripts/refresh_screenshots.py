"""Copy app screenshots from a checkout of The Logbook into the site.

The public pages show screenshots of The Logbook's demo department (the
"Oakville Fire Department", made-up data), taken from the app's own training
guides. Run this after those guides refresh their images:

    python3 scripts/refresh_screenshots.py /path/to/the-logbook

Each picture is cropped to the top of the screen, resized and saved as WebP
in a full and a half width, so pages can offer the smaller one to phones. A
"-detail" pair leaves out the app's side menu, so the module itself is large
enough to read in the smaller tiles. The "clip-" pictures are small pieces of
those details for "One entry, three places" on Home, and the "crop-" pictures
are the part of each module worth reading, for Home and Features. Both are cut
at fixed positions, so look at them after a refresh and adjust CLIPS and CROPS
if the app's layout moved.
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
# name -> (source name, box inside its "-detail" picture: left, top, right, bottom).
# The sizes and descriptions are repeated in templates/_visuals.html ("demo").
CLIPS = {
    "clip-checkin": ("events", (64, 352, 560, 424)),
    "clip-hours": ("training", (405, 288, 763, 391)),
    "clip-requirement": ("training", (779, 288, 1138, 391)),
    "clip-crew": ("scheduling", (738, 370, 1138, 650)),
    "clip-week": ("scheduling", (310, 203, 578, 292)),
    "clip-dept-hours": ("scheduling", (870, 203, 1138, 292)),
    "clip-gear": ("inventory", (32, 125, 400, 215)),
    "clip-location": ("inventory", (594, 237, 1138, 414)),
    "clip-inspection": ("inventory", (594, 648, 1138, 740)),
}
# name -> box inside its "-detail" picture. The sizes are repeated in
# templates/_visuals.html ("crops").
CROPS = {
    "members": (75, 295, 640, 677),
    "training": (28, 285, 768, 640),
    "scheduling": (735, 365, 1140, 660),
    "events": (60, 350, 720, 716),
    "inventory": (8, 126, 600, 470),
    "apparatus": (8, 126, 780, 560),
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
    for clip, (origin, box) in CLIPS.items():
        if origin == name:
            _save(detail.crop(box), clip)
    if name in CROPS:
        _save(detail.crop(CROPS[name]), f"crop-{name}")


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
    print(f"Wrote {len(SOURCES) * 4 + len(CLIPS) + len(CROPS) + 1} images to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
