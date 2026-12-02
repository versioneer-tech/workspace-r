# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import json

import pytest
import yaml

from scripts import check_docs, check_style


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
    monkeypatch.setattr(check_docs.subprocess, "check_output", lambda *_args, **_kwargs: b"README.md\0guide.md\0")
    (tmp_path / "README.md").write_text("# Start\n\n[Local](guide.md#ready)\n\n[Source](" + check_docs.SOURCE_URL + "guide.md#ready)\n")
    guide = tmp_path / "guide.md"
    guide.write_text("# Ready\n")
    assert check_docs.check_links(tmp_path) == []
    guide.write_text("# Pending\n")
    errors = check_docs.check_links(tmp_path)
    assert len(errors) == 2 and all("missing anchor" in error for error in errors)
    guide.unlink()
    errors = check_docs.check_links(tmp_path)
    assert len(errors) == 2 and all("missing " in error for error in errors)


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
