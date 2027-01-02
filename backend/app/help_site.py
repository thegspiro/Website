"""The /help documentation: building it, and finding its files to serve.

The pages are built by The Logbook's own docs-site/build.sh (MkDocs), run
against a fresh clone of the repository, so /help always matches the guides
in the repository without copying them here. Each build lands in its own
directory, named by the commit it was built from; a symlink named "current"
is switched to it only after the build succeeds, so visitors never see a
half-written site, and a failed build leaves the last good one in place.

Layout under HELP_DIR:
    releases/<sha>-<build id>/site/   the built pages
    releases/<sha>-<build id>/csp     the Content-Security-Policy for them
    releases/<sha>-<build id>/overlay the website overlay it was built with
    releases/<sha>-<build id>/uploads the YouTube uploads it was built with
    releases/<sha>-<build id>/videos.json  what was done with those uploads
    current -> releases/<sha>-<build id>

Every build gets a new directory, even a forced rebuild of the commit already
being served, so the directory "current" points at is never modified or
deleted while it is live.
    venvs/<hash>/                 build tools, reused while requirements match
    work/                         scratch space for in-progress builds
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess  # nosec B404 - argument lists only, never a shell string
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

from app import youtube
from app.config import Settings
from app.help_theme import OverlayError, apply_overlay, fingerprint, overlay_files
from app.help_videos import SCRIPT, VideoReport, link_uploads

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
RELEASE_RE = re.compile(r"^([0-9a-f]{40})-([0-9a-f]{16})$")
CSP_RE = re.compile(r'add_header\s+Content-Security-Policy\s+"([^"]+)"\s+always;')
# Theme bundles carry a content hash in their names, so they can be cached
# for good; everything else changes with each docs update.
IMMUTABLE_ASSET_RE = re.compile(
    r"^assets/(javascripts|stylesheets)/[^/]+\.[0-9a-f]{8}\.min\.(js|css)$"
)


class HelpBuildError(RuntimeError):
    pass


@dataclass(frozen=True)
class HelpRelease:
    sha: str
    name: str
    site: Path
    csp: str
    # The fingerprint of the website overlay (app.help_theme) the release was
    # built with; empty for a release built before the overlay existed.
    overlay: str = ""
    # The fingerprint of the YouTube uploads (app.youtube) it was built with;
    # empty when there were none.
    uploads: str = ""


def _root(settings: Settings) -> Path:
    return Path(settings.help_dir)


def current_release(settings: Settings) -> HelpRelease | None:
    link = _root(settings) / "current"
    try:
        target = link.resolve(strict=True)
    except (FileNotFoundError, RuntimeError, OSError):
        return None
    match = RELEASE_RE.match(target.name)
    site = target / "site"
    csp_file = target / "csp"
    if not match or not site.is_dir() or not csp_file.is_file():
        return None
    overlay_file = target / "overlay"
    uploads_file = target / "uploads"
    return HelpRelease(
        sha=match.group(1),
        name=target.name,
        site=site,
        csp=csp_file.read_text("utf-8").strip(),
        overlay=overlay_file.read_text("utf-8").strip() if overlay_file.is_file() else "",
        uploads=uploads_file.read_text("utf-8").strip() if uploads_file.is_file() else "",
    )


def video_report(settings: Settings) -> VideoReport | None:
    """What the build being served did with the channel's uploads."""
    release = current_release(settings)
    if release is None:
        return None
    try:
        return VideoReport(**json.loads((release.site.parent / "videos.json").read_text("utf-8")))
    except (OSError, ValueError, TypeError):
        return None


def resolve_file(release: HelpRelease, url_path: str) -> tuple[Path | None, bool]:
    """Map a path under /help/ to a file in the release.

    Returns (file, needs_slash). needs_slash is True when the path names a
    directory but lacks its trailing slash, so the caller can redirect the
    way a static server would; relative links in the pages depend on it.
    Anything that resolves outside the release (.. segments, symlinks) is
    treated as missing.
    """
    base = release.site.resolve()
    clean = url_path.lstrip("/")
    if "\x00" in clean:
        return None, False
    candidate = (base / clean).resolve()
    if not candidate.is_relative_to(base):
        return None, False
    if candidate.is_dir():
        if clean and not clean.endswith("/"):
            return None, (candidate / "index.html").is_file()
        index = candidate / "index.html"
        return (index if index.is_file() else None), False
    return (candidate if candidate.is_file() else None), False


def help_page_exists(release: HelpRelease | None, help_url: str) -> bool:
    """For link rewriting: does /help/<page>/ exist in this build?"""
    if release is None:
        return True
    rel = help_url.removeprefix("/help").lstrip("/")
    found, _ = resolve_file(release, rel)
    return found is not None


def cache_control_for(rel_path: str) -> str:
    if IMMUTABLE_ASSET_RE.match(rel_path):
        return "public, max-age=31536000, immutable"
    return "no-cache"


# --- building -------------------------------------------------------------


def _run(args: list[str], *, cwd: Path | None, env: dict[str, str], timeout: int) -> str:
    logger.info("help build: running {}", " ".join(args[:3]))
    try:
        result = subprocess.run(  # nosec B603 - fixed argument list, no shell
            args,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise HelpBuildError(f"{args[0]} did not finish in {timeout} seconds") from exc
    if result.returncode != 0:
        tail = (result.stderr or result.stdout)[-2000:]
        raise HelpBuildError(f"{args[0]} exited {result.returncode}: {tail}")
    return result.stdout


def _clone_url(settings: Settings) -> str:
    return f"https://github.com/{settings.source_repo}.git"


def remote_head(settings: Settings, env: dict[str, str]) -> str:
    out = _run(
        ["git", "ls-remote", _clone_url(settings), f"refs/heads/{settings.source_branch}"],
        cwd=None,
        env=env,
        timeout=120,
    )
    sha = out.split()[0] if out.strip() else ""
    if not SHA_RE.match(sha):
        raise HelpBuildError("could not read the source branch's head commit")
    return sha


def _base_env(home: Path) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(home),
        "LANG": "C.UTF-8",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_LFS_SKIP_SMUDGE": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "NO_MKDOCS_2_WARNING": "1",
    }
    for key in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def _ensure_venv(root: Path, requirements: Path, env: dict[str, str], timeout: int) -> Path:
    digest = hashlib.sha256(requirements.read_bytes()).hexdigest()[:16]
    venv = root / "venvs" / digest
    marker = venv / ".ready"
    if marker.is_file():
        return venv
    if venv.exists():
        shutil.rmtree(venv)
    venv.parent.mkdir(parents=True, exist_ok=True)
    _run([sys.executable, "-m", "venv", str(venv)], cwd=None, env=env, timeout=timeout)
    _run(
        [str(venv / "bin" / "pip"), "install", "--no-cache-dir", "-r", str(requirements)],
        cwd=None,
        env=env,
        timeout=timeout,
    )
    marker.write_text(digest, "utf-8")
    return venv


def _switch_current(root: Path, name: str) -> None:
    tmp_link = root / f".current-{os.getpid()}"
    if tmp_link.is_symlink() or tmp_link.exists():
        tmp_link.unlink()
    tmp_link.symlink_to(Path("releases") / name)
    os.replace(tmp_link, root / "current")


def _prune(root: Path, keep: int, current_name: str) -> None:
    releases = root / "releases"
    if not releases.is_dir():
        return
    dirs = sorted(
        (p for p in releases.iterdir() if p.is_dir() and RELEASE_RE.match(p.name)),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    kept = 0
    for path in dirs:
        if path.name == current_name or kept < keep:
            kept += 1
            continue
        shutil.rmtree(path, ignore_errors=True)


def build_help(settings: Settings, *, force: bool = False) -> str | None:
    """Build /help, one build at a time.

    The worker's scheduled build and a manual `build-help` run in different
    processes. An exclusive lock on a file in HELP_DIR serialises them, so one
    build can never prune a release another has finished but not yet
    published. A second build waits, then usually finds the commit already
    built and returns.
    """
    root = _root(settings)
    root.mkdir(parents=True, exist_ok=True)
    with open(root / ".build.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return _build_locked(settings, force=force)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _build_locked(settings: Settings, *, force: bool) -> str | None:
    """Build /help from the source repository's branch head.

    Returns the commit built, or None when the current build is already
    from that commit. Raises HelpBuildError on failure, leaving the current
    build untouched.
    """
    root = _root(settings)
    (root / "releases").mkdir(parents=True, exist_ok=True)
    (root / "work").mkdir(parents=True, exist_ok=True)
    env = _base_env(root / "work")

    overlay = overlay_files(settings)
    overlay_id = fingerprint(overlay)
    uploads = youtube.saved_uploads(settings)
    uploads_id = youtube.fingerprint(uploads)
    sha = remote_head(settings, env)
    current = current_release(settings)
    built = (current.sha, current.overlay, current.uploads) if current else None
    if built == (sha, overlay_id, uploads_id) and not force:
        logger.info("help build: already at {}", sha[:12])
        return None

    timeout = settings.help_build_timeout_seconds
    with tempfile.TemporaryDirectory(dir=root / "work") as work_str:
        work = Path(work_str)
        repo = work / "repo"
        _run(
            [
                "git", "clone", "--depth", "1", "--branch", settings.source_branch,
                _clone_url(settings), str(repo),
            ],
            cwd=None,
            env=env,
            timeout=timeout,
        )  # fmt: skip
        cloned = _run(["git", "rev-parse", "HEAD"], cwd=repo, env=env, timeout=60).strip()
        if not SHA_RE.match(cloned):
            raise HelpBuildError("clone has no readable HEAD")
        sha = cloned

        requirements = repo / "docs-site" / "requirements.txt"
        build_script = repo / "docs-site" / "build.sh"
        if not requirements.is_file() or not build_script.is_file():
            raise HelpBuildError("source repository has no docs-site build")
        venv = _ensure_venv(root, requirements, env, timeout)
        report = link_uploads(
            repo,
            uploads,
            place=lambda: _run(
                [sys.executable, str(repo / SCRIPT)], cwd=repo, env=env, timeout=timeout
            ),
            undo=lambda: _run(
                ["git", "checkout", "--quiet", "--", "."], cwd=repo, env=env, timeout=timeout
            ),
        )
        try:
            apply_overlay(repo / "docs-site", overlay)
        except (OverlayError, OSError) as exc:
            raise HelpBuildError(f"could not apply the site overlay: {exc}") from exc

        build_env = dict(env)
        build_env["PATH"] = f"{venv / 'bin'}:{env['PATH']}"
        build_env["VIRTUAL_ENV"] = str(venv)
        build_env["SITE_URL"] = settings.help_site_url
        _run(["sh", str(build_script)], cwd=repo, env=build_env, timeout=timeout)

        built_site = repo / "docs-site" / "build" / "site"
        headers = repo / "docs-site" / "build" / "nginx" / "security-headers.conf"
        if not (built_site / "index.html").is_file():
            raise HelpBuildError("build finished without an index page")
        match = CSP_RE.search(headers.read_text("utf-8")) if headers.is_file() else None
        if not match:
            raise HelpBuildError("build did not produce a Content-Security-Policy")

        name = f"{sha}-{time.time_ns():016x}"
        release = root / "releases" / name
        staging = root / "releases" / f".{name}.partial"
        staging.mkdir(parents=True)
        shutil.move(str(built_site), str(staging / "site"))
        (staging / "csp").write_text(match.group(1), "utf-8")
        (staging / "overlay").write_text(overlay_id, "utf-8")
        (staging / "uploads").write_text(uploads_id, "utf-8")
        if report:
            (staging / "videos.json").write_text(report.to_json(), "utf-8")
        os.replace(staging, release)

    _switch_current(root, name)
    _prune(root, settings.help_keep_releases, name)
    logger.info("help build: now serving {} (site overlay {})", sha[:12], overlay_id)
    return sha
