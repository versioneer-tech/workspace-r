# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import json
import runpy
from pathlib import Path

import pytest
import yaml

from scripts import check_style

CHECK_DOCS = runpy.run_path(str(check_style.ROOT / "scripts/check-docs.py"))


@pytest.mark.parametrize("setting", ["strict", "not_found", "anchors", "unrecognized_links"])
def test_site_rejects_weakened_validation(tmp_path, setting):
    site = yaml.safe_load((check_style.ROOT / "mkdocs.yml").read_text())
    if setting == "strict":
        site["strict"] = False
    else:
        site["validation"]["links"][setting] = "ignore"
    (tmp_path / "mkdocs.yml").write_text(yaml.safe_dump(site))
    assert "MkDocs must reject link and anchor warnings." in check_style.site_checks(tmp_path)


def test_links_check_local_and_own_repository_anchors(tmp_path, monkeypatch):
    check_links = CHECK_DOCS["check_links"]
    monkeypatch.setattr(CHECK_DOCS["subprocess"], "check_output", lambda *_args, **_kwargs: b"README.md\0guide.md\0")
    (tmp_path / "README.md").write_text("# Start\n\n[Local](guide.md#ready)\n\n[Source](" + CHECK_DOCS["SOURCE_URL"] + "guide.md#ready)\n")
    guide = tmp_path / "guide.md"
    guide.write_text("# Ready\n")
    assert check_links(tmp_path) == []
    guide.write_text("# Pending\n")
    errors = check_links(tmp_path)
    assert len(errors) == 2 and all("missing anchor" in error for error in errors)
    guide.unlink()
    errors = check_links(tmp_path)
    assert len(errors) == 2 and all("missing " in error for error in errors)


def test_link_check_supports_repository_tree_and_raw_urls(tmp_path, monkeypatch):
    monkeypatch.setattr(CHECK_DOCS["subprocess"], "check_output", lambda *_args, **_kwargs: b"README.md\0docs/quick start.md\0")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "quick start.md").write_text("# Ready\n")
    repository = CHECK_DOCS["REPOSITORY"]
    readme = tmp_path / "README.md"
    readme.write_text(
        f"# Start\n\n[Guides](https://github.com/{repository}/tree/main/docs)\n\n"
        f"[Quick start](https://raw.githubusercontent.com/{repository}/main/docs/quick%20start.md#ready)\n"
    )
    assert CHECK_DOCS["check_links"](tmp_path) == []
    (docs / "quick start.md").unlink()
    assert len(CHECK_DOCS["check_links"](tmp_path)) == 1


def test_link_check_rejects_paths_and_markdown_outside_repository(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("# Outside\n")
    (root / "alias.md").symlink_to(outside)
    (root / "README.md").write_text("# Start\n\n[Relative](../outside.md)\n\n[Alias](alias.md)\n")
    monkeypatch.setattr(CHECK_DOCS["subprocess"], "check_output", lambda *_args, **_kwargs: b"README.md\0alias.md\0")
    read_text = Path.read_text

    def read_inside(path: Path) -> str:
        assert path.resolve().is_relative_to(root)
        return read_text(path)

    monkeypatch.setattr(Path, "read_text", read_inside)
    assert CHECK_DOCS["check_links"](root) == [
        "alias.md: Markdown file leaves the repository",
        "README.md: link leaves the repository: ../outside.md",
        "README.md: link leaves the repository: alias.md",
    ]


@pytest.mark.parametrize(
    "path", [".github/workflows/check.yml", ".github/workflows/nested/check.yaml", ".github/actions/check/action.yaml"]
)
def test_pin_discovery_covers_nested_workflows_and_composite_actions(tmp_path, path):
    action = tmp_path / path
    action.parent.mkdir(parents=True)
    action.write_text("steps:\n  - uses: actions/checkout@" + "a" * 40 + "\n  - uses: ./local-action\n")
    (tmp_path / "Dockerfile").write_text("FROM scratch\n")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/tools.json").write_text(json.dumps({"tool": {"sha256": "a" * 64}}))
    assert check_style.pin_checks(tmp_path, {"repos": []}) == []
    action.write_text(action.read_text().replace("a" * 40, "v7"))
    assert check_style.pin_checks(tmp_path, {"repos": []}) == [f"{path}: Action needs a full commit pin."]


def test_action_pins_follow_yaml_values_and_docker_digests(tmp_path):
    action = tmp_path / ".github/actions/test/action.yml"
    action.parent.mkdir(parents=True)
    action.write_text('# uses: example/comment@main\nsteps:\n  - "uses": example/action@main\n  - uses: docker://example:latest\n')
    assert len(check_style.action_pin_errors(tmp_path)) == 2
    action.write_text('steps:\n  - "uses": example/action@' + "a" * 40 + "\n  - uses: docker://example@sha256:" + "b" * 64 + "\n")
    assert not check_style.action_pin_errors(tmp_path)
