#!/usr/bin/env python3
# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

"""Select documentation checks or full checks."""

import argparse
import subprocess
from pathlib import Path, PurePosixPath


def documentation_only(paths: list[str]) -> bool:
    # Build inputs such as mkdocs.yml can load plugins and hooks during release.
    return bool(paths) and all(
        (
            path.startswith("docs/")
            and not path.startswith(("docs/imgs/screenshots/", "docs/fixtures/"))
            and PurePosixPath(path).suffix.lower()
            in {
                ".md",
                ".png",
                ".jpg",
                ".jpeg",
                ".gif",
                ".svg",
                ".webp",
                ".ico",
            }
        )
        or (path.endswith(".md") and ("/" not in path or path.startswith(".github/")))
        for path in paths
    )


def git(root: Path | None, *arguments: str) -> bytes:
    return subprocess.run(["git", *arguments], cwd=root, check=True, capture_output=True).stdout


def select_checks(base: str | None, head: str | None = None, root: Path | None = None) -> bool:
    if not base:
        return False
    try:
        refs = [base] if head is None else [base, head]
        revisions = [git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip() for ref in refs]
        # Both rename paths must participate in check selection.
        options = ("--name-only", "--no-renames", "-z")
        # Compare committed changes separately from local edits that could undo them.
        if head is None:
            revisions.append("HEAD")
        changed = git(root, "diff", *options, *revisions, "--")
        if head is None:
            # Staged and unstaged edits can cancel in the combined comparison.
            changed += git(root, "diff", *options, "--cached", "--")
            changed += git(root, "diff", *options, "--")
            changed += git(root, "ls-files", "--others", "--exclude-standard", "-z")
    except (OSError, subprocess.CalledProcessError):
        return False
    paths = changed.decode("utf-8", "surrogateescape").split("\0")
    return documentation_only([path for path in paths if path])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base")
    parser.add_argument("--head", help="Omit to include all local changes.")
    args = parser.parse_args()
    print("docs_only=" + str(select_checks(args.base, args.head)).lower())
