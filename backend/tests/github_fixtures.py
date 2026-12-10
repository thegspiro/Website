from __future__ import annotations

import json

import httpx

HEAD = "c" * 40

README = """<p align="center"><img src="static/logo.png" /></p>

# The Logbook

Intro text.

## Features

- **Modular Architecture** - Enable only the modules you need
- **Tamper-Proof Logging** - see [audit docs](docs/AUDIT.md)

## Core Modules

| Module | Description |
| --- | --- |
| **Dashboard** | Organization stats |

## Modules

### Event Management

Event creation <script>alert(1)</script> and check-in.

### Training & Certification Tracking ([Training Guide](docs/training/02-training.md))

- Requirements

```
## not a section
```

## Quick Start

Run things.
"""

INSTALL = """# The Logbook - Unraid Quick Start

> Maintainer note: keep the wiki in sync.

## One-Line Installation

Run the [script](../unraid/unraid-setup.sh).
"""

FAQ = """# Frequently asked questions

Short answers.

## Signing in

See [Getting Help](../../docs/training/00-getting-started.md#getting-help).
"""

RELEASES = [
    {
        "tag_name": "v1.0.0",
        "name": "The Logbook 1.0",
        "published_at": "2026-12-01T10:00:00Z",
        "prerelease": False,
        "draft": False,
        "html_url": "https://github.com/thegspiro/the-logbook/releases/tag/v1.0.0",
        "body": "First **stable** release.",
    },
    {"tag_name": "v1.1.0-draft", "draft": True, "body": "hidden"},
]

REPO = {
    "stargazers_count": 12,
    "forks_count": 3,
    "open_issues_count": 4,
    "pushed_at": "2026-12-10T15:51:27Z",
    "html_url": "https://github.com/thegspiro/the-logbook",
    "license": {"spdx_id": "MIT"},
}


def handler(files: dict[str, str] | None = None, fail: str | None = None):  # noqa: ANN201
    contents = {
        "README.md": README,
        "unraid/QUICK-START.md": INSTALL,
        "docs-site/content/faq.md": FAQ,
    }
    contents.update(files or {})

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if fail and fail in path:
            return httpx.Response(503, text="down")
        prefix = "/repos/thegspiro/the-logbook"
        if path == f"{prefix}/commits/main":
            return httpx.Response(200, text=HEAD)
        if path.startswith(f"{prefix}/contents/"):
            name = path[len(f"{prefix}/contents/") :]
            if name in contents:
                return httpx.Response(200, text=contents[name])
            return httpx.Response(404, text="missing")
        if path == f"{prefix}/releases":
            return httpx.Response(200, text=json.dumps(RELEASES))
        if path == prefix:
            return httpx.Response(200, text=json.dumps(REPO))
        return httpx.Response(404)

    return respond
