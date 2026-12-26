"""Draw the cutaway fire station used on the public pages.

One room stands for one module. Run this after changing the drawing:

    python3 scripts/draw_station.py

It writes three things, all from the shapes below:

- backend/app/templates/_station.html: the drawing for the top of Home. It is
  part of the page, so the stylesheet can light the chosen room.
- backend/app/static/img/station/: the whole station and one close-up a room,
  as pictures for Features, Our story and Contact.
- backend/app/static/css/station.css: the drawing's colours on Home, and the
  outline of each room, so that a tap on a room picks its module.

A backend test runs this with --check and fails if the files are out of date.
Uses only the standard library.
"""

from __future__ import annotations

import argparse
import re
import sys
from math import cos, pi, radians, sin
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "backend" / "app"
SCALE = 40  # drawing units for one square of the floor grid
COS, SIN = cos(radians(30)), 0.5

Point = tuple[float, ...]
shapes: list[str] = []
bounds = [1e9, 1e9, -1e9, -1e9]


def project(x: float, y: float, z: float = 0) -> tuple[float, float]:
    """A point in the building (x and y on the floor, z up) on the page."""
    return (x - y) * COS * SCALE, ((x + y) * SIN - z) * SCALE


def points(corners: tuple[Point, ...]) -> str:
    placed = []
    for corner in corners:
        px, py = project(*corner)
        bounds[0], bounds[1] = min(bounds[0], px), min(bounds[1], py)
        bounds[2], bounds[3] = max(bounds[2], px), max(bounds[3], py)
        placed.append(f"{px:.0f},{py:.0f}")
    return " ".join(placed)


def poly(cls: str, *corners: Point) -> None:
    shapes.append(f'<polygon class="{cls}" points="{points(corners)}"/>')


def line(cls: str, *corners: Point) -> None:
    shapes.append(f'<polyline class="{cls}" points="{points(corners)}"/>')


def box(x: float, y: float, z: float, w: float, d: float, h: float, kind: str = "") -> None:
    """A box standing at (x, y, z): its left face, its right face and its top."""
    x2, y2, z2 = x + w, y + d, z + h
    poly("l" + kind, (x, y2, z), (x2, y2, z), (x2, y2, z2), (x, y2, z2))
    poly("r" + kind, (x2, y, z), (x2, y2, z), (x2, y2, z2), (x2, y, z2))
    poly("t" + kind, (x, y, z2), (x2, y, z2), (x2, y2, z2), (x, y2, z2))


def disc(cls: str, cx: float, y: float, cz: float, r: float) -> None:
    corners = [(cx + r * cos(a * pi / 12), y, cz + r * sin(a * pi / 12)) for a in range(24)]
    poly(cls, *corners)


def rect(cls: str, x1: float, z1: float, x2: float, z2: float, y: float) -> None:
    """A rectangle facing the reader's left (constant y)."""
    poly(cls, (x1, y, z1), (x2, y, z1), (x2, y, z2), (x1, y, z2))


def side_rect(cls: str, y1: float, z1: float, y2: float, z2: float, x: float) -> None:
    """A rectangle facing the reader's right (constant x)."""
    poly(cls, (x, y1, z1), (x, y2, z1), (x, y2, z2), (x, y1, z2))


def floor_label(x: float, y: float, text: str) -> None:
    px, py = project(x, y)
    matrix = f"{COS:.3f} {SIN} {-COS:.3f} {SIN} {px:.0f} {py:.0f}"
    shapes.append(f'<text transform="matrix({matrix})" font-size="25">{text}</text>')


def wall_label(x: float, z: float, text: str) -> None:
    px, py = project(x, 0, z)
    matrix = f"{COS:.3f} {SIN} 0 1 {px:.0f} {py:.0f}"
    shapes.append(f'<text transform="matrix({matrix})" font-size="25">{text}</text>')


def room(name: str) -> None:
    x1, y1, x2, y2, _ = ROOMS[name]
    shapes.append(f'<g class="room room-{name}">')
    poly("floor", (x1, y1), (x2, y1), (x2, y2), (x1, y2))


def end() -> None:
    shapes.append("</g>")


def half_wall(x1: float, y1: float, x2: float, y2: float) -> None:
    thick, high = 0.14, 0.75
    if y1 == y2:
        box(x1, y1 - thick / 2, 0, x2 - x1, thick, high)
    else:
        box(x1 - thick / 2, y1, 0, thick, y2 - y1, high)


WIDTH, DEPTH, HEIGHT = 17, 11, 3.6
# name -> floor (x1, y1, x2, y2) and how high its close-up reaches. The names
# are the module names in templates/_visuals.html ("tour").
ROOMS = {
    "apparatus": (0, 0, 10, 5.4, 3.6),
    "inventory": (10, 0, 17, 5.4, 3.6),
    "members": (0, 5.4, 4.2, 11, 2.2),
    "training": (4.2, 5.4, 9.2, 11, 1.6),
    "scheduling": (9.2, 5.4, 12.8, 11, 1),
    "events": (12.8, 5.4, 17, 11, 1),
}


def draw() -> None:
    """Everything, from the back of the building to the front."""
    poly(
        "slab",
        (-0.5, DEPTH + 0.5, -0.35),
        (WIDTH + 0.5, DEPTH + 0.5, -0.35),
        (WIDTH + 0.5, DEPTH + 0.5, 0),
        (-0.5, DEPTH + 0.5, 0),
    )
    poly(
        "slab2",
        (WIDTH + 0.5, -0.5, -0.35),
        (WIDTH + 0.5, DEPTH + 0.5, -0.35),
        (WIDTH + 0.5, DEPTH + 0.5, 0),
        (WIDTH + 0.5, -0.5, 0),
    )
    poly(
        "ground", (-0.5, -0.5), (WIDTH + 0.5, -0.5), (WIDTH + 0.5, DEPTH + 0.5), (-0.5, DEPTH + 0.5)
    )
    # back walls
    poly("wall", (0, 0, 0), (WIDTH, 0, 0), (WIDTH, 0, HEIGHT), (0, 0, HEIGHT))
    poly("wall2", (0, 0, 0), (0, DEPTH, 0), (0, DEPTH, HEIGHT), (0, 0, HEIGHT))
    poly("cap", (0, -0.2, HEIGHT), (WIDTH, -0.2, HEIGHT), (WIDTH, 0, HEIGHT), (0, 0, HEIGHT))
    poly("cap", (-0.2, -0.2, HEIGHT), (0, -0.2, HEIGHT), (0, DEPTH, HEIGHT), (-0.2, DEPTH, HEIGHT))
    # apparatus bay
    room("apparatus")
    for x in (0.7, 5.3):
        rect("door", x, 0, x + 3.9, 2.6, 0)
        for z in (0.65, 1.3, 1.95):
            line("edge", (x, 0, z), (x + 3.9, 0, z))
    wall_label(0.9, 2.85, "Apparatus")
    # engine, facing +x
    x, y, w = 0.9, 1.5, 2.3
    poly(
        "shadow",
        (x + 0.1, y + 0.2),
        (x + 8.3, y + 0.2),
        (x + 8.3, y + w + 0.3),
        (x + 0.1, y + w + 0.3),
    )
    box(x, y, 0.45, 5.4, w, 1.75, " e")
    box(x + 5.4, y, 0.45, 2.5, w, 2.0, " e")
    box(x + 7.9, y + 0.1, 0.45, 0.35, w - 0.2, 0.4, " m")
    front = y + w
    for i in range(4):
        rect("panel", x + 0.25 + i * 1.27, 1.0, x + 1.35 + i * 1.27, 1.95, front)
    rect("stripe", x, 0.72, x + 7.9, 0.9, front)
    rect("glass", x + 5.75, 1.35, x + 6.5, 2.2, front)
    rect("glass", x + 6.7, 1.35, x + 7.6, 2.2, front)
    line("edge", (x + 6.6, front, 0.5), (x + 6.6, front, 2.3))
    side_rect("glass", y + 0.25, 1.4, front - 0.25, 2.2, x + 7.9)
    side_rect("panel", y + 0.5, 0.85, front - 0.5, 1.2, x + 7.9)
    box(x + 6.1, y + 0.35, 2.45, 0.5, w - 0.7, 0.22, " lamp")
    # ladder on top
    for yy in (y + 0.7, y + 1.5):
        line("ladder", (x + 0.4, yy, 2.32), (x + 5.1, yy, 2.32))
    for i in range(12):
        line("ladder", (x + 0.6 + i * 0.39, y + 0.7, 2.32), (x + 0.6 + i * 0.39, y + 1.5, 2.32))
    for cx in (x + 1.6, x + 6.3):
        disc("tire", cx, front + 0.02, 0.5, 0.52)
        disc("hub", cx, front + 0.03, 0.5, 0.24)
    end()
    # gear racks
    room("inventory")
    for i in range(6):
        x = 10.5 + i * 1.02
        box(x, 0.1, 0, 0.96, 0.8, 2.3)
        rect("cubby", x + 0.1, 0.25, x + 0.86, 1.95, 0.9)
        poly(
            "coat e",
            (x + 0.2, 0.92, 1.6),
            (x + 0.36, 0.92, 1.75),
            (x + 0.6, 0.92, 1.75),
            (x + 0.76, 0.92, 1.6),
            (x + 0.72, 0.92, 0.75),
            (x + 0.24, 0.92, 0.75),
        )
        line("trim", (x + 0.23, 0.93, 1.0), (x + 0.73, 0.93, 1.0))
        box(x + 0.24, 0.25, 2.3, 0.46, 0.46, 0.26, " e")
    for x in (11.1, 14):
        box(x, 2.8, 0, 2.2, 0.8, 0.5)
    wall_label(10.6, 2.85, "Inventory")
    end()
    half_wall(10, 0, 10, 3.2)
    half_wall(0, 5.4, 3.3, 5.4)
    half_wall(4.5, 5.4, 8, 5.4)
    half_wall(9.2, 5.4, 12.4, 5.4)
    half_wall(13.5, 5.4, 17, 5.4)
    # members' office
    room("members")
    side_rect("board", 6.2, 0.9, 9.6, 2.6, 0)
    for r in range(2):
        for c in range(4):
            side_rect("tag e", 6.45 + c * 0.78, 1.05 + r * 0.78, 7.0 + c * 0.78, 1.62 + r * 0.78, 0)
    box(1.5, 7.2, 0, 1.0, 2.2, 0.75)
    box(1.75, 7.9, 0.75, 0.12, 0.9, 0.55, " m")
    box(3.0, 7.9, 0, 0.6, 0.6, 0.45)
    floor_label(0.5, 10.65, "Members")
    end()
    half_wall(4.2, 5.4, 4.2, 9.2)
    # classroom
    room("training")
    box(4.55, 6.3, 0.5, 0.12, 2.6, 1.35, " m")
    side_rect("screen e", 6.42, 0.62, 8.78, 1.73, 4.68)
    for i in range(3):
        for j in range(2):
            x, y = 5.7 + i * 1.1, 6.2 + j * 1.75
            box(x, y, 0.45, 0.5, 1.2, 0.1)
            line("edge", (x + 0.5, y, 0.45), (x + 0.5, y, 0))
            line("edge", (x + 0.5, y + 1.2, 0.45), (x + 0.5, y + 1.2, 0))
            line("edge", (x, y + 1.2, 0.45), (x, y + 1.2, 0))
            box(x + 0.62, y + 0.35, 0, 0.32, 0.45, 0.32, " e")
    floor_label(4.8, 10.65, "Training")
    end()
    half_wall(9.2, 5.4, 9.2, 9.2)
    # bunk room
    room("scheduling")
    for y in (5.9, 7.6):
        box(9.6, y, 0, 2.5, 1.1, 0.4)
        box(9.6, y, 0.4, 0.55, 1.1, 0.16, "")
        box(10.35, y, 0.4, 1.75, 1.1, 0.12, " e")
    floor_label(9.55, 10.65, "Shifts")
    end()
    half_wall(12.8, 5.4, 12.8, 9.2)
    # meeting room
    room("events")
    for x in (13.7, 14.75, 15.8):
        box(x, 6.1, 0, 0.5, 0.45, 0.4, " e")
    box(13.5, 6.95, 0.5, 2.9, 1.2, 0.14)
    line("edge", (13.5, 8.15, 0.5), (13.5, 8.15, 0))
    line("edge", (16.4, 8.15, 0.5), (16.4, 8.15, 0))
    line("edge", (16.4, 6.95, 0.5), (16.4, 6.95, 0))
    for x in (13.7, 14.75, 15.8):
        box(x, 8.6, 0, 0.5, 0.45, 0.4, " e")
    floor_label(13.2, 10.65, "Events")
    end()


# Fill of every shape: (as part of the unlit building, in a lit room).
INK = "#14233a"
FILLS = {
    "slab": ("#9fb1c6",) * 2,
    "slab2": ("#8397b0",) * 2,
    "ground": ("#c9d5e2",) * 2,
    "wall": ("#ffffff",) * 2,
    "wall2": ("#dde6f0",) * 2,
    "cap": (INK,) * 2,
    "door": ("#eef2f7",) * 2,
    "cubby": ("#c3cedb",) * 2,
    "board": ("#ffffff",) * 2,
    "shadow": ("#dbe3ec",) * 2,
    "stripe": ("#ffffff",) * 2,
    "tire": (INK,) * 2,
    "hub": ("#d3dde8",) * 2,
    "l": ("#eef2f7",) * 2,
    "r": ("#d3dde8",) * 2,
    "t": ("#ffffff",) * 2,
    "l m": ("#5d708a",) * 2,
    "r m": ("#5d708a",) * 2,
    "t m": ("#93a4b9",) * 2,
    "floor": ("#ffffff", "#fdeaea"),
    "l e": ("#eef2f7", "#c1121f"),
    "r e": ("#d3dde8", "#8f0d17"),
    "t e": ("#ffffff", "#dc2f3a"),
    "coat e": ("#eef2f7", "#c1121f"),
    "tag e": ("#eef2f7", "#c1121f"),
    "screen e": ("#eef2f7", "#c1121f"),
    "panel": ("#e3eaf2", "#a50e1a"),
    "glass": ("#dfe8f1", "#bcd9ee"),
    "l lamp": ("#c3d2e2", "#5aa9e6"),
    "r lamp": ("#c3d2e2", "#5aa9e6"),
    "t lamp": ("#c3d2e2", "#5aa9e6"),
}
# Outline of every line: colour unlit, colour lit, width.
STROKES = {
    "edge": (INK, INK, 1.35),
    "trim": ("#ffffff", "#ffffff", 3),
    "ladder": ("#8a9ab0", "#ffffff", 2.2),
}
SHAPE = re.compile(r'<(polygon|polyline) class="([^"]+)" ')
GROUP = re.compile(r'<g class="room room-(\w+)">')


def picture(view: str, lit: set[str], pink_floor: bool) -> str:
    """The drawing as a file of its own, with `lit` rooms in colour. Colours
    are attributes, so no stylesheet (and no CSP exception) is needed."""
    on = False
    out = []
    for shape in shapes:
        group = GROUP.match(shape)
        if group:
            on = group.group(1) in lit
            out.append("<g>")
            continue
        match = SHAPE.match(shape)
        if match is None:
            on = on and shape != "</g>"
            out.append(shape)
            continue
        kind, cls = match.groups()
        if kind == "polyline":
            colour = STROKES[cls][1 if on else 0]
            width = STROKES[cls][2]
            paint = f'fill="none" stroke="{colour}" stroke-width="{width}"'
        else:
            fill = FILLS[cls][1 if on and (cls != "floor" or pink_floor) else 0]
            paint = f'fill="{fill}"' + (' stroke="none"' if cls == "shadow" else "")
        out.append(f"<{kind} {paint} " + shape[match.end() :])
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view}" '
        f'stroke="{INK}" stroke-width="1.35" stroke-linejoin="round">'
        + "".join(out).replace("<text ", TEXT)
        + "</svg>\n"
    )


TEXT = (
    f'<text fill="{INK}" stroke="none" font-family="Arial,Helvetica,sans-serif" font-weight="700" '
)


def close_up(name: str) -> str:
    """The viewBox around one room, widened to 3:2 so every picture matches."""
    x1, y1, x2, y2, up = ROOMS[name]
    left, right = project(x1, y2)[0], project(x2, y1)[0]
    top, bottom = project(x1, y1, up)[1], project(x2, y2)[1]
    width, height = right - left, bottom - top
    if width < height * 1.5:
        left -= (height * 1.5 - width) / 2
        width = height * 1.5
    else:
        top -= (width / 1.5 - height) / 2
        height = width / 1.5
    return f"{left:.0f} {top:.0f} {width:.0f} {height:.0f}"


def outline(name: str, frame: tuple[float, float, float, float]) -> str:
    """The room's floor and the outer walls behind it, as percentages of the
    drawing. The space above a floor's other edges shows the next room."""
    x1, y1, x2, y2, _ = ROOMS[name]
    left_wall = HEIGHT if x1 == 0 else 0
    back_wall = HEIGHT if y1 == 0 else 0
    corners = [project(x1, y2), project(x1, y2, left_wall)]
    if name == "training":
        # The screen stands in front of the members' office.
        corners += [project(x1, 8.9), project(4.55, 8.9, 1.85), project(4.67, 6.3, 1.85)]
        corners.append(project(x1, 6.3))
    corners += [
        project(x1, y1, left_wall),
        project(x1, y1, back_wall),
        project(x2, y1, back_wall),
        project(x2, y1),
        project(x2, y2),
    ]
    left, top, width, height = frame
    return ", ".join(
        f"{(px - left) / width * 100:.1f}% {(py - top) / height * 100:.1f}%"
        for px, py in dict.fromkeys(corners)
    )


def stylesheet(frame: tuple[float, float, float, float]) -> str:
    rules = [
        "/* Made by scripts/draw_station.py: the fire station at the top of Home.",
        "   Change the drawing or its colours there, not here. */",
        f".station polygon, .station polyline {{ stroke: {INK}; stroke-width: 1.35; "
        "stroke-linejoin: round; }",
        ".station polygon { transition: fill 0.25s; }",
        ".station polyline { fill: none; }",
        f".station text {{ fill: {INK}; font-weight: 750; }}",
        ".station .shadow { stroke: none; }",
    ]
    rules += [
        f".station .{cls.replace(' ', '.')} {{ fill: {fills[0]}; }}" for cls, fills in FILLS.items()
    ]
    rules += [
        f".station .{cls} {{ stroke: {colours[0]}; stroke-width: {colours[2]}; }}"
        for cls, colours in STROKES.items()
        if cls != "edge"
    ]
    rules.append("\n/* The chosen room */")
    for name in ROOMS:
        chosen = f"#module-{name}:checked ~ .stage .room-{name}"
        changes = [(cls, "fill", v[0], v[1]) for cls, v in FILLS.items()]
        changes += [(cls, "stroke", v[0], v[1]) for cls, v in STROKES.items()]
        for cls, what, off, lit in changes:
            if off != lit:
                rules.append(f"{chosen} .{cls.replace(' ', '.')} {{ {what}: {lit}; }}")
    rules.append("\n/* Where a tap picks a room; later rooms stand in front */")
    rules += [
        f".station-room-{name} {{ clip-path: polygon({outline(name, frame)}); }}" for name in ROOMS
    ]
    rules.append(
        "@media (prefers-reduced-motion: reduce) { .station polygon { transition: none; } }"
    )
    return "\n".join(rules) + "\n"


def files() -> dict[Path, str]:
    draw()
    pad = 14
    left, top = bounds[0] - pad, bounds[1] - pad
    frame = (left, top, bounds[2] + pad - left, bounds[3] + pad - top)
    view = " ".join(f"{value:.0f}" for value in frame)
    pictures = APP / "static" / "img" / "station"
    out = {
        APP
        / "templates"
        / "_station.html": "{#- Made by scripts/draw_station.py. Change the drawing there. -#}\n"
        f'<svg class="station" viewBox="{view}" aria-hidden="true" focusable="false">'
        + "".join(shapes)
        + "</svg>\n",
        APP / "static" / "css" / "station.css": stylesheet(frame),
        pictures / "station.svg": picture(view, set(ROOMS), pink_floor=False),
    }
    for name in ROOMS:
        out[pictures / f"{name}.svg"] = picture(close_up(name), {name}, pink_floor=True)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only report files out of date")
    args = parser.parse_args()
    stale = []
    for path, text in files().items():
        if path.is_file() and path.read_text("utf-8") == text:
            continue
        stale.append(str(path))
        if not args.check:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, "utf-8")
    if args.check and stale:
        print("Out of date, run scripts/draw_station.py:", *stale, sep="\n  ", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
