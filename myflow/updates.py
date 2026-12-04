"""Checks GitHub Releases for a newer version (no personal data is sent)."""
from __future__ import annotations

import json
import re
import urllib.request

from myflow import APP_NAME, GITHUB_REPO, __version__


def _parse(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def is_newer(latest: str, current: str = __version__) -> bool:
    return _parse(latest) > _parse(current)


def latest_release() -> tuple[str, str] | None:
    """Returns (version, page_url) of the latest release, or None."""
    if not GITHUB_REPO:
        return None
    req = urllib.request.Request(
        f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
        headers={"Accept": "application/vnd.github+json", "User-Agent": f"{APP_NAME}-update-check"},
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.load(r)
    return data["tag_name"].lstrip("vV"), data["html_url"]
