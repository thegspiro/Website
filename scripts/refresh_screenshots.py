"""Copy app screenshots from a checkout of The Logbook into the site.

The public pages show screenshots of The Logbook's demo department (the
"Oakville Fire Department", made-up data), taken from the app's own training
guides. Run this after those guides refresh their images:

    python3 scripts/refresh_screenshots.py /path/to/the-logbook

Only pieces of each screenshot are saved, as WebP. The "clip-" pictures are
small pieces for "One entry, three places" on Home, and the "crop-" pictures are
the part of each module worth reading, for Home and Features. Both are cut at
fixed positions, so look at them after a refresh and adjust CLIPS and CROPS if
the app's layout moved.
Needs Pillow with WebP support (pip install Pillow==13.0.0).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image

OUT = Path(__file__).resolve().parent.parent / "backend" / "app" / "static" / "img" / "screens"
WIDTH = 1440
HEIGHT = 740  # only the top of the screen is used
SIDEBAR = 256  # width of the app's side menu in a 1440px screenshot
# name -> path inside the-logbook. Change a path here when a guide renames
# its image; CLIPS and CROPS use the names on the left.
SOURCES = {
    "members": "docs/training/images/01-01-member-directory.png",
    "training": "docs/training/images/02-01-my-training.png",
    "scheduling": "docs/training/images/03-01-scheduling-tabs.png",
    "events": "docs/training/images/04-01-events-list.png",
    "inventory": "docs/training/images/05-06-item-detail.png",
    "apparatus": "docs/training/images/06-03-apparatus-detail.png",
}
# name -> (source name, box on its screen: left, top, right, bottom). Boxes are
# measured on the screen without the app's side menu, like those in CROPS. The
# sizes and descriptions are repeated in templates/_visuals.html ("demo").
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
# name -> box on its screen. The sizes are repeated in templates/_visuals.html
# ("crops").
CROPS = {
    "members": (75, 295, 640, 677),
    "training": (28, 285, 768, 640),
    "scheduling": (735, 365, 1140, 660),
    "events": (60, 350, 720, 716),
    "inventory": (8, 126, 600, 470),
    "apparatus": (8, 126, 780, 560),
}


def _save(image: Image.Image, name: str) -> None:
    image.save(OUT / f"{name}.webp", "WEBP", quality=82, method=6)


def screen(source: Path, name: str) -> None:
    with Image.open(source) as opened:
        image = opened.convert("RGB")
    if image.width != WIDTH:
        image = image.resize((WIDTH, round(image.height * WIDTH / image.width)), Image.LANCZOS)
    module = image.crop((SIDEBAR, 0, WIDTH, HEIGHT))
    for clip, (origin, box) in CLIPS.items():
        if origin == name:
            _save(module.crop(box), clip)
    _save(module.crop(CROPS[name]), f"crop-{name}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("logbook", type=Path, help="path to a checkout of the-logbook")
    args = parser.parse_args()
    root: Path = args.logbook.resolve()
    missing = [p for p in SOURCES.values() if not (root / p).is_file()]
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
    print(f"Wrote {len(CLIPS) + len(CROPS)} images to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
