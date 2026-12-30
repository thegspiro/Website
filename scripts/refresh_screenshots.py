"""Copy app screenshots from a checkout of The Logbook into the site.

The public pages show screenshots of The Logbook's demo department (the
"Oakville Fire Department", made-up data), taken from the app's own training
guides. Run this after those guides refresh their images:

    python3 scripts/refresh_screenshots.py /path/to/the-logbook

Each picture is cropped to the top of the screen, resized and saved as WebP
in a full and a half width, so pages can offer the smaller one to phones. A
"-detail" pair leaves out the app's side menu, so the module itself is large
enough to read in the smaller tiles. The "clip-" pictures are small pieces of
screens for "One entry, three places" on Home, and the "crop-" pictures are the
part of each module worth reading, for Home and Features, with a closer
"-phone" cut of each. All are cut at fixed positions, so look at them after a
refresh and adjust CLIPS, CROPS and PHONE_CROPS if the app's layout moved.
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
# name -> (path inside the-logbook, box on the screenshot drawn 1440 wide: left,
# top, right, bottom). Each group of three follows one entry (the same drill,
# shift or coat) to the places it shows up, so keep to screenshots that share
# it. About 320 wide is the size they are shown at. The sizes and descriptions
# are repeated in templates/_visuals.html ("demo").
IMAGES = "docs/training/images/"
CLIPS = {
    "clip-checkin": (
        IMAGES + "04-54-training-check-in-confirmation.png",
        (555, 283, 905, 500),
    ),
    "clip-record": (
        IMAGES + "02-107-my-training-history-tab.png",
        (296, 608, 616, 800),
    ),
    "clip-hours": (
        IMAGES + "02-107-my-training-history-tab.png",
        (895, 676, 1215, 790),
    ),
    "clip-crew": (IMAGES + "03-102-shift-details-modal.png", (214, 604, 534, 822)),
    "clip-calendar": (IMAGES + "03-01-scheduling-tabs.png", (684, 430, 982, 610)),
    "clip-open": (IMAGES + "03-105-open-shifts-admin.png", (285, 342, 563, 480)),
    "clip-assigned": (IMAGES + "05-06-item-detail.png", (296, 812, 616, 908)),
    "clip-issued": (IMAGES + "05-66-my-equipment.png", (300, 512, 543, 670)),
    "clip-inspection": (IMAGES + "05-06-item-detail.png", (846, 640, 1166, 752)),
}
# name -> box inside its "-detail" picture. The sizes are repeated in
# templates/_visuals.html ("crops").
CROPS = {
    "members": (75, 295, 640, 677),
    "training": (28, 285, 768, 640),
    "scheduling": (735, 370, 1140, 632),
    "events": (60, 400, 720, 690),
    "inventory": (8, 126, 600, 470),
    "apparatus": (8, 126, 780, 560),
}
# The same screens cut closer, for phones: about 350 wide, so the text in them
# is shown at its own size. The sizes are repeated in "phone_crops" there.
PHONE_CROPS = {
    "members": (112, 295, 462, 677),
    "training": (28, 405, 408, 650),
    "scheduling": (747, 370, 1129, 628),
    "events": (74, 400, 474, 613),
    "inventory": (28, 126, 378, 470),
    "apparatus": (28, 126, 408, 560),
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
    if name in CROPS:
        _save(detail.crop(CROPS[name]), f"crop-{name}")
        _save(detail.crop(PHONE_CROPS[name]), f"crop-{name}-phone")


def clip(source: Path, box: tuple[int, int, int, int], name: str) -> None:
    with Image.open(source) as opened:
        image = opened.convert("RGB")
    # 03-102 is a window cut from its screenshot, already at full size.
    if image.width > WIDTH:
        image = image.resize((WIDTH, round(image.height * WIDTH / image.width)), Image.LANCZOS)
    _save(image.crop(box), name)


def phone(source: Path, name: str) -> None:
    with Image.open(source) as opened:
        _save(opened.convert("RGB"), name)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("logbook", type=Path, help="path to a checkout of the-logbook")
    args = parser.parse_args()
    root: Path = args.logbook.resolve()
    wanted = [*SOURCES.values(), *(path for path, _ in CLIPS.values()), PHONE[1]]
    missing = [p for p in dict.fromkeys(wanted) if not (root / p).is_file()]
    if missing:
        print(
            "Not found in the checkout (update SOURCES and CLIPS):",
            *missing,
            sep="\n  ",
            file=sys.stderr,
        )
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    for name, rel in SOURCES.items():
        screen(root / rel, name)
    for name, (rel, box) in CLIPS.items():
        clip(root / rel, box, name)
    phone(root / PHONE[1], PHONE[0])
    print(f"Wrote {len(SOURCES) * 4 + len(CLIPS) + len(CROPS) * 2 + 1} images to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
