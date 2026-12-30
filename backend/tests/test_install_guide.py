"""How the synced install guide is cut up for the Install page."""

from __future__ import annotations

import pytest

from app.db import get_sessionmaker
from app.install_guide import split_guide
from app.models import ContentItem

GUIDE = """<p>Before you start.</p>
<h2>One-Line Installation</h2>
<ul>
<li>✅ Clone the repository</li>
<li>[ ] Backend healthy</li>
</ul>
<pre><code>echo "✅ done" &amp;&amp; test [ -f x ]
</code></pre>
<hr>
<h2>Fixing <code>Container</code> Conflicts &amp; more</h2>
<h3>🔐 Security</h3>
<hr>
<h2>Something New</h2>
<p>1</p>
<h2>Something New</h2>
<p>2</p>
"""


def test_sections_are_named_and_the_later_ones_folded() -> None:
    intro, sections = split_guide(GUIDE)
    assert intro == "<p>Before you start.</p>"
    assert [(s.anchor, s.title, s.folded) for s in sections] == [
        ("one-line-installation", "One-Line Installation", False),
        ("fixing-container-conflicts-more", "Fixing Container Conflicts & more", True),
        # A heading nobody has seen before is never hidden.
        ("something-new", "Something New", False),
        ("something-new-2", "Something New", False),
    ]


def test_emoji_and_typed_boxes_go_but_commands_are_untouched() -> None:
    _, sections = split_guide(GUIDE)
    assert "<li>Clone the repository</li>" in sections[0].html
    assert "<li>Backend healthy</li>" in sections[0].html
    assert 'echo "✅ done" &amp;&amp; test [ -f x ]' in sections[0].html
    assert '<pre tabindex="0">' in sections[0].html
    assert not sections[0].html.endswith("<hr>")
    assert sections[1].html == "<h3>Security</h3>"


def test_a_guide_without_headings_has_no_sections() -> None:
    assert split_guide("<p>Short.</p>") == ("<p>Short.</p>", [])


@pytest.mark.integration
async def test_install_page_lists_and_folds_its_sections(
    client,
) -> None:  # noqa: ANN001
    async with get_sessionmaker()() as session:
        session.add(
            ContentItem(key="install", source_path="unraid/QUICK.md", title="Q", body_html=GUIDE)
        )
        await session.commit()
    html = (await client.get("/install")).text
    _, sections = split_guide(GUIDE)
    for section in sections:
        assert f'<li><a href="#{section.anchor}">' in html
        assert html.count(f' id="{section.anchor}"') == 1
    assert "Fixing Container Conflicts &amp; more" in html
    assert html.count('<details class="fold"') == 1
    assert "Before you start." in html
