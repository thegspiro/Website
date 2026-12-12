"""The shared design tokens: every custom property the stylesheets use is
defined once, in tokens.css, for both colour schemes where it changes."""

import re
from pathlib import Path

CSS_DIR = Path(__file__).resolve().parents[1] / "app" / "static" / "css"
TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "templates"

DEFINED = re.compile(r"(--[a-z0-9-]+)\s*:")
USED = re.compile(r"var\(\s*(--[a-z0-9-]+)")


def _tokens() -> str:
    return (CSS_DIR / "tokens.css").read_text(encoding="utf-8")


def _light_and_dark(text: str) -> tuple[set[str], set[str]]:
    dark_start = text.index("@media (prefers-color-scheme: dark)")
    return set(DEFINED.findall(text[:dark_start])), set(DEFINED.findall(text[dark_start:]))


def test_site_css_imports_the_tokens_first() -> None:
    site = (CSS_DIR / "site.css").read_text(encoding="utf-8")
    without_comments = re.sub(r"/\*.*?\*/", "", site, flags=re.S).lstrip()
    assert without_comments.startswith('@import url("tokens.css");')
    # The values themselves live only in tokens.css.
    assert ":root" not in site


def test_every_property_used_is_defined() -> None:
    light, _ = _light_and_dark(_tokens())
    used: set[str] = set()
    for path in [*CSS_DIR.glob("*.css"), *TEMPLATES.rglob("*.html")]:
        used |= set(USED.findall(path.read_text(encoding="utf-8")))
    assert used, "expected the stylesheets to use the tokens"
    assert used <= light, f"not defined in tokens.css: {sorted(used - light)}"


def test_dark_mode_only_overrides_known_tokens() -> None:
    light, dark = _light_and_dark(_tokens())
    assert dark <= light, f"dark-only tokens: {sorted(dark - light)}"
    # Every text and surface colour has a dark value.
    for name in ("--bg", "--surface", "--text", "--text-2", "--text-muted", "--link", "--border"):
        assert name in dark


def test_brand_colours_match_the_app() -> None:
    tokens = _tokens()
    assert "--brand: #991b1b;" in tokens
    assert "--brand-light: #b91c1c;" in tokens
    assert "--brand-dark: #7f1d1d;" in tokens
