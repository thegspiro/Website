from __future__ import annotations

from app.markdown import (
    help_path_for,
    plain_heading,
    render_markdown,
    rewrite_url,
    sanitize_html,
    section,
    split_sections,
)

REPO = "thegspiro/the-logbook"


def test_help_path_for_maps_mkdocs_addresses() -> None:
    assert help_path_for("docs/training/02-training.md") == "/help/docs/training/02-training/"
    assert help_path_for("wiki/Home.md") == "/help/wiki/Home/"
    assert help_path_for("docs-site/content/faq.md") == "/help/faq/"
    assert help_path_for("docs-site/content/index.md") == "/help/"
    assert help_path_for("docs/README.md") == "/help/docs/README/"
    assert help_path_for("docs/x/index.md") == "/help/docs/x/"
    assert help_path_for("backend/app/main.py") is None
    assert help_path_for("README.md") is None


def test_relative_links_go_to_help_when_published() -> None:
    url = rewrite_url("docs/training/02-training.md#setup", "README.md", REPO, "main")
    assert url == "/help/docs/training/02-training/#setup"


def test_relative_links_resolve_from_the_source_directory() -> None:
    url = rewrite_url(
        "../../docs/training/00-getting-started.md#help", "docs-site/content/faq.md", REPO, "main"
    )
    assert url == "/help/docs/training/00-getting-started/#help"


def test_unpublished_pages_go_to_github() -> None:
    url = rewrite_url(
        "docs/SECRET_REVIEW.md", "README.md", REPO, "main", help_exists=lambda _: False
    )
    assert url == f"https://github.com/{REPO}/blob/main/docs/SECRET_REVIEW.md"


def test_source_files_and_images() -> None:
    assert rewrite_url("backend/app/main.py", "README.md", REPO, "main") == (
        f"https://github.com/{REPO}/blob/main/backend/app/main.py"
    )
    assert rewrite_url("static/logo.png", "README.md", REPO, "main", image=True) == (
        f"https://raw.githubusercontent.com/{REPO}/main/static/logo.png"
    )


def test_absolute_and_anchor_links_unchanged() -> None:
    assert (
        rewrite_url("https://example.org/x", "README.md", REPO, "main") == "https://example.org/x"
    )
    assert rewrite_url("#section", "README.md", REPO, "main") == "#section"


def test_escaping_the_repository_goes_to_repo_root() -> None:
    assert rewrite_url("../../../etc/passwd", "README.md", REPO, "main") == (
        f"https://github.com/{REPO}"
    )


def test_wiki_page_names_get_md() -> None:
    url = rewrite_url("Module-Training", "wiki/Home.md", REPO, "main")
    assert url == "/help/wiki/Module-Training/"


def test_render_escapes_raw_html_and_scripts() -> None:
    html = render_markdown(
        "Hi <script>alert(1)</script> [x](javascript:alert(1)) <img src=x onerror=alert(1)>",
        "README.md",
        REPO,
        "main",
    )
    assert "<script" not in html
    assert 'href="javascript' not in html
    assert "<img" not in html  # raw HTML is shown as text, never as a tag


def test_sanitize_strips_event_handlers_and_bad_schemes() -> None:
    dirty = '<a href="javascript:x" onclick="y">a</a><img src="x" onerror="z"><p style="x">p</p>'
    clean = sanitize_html(dirty)
    assert "onclick" not in clean
    assert "onerror" not in clean
    assert "javascript" not in clean
    assert "style" not in clean


def test_links_get_rel_noopener() -> None:
    html = render_markdown("[x](https://example.org)", "README.md", REPO, "main")
    assert 'rel="noopener noreferrer"' in html


def test_tables_render() -> None:
    html = render_markdown("| a | b |\n| - | - |\n| 1 | 2 |", "README.md", REPO, "main")
    assert "<table>" in html and "<td>1</td>" in html


def test_split_sections_ignores_headings_in_code_fences() -> None:
    text = "## One\nbody1\n```\n## not a heading\n```\n## Two\nbody2\n# Top\n## Three\nx"
    sections = split_sections(text, 2)
    assert [s[0] for s in sections] == ["One", "Two", "Three"]
    assert "## not a heading" in sections[0][1]
    assert sections[1][1] == "body2"


def test_section_lookup_is_case_insensitive() -> None:
    assert section("## Features\n- a\n## Other\n- b", "features") == "- a"
    assert section("## Other", "Features") is None


def test_plain_heading_drops_links() -> None:
    assert plain_heading("Training & Certification Tracking ([Training Guide](docs/x.md))") == (
        "Training & Certification Tracking"
    )
