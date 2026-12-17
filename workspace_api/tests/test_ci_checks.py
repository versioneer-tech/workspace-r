# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import runpy
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

CHECKS = runpy.run_path(str(Path(__file__).parents[2] / "scripts/ci-checks.py"))


@pytest.mark.parametrize(
    "paths, expected",
    [
        (["README.md", "docs/workspace-tokens.md"], True),
        (["docs/index.md", "docs/imgs/logo.png"], True),
        (["mkdocs.yml"], False),
        (["scripts/check-docs.py"], False),
        (["docs/fixtures/data.json"], False),
        ([".github/workflows/pr.yaml"], False),
        (["workspace_api/views.py"], False),
        (["docs/script.py"], False),
        (["uv.lock"], False),
        ([], False),
    ],
)
def test_check_selection_is_conservative(paths, expected):
    assert CHECKS["documentation_only"](paths) is expected


@pytest.mark.parametrize("change", ["committed", "staged", "unstaged", "untracked", "unavailable"])
def test_local_runtime_change_requires_full_checks(change):
    def git(_root, command, *args: str) -> bytes:
        if command == "rev-parse":
            if change == "unavailable":
                raise subprocess.CalledProcessError(128, command)
            return b"head" if args[-1].startswith("head^") else b"base"
        if "head" in args:
            return b"README.md\0"
        if command == "ls-files":
            kind = "untracked"
        elif "--cached" in args:
            kind = "staged"
        elif "HEAD" in args:
            kind = "committed"
        else:
            kind = "unstaged"
        return b"scripts/check.py\0" if kind == change else b"README.md\0"

    select = CHECKS["select_checks"]
    with patch.dict(select.__globals__, git=git):
        assert not select("main")
        if change != "unavailable":
            assert select("main", "head")
