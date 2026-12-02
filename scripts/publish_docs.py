# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

"""Publish versioned documentation after the release artifacts."""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from scripts import release, security

ROOT = Path(__file__).resolve().parents[1]


def advances_latest(tag: str, versions: list[dict[str, Any]]) -> bool:
    current = release.version_key(tag)
    stable = [item["version"] for item in versions if security.VERSION.fullmatch(item["version"]) and "-" not in item["version"]]
    return "-" not in tag and all(current >= release.version_key(version) for version in stable)


def set_domain() -> None:
    with tempfile.TemporaryDirectory(prefix="workspace-r-docs-") as temporary:
        pages = Path(temporary) / "pages"
        security.run(["git", "worktree", "add", str(pages), "gh-pages"])
        try:
            (pages / "CNAME").write_text((ROOT / "docs/CNAME").read_text())
            security.run(["git", "add", "CNAME"], cwd=pages)
            changed = subprocess.run(["git", "diff", "--cached", "--quiet", "--", "CNAME"], cwd=pages, check=False)
            if changed.returncode == 1:
                security.run(["git", "commit", "-m", "docs: set canonical documentation domain"], cwd=pages)
            else:
                changed.check_returncode()
        finally:
            security.run(["git", "worktree", "remove", "--force", str(pages)])


def publish(tag: str) -> None:
    release.version_key(tag)
    remote = subprocess.run(["git", "ls-remote", "--exit-code", "origin", "refs/heads/gh-pages"], check=False, capture_output=True)
    if remote.returncode == 0:
        security.run(["git", "fetch", "origin", "gh-pages:gh-pages", "--depth=1"])
    elif remote.returncode != 2:
        remote.check_returncode()
    mike = [str(ROOT / "build/tools/uv"), "run", "--locked", "mike"]
    versions = json.loads(security.run([*mike, "list", "--branch", "gh-pages", "--json"], capture_output=True, text=True).stdout)
    latest = advances_latest(tag, versions)
    security.run([*mike, "deploy", "--branch", "gh-pages", tag, *(["latest", "--update-aliases"] if latest else [])])
    if latest:
        security.run([*mike, "set-default", "--branch", "gh-pages", "latest"])
    set_domain()
    security.run(["git", "push", "origin", "gh-pages"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    publish(parser.parse_args().tag)
