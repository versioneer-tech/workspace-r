# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import io
import json
import runpy
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from scripts import check_image_updates

INSTALL_TOOLS = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts/install-tools.py"))


@pytest.mark.parametrize("checksum, error", [(None, "missing fixed SHA-256"), ("a" * 64, "download checksum does not match")])
def test_tool_installer_preserves_existing_binary_on_checksum_failure(tmp_path, monkeypatch, checksum, error):
    download = Mock(return_value=io.BytesIO(b"changed archive"))
    monkeypatch.setattr(INSTALL_TOOLS["urllib"].request, "urlopen", download)
    target = tmp_path / "example-tool"
    target.write_bytes(b"previously installed")
    spec = {"url": "https://example.test/tool.tar.gz", "member": "example-tool"}
    if checksum is not None:
        spec["sha256"] = checksum
    with pytest.raises(ValueError, match=error):
        INSTALL_TOOLS["install"](target.name, spec, tmp_path)
    assert target.read_bytes() == b"previously installed"
    assert download.call_count == (0 if checksum is None else 1)


@pytest.mark.parametrize("outcome", ["unchanged", "changed", "invalid", "unavailable"])
def test_image_report_preserves_lookup_failures_and_uses_no_credentials(tmp_path, monkeypatch, outcome):
    pinned = "sha256:" + "a" * 64
    reference = "example.test/build:1@" + pinned
    monkeypatch.setattr(check_image_updates, "image_references", lambda _source: [reference])

    def lookup(arguments, **kwargs: Any) -> SimpleNamespace:
        assert arguments == [tmp_path / "build/tools/crane", "digest", "example.test/build:1"]
        assert set(kwargs["env"]) == {"DOCKER_CONFIG"}
        config = Path(kwargs["env"]["DOCKER_CONFIG"])
        assert config.is_dir() and not list(config.iterdir())
        if outcome == "unavailable":
            raise subprocess.CalledProcessError(1, arguments)
        value = {"unchanged": pinned, "changed": "sha256:" + "b" * 64, "invalid": "bad-digest"}
        return SimpleNamespace(stdout=value[outcome])

    monkeypatch.setattr(check_image_updates.subprocess, "run", lookup)
    reports = tmp_path / "reports"
    failed = check_image_updates.report_updates(tmp_path, reports)
    assert failed == (outcome in {"invalid", "unavailable"})
    item = json.loads((reports / "updates.json").read_text())["images"][0]
    assert ("error" in item) == failed
    if not failed:
        assert item["changed"] == str(outcome == "changed").lower()
    assert reference.split("@")[0] in (reports / "summary.md").read_text()


def test_image_report_covers_build_stages_copies_and_hook_containers(tmp_path):
    image = "example.test/runtime:1@sha256:" + "a" * 64
    copy = "example.test/tool:2@sha256:" + "b" * 64
    hook = "example.test/lint:3@sha256:" + "c" * 64
    (tmp_path / "Dockerfile").write_text(f"FROM {image} AS base\nCOPY --from={copy} /tool /tool\nFROM base AS final\nFROM {image}\n")
    (tmp_path / ".pre-commit-config.yaml").write_text(f"repos:\n  - repo: local\n    hooks:\n      - entry: {hook} lint\n")
    assert check_image_updates.image_references(tmp_path) == sorted([image, copy, hook])
