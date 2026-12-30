from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from app import help_site
from app.config import get_settings
from app.help_site import (
    HelpBuildError,
    build_help,
    cache_control_for,
    current_release,
    help_page_exists,
    resolve_file,
)
from app.help_theme import fingerprint, overlay_files
from tests.helpers import HELP_CSP, SHA_A, SHA_B, clear_help, make_release


@pytest.fixture
def help_root(help_dir: Path):  # noqa: ANN201
    clear_help(help_dir)
    yield help_dir
    clear_help(help_dir)


def test_no_release_means_none(help_root: Path) -> None:
    assert current_release(get_settings()) is None


def test_current_release_and_resolution(help_root: Path) -> None:
    make_release(
        help_root,
        SHA_A,
        {"index.html": "home", "faq/index.html": "faq", "assets/app.js": "js"},
    )
    release = current_release(get_settings())
    assert release is not None and release.sha == SHA_A and release.csp == HELP_CSP
    assert release.name.startswith(SHA_A + "-")

    found, slash = resolve_file(release, "")
    assert found is not None and found.read_text() == "home" and not slash
    found, slash = resolve_file(release, "faq/")
    assert found is not None and found.read_text() == "faq"
    found, slash = resolve_file(release, "faq")
    assert found is None and slash
    found, _ = resolve_file(release, "assets/app.js")
    assert found is not None
    assert resolve_file(release, "missing.html") == (None, False)


def test_traversal_and_symlinks_are_refused(help_root: Path, tmp_path: Path) -> None:
    release_dir = make_release(help_root, SHA_A, {"index.html": "home"})
    secret = tmp_path / "secret.txt"
    secret.write_text("nope")
    (release_dir / "site" / "link.txt").symlink_to(secret)
    release = current_release(get_settings())
    assert release is not None
    assert resolve_file(release, "../csp") == (None, False)
    assert resolve_file(release, "../../../../etc/passwd") == (None, False)
    assert resolve_file(release, "link.txt") == (None, False)
    assert resolve_file(release, "a\x00b") == (None, False)


def test_help_page_exists(help_root: Path) -> None:
    make_release(help_root, SHA_A, {"docs/x/index.html": "x"})
    release = current_release(get_settings())
    assert help_page_exists(release, "/help/docs/x/")
    assert not help_page_exists(release, "/help/docs/y/")
    assert help_page_exists(None, "/help/anything/")


def test_prune_keeps_current_and_newest(help_root: Path) -> None:
    for build in range(5):
        make_release(help_root, SHA_A, {"index.html": str(build)}, build=build)
    current = current_release(get_settings())
    assert current is not None
    help_site._prune(help_root, 2, current.name)
    left = sorted(p.name for p in (help_root / "releases").iterdir())
    assert current.name in left and len(left) == 2


def test_cache_control() -> None:
    assert "immutable" in cache_control_for("assets/javascripts/bundle.1a2b3c4d.min.js")
    assert cache_control_for("index.html") == "no-cache"
    assert cache_control_for("assets/javascripts/bundle.js") == "no-cache"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org"},
    )  # fmt: skip


BUILD_SH = """#!/bin/sh
set -eu
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
mkdir -p "$here/build/site/faq" "$here/build/nginx"
printf '<html>%s</html>' "$SITE_URL" > "$here/build/site/index.html"
printf 'faq' > "$here/build/site/faq/index.html"
printf 'add_header Content-Security-Policy "default-src %s" always;\\n' "'self'" \
  > "$here/build/nginx/security-headers.conf"
"""


@pytest.fixture
def source_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "source"
    (repo / "docs-site").mkdir(parents=True)
    (repo / "docs-site" / "build.sh").write_text(BUILD_SH)
    (repo / "docs-site" / "requirements.txt").write_text("# nothing to install\n")
    (repo / "docs-site" / "mkdocs.yml").write_text("site_name: Docs\n")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    monkeypatch.setattr(help_site, "_clone_url", lambda settings: str(repo))
    return repo


def test_build_switches_current_and_skips_when_unchanged(
    help_root: Path, source_repo: Path
) -> None:
    settings = get_settings()
    sha = build_help(settings)
    assert sha is not None
    release = current_release(settings)
    assert release is not None and release.sha == sha
    assert release.csp == "default-src 'self'"
    assert settings.help_site_url in (release.site / "index.html").read_text()
    assert build_help(settings) is None

    first = release
    assert build_help(settings, force=True) == sha
    rebuilt = current_release(settings)
    # A forced rebuild of the same commit lands in a new directory; the one
    # that was live is left whole until pruning, never rewritten in place.
    assert rebuilt is not None and rebuilt.name != first.name
    assert (first.site / "index.html").is_file()


def test_build_lays_the_site_overlay_over_the_docs(help_root: Path, source_repo: Path) -> None:
    # The fake build.sh records what the overlay left in docs-site.
    (source_repo / "docs-site" / "build.sh").write_text(
        BUILD_SH
        + 'cp "$here/mkdocs.yml" "$here/build/site/config.txt"\n'
        + 'cp "$here/overrides/partials/lb-site-header.html" "$here/build/site/header.txt"\n'
    )
    _git(source_repo, "commit", "-q", "-am", "record overlay")
    settings = get_settings()
    assert build_help(settings) is not None
    release = current_release(settings)
    assert release is not None
    assert "INHERIT: mkdocs.base.yml" in (release.site / "config.txt").read_text()
    assert 'class="site-header"' in (release.site / "header.txt").read_text()
    assert release.overlay == fingerprint(overlay_files(settings))


def test_a_changed_overlay_rebuilds_the_same_commit(
    help_root: Path, source_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    sha = build_help(settings)
    assert build_help(settings) is None
    files = overlay_files(settings)
    files["overrides/main.html"] += "<!-- changed -->"
    monkeypatch.setattr(help_site, "overlay_files", lambda settings: files)
    assert build_help(settings) == sha
    release = current_release(settings)
    assert release is not None and release.overlay == fingerprint(files)


def test_release_from_before_the_overlay_reads_as_empty(help_root: Path) -> None:
    make_release(help_root, SHA_A, {"index.html": "x"})
    release = current_release(get_settings())
    assert release is not None and release.overlay == ""


def test_failed_build_keeps_previous_release(help_root: Path, source_repo: Path) -> None:
    settings = get_settings()
    make_release(help_root, SHA_B, {"index.html": "previous"})
    (source_repo / "docs-site" / "build.sh").write_text("#!/bin/sh\nexit 3\n")
    _git(source_repo, "commit", "-q", "-am", "break")
    with pytest.raises(HelpBuildError):
        build_help(settings)
    release = current_release(settings)
    assert release is not None and release.sha == SHA_B


def test_build_without_csp_is_refused(help_root: Path, source_repo: Path) -> None:
    (source_repo / "docs-site" / "build.sh").write_text(
        '#!/bin/sh\nset -eu\nhere=$(dirname "$0")\nmkdir -p "$here/build/site"\n'
        'echo hi > "$here/build/site/index.html"\n'
    )
    _git(source_repo, "commit", "-q", "-am", "no csp")
    with pytest.raises(HelpBuildError, match="Content-Security-Policy"):
        build_help(get_settings())
    assert current_release(get_settings()) is None


def test_overlapping_builds_leave_a_served_release(help_root: Path, source_repo: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    settings = get_settings().model_copy(update={"help_keep_releases": 1})
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: build_help(settings, force=True), range(2)))
    assert all(results)
    release = current_release(settings)
    assert release is not None and (release.site / "index.html").is_file()


def test_a_build_that_runs_too_long_is_a_build_error(tmp_path: Path) -> None:
    with pytest.raises(HelpBuildError, match="sleep did not finish in 1 seconds"):
        help_site._run(["sleep", "5"], cwd=tmp_path, env={"PATH": os.environ["PATH"]}, timeout=1)
