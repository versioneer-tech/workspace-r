# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import json
import subprocess

import pytest

from scripts import publish_docs


@pytest.mark.parametrize(
    "tag, published, expected",
    [
        ("1.0.0-rc.1", [], False),
        ("2.0.0-rc.1", ["1.0.0"], False),
        ("1.0.0", [], True),
        ("1.9.0", ["1.10.0"], False),
        ("1.10.0", ["1.9.0", "1.10.0"], True),
        ("1.10.0", ["2.0.0-rc.1", "devel"], True),
    ],
)
def test_docs_latest_cannot_move_to_an_older_stable_or_prerelease(monkeypatch, tag, published, expected):
    monkeypatch.setattr(publish_docs.release, "releases", lambda _: [])
    monkeypatch.setattr(publish_docs.release, "registry_value", lambda *_args: None)
    versions = [{"version": version} for version in published]
    assert publish_docs.release.may_promote("example/test", tag, versions) is expected


@pytest.mark.parametrize("tag, latest", [("1.0.0", False), ("1.1.0-rc.1", False), ("1.1.0", True)])
def test_docs_publication_updates_default_only_for_latest_stable(monkeypatch, tag, latest):
    operations = []

    def run(arguments, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        operations.append(arguments)
        return subprocess.CompletedProcess(arguments, 0, json.dumps([{"version": "1.1.0"}]))

    monkeypatch.setattr(publish_docs.subprocess, "run", lambda *args, **_kwargs: subprocess.CompletedProcess(args[0], 2))
    monkeypatch.setattr(publish_docs.security, "run", run)
    monkeypatch.setattr(publish_docs.release, "releases", lambda _: [])
    monkeypatch.setattr(publish_docs.release, "registry_value", lambda *_args: None)
    monkeypatch.setattr(publish_docs, "set_domain", lambda: operations.append(["domain"]))
    publish_docs.publish(tag, "example/test")
    deploy = next(arguments for arguments in operations if "deploy" in arguments)
    assert ("latest" in deploy) is latest
    assert any("set-default" in arguments for arguments in operations) is latest
    assert operations[-2:] == [["domain"], ["git", "push", "origin", "gh-pages"]]


def test_docs_remote_failure_stops_before_publication(monkeypatch):
    monkeypatch.setattr(publish_docs.subprocess, "run", lambda *args, **_kwargs: subprocess.CompletedProcess(args[0], 128))
    with pytest.raises(subprocess.CalledProcessError):
        publish_docs.publish("1.0.0", "example/test")


@pytest.mark.parametrize("changed", [0, 1])
def test_docs_domain_is_at_site_root_and_unchanged_retries_need_no_commit(monkeypatch, changed):
    operations = []

    def run(arguments, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        operations.append(arguments)
        if arguments[1:3] == ["worktree", "add"]:
            publish_docs.Path(arguments[3]).mkdir()
        if arguments[1:3] == ["worktree", "remove"]:
            assert (publish_docs.Path(arguments[-1]) / "CNAME").read_text() == "workspace-r.versioneer.at\n"
        return subprocess.CompletedProcess(arguments, 0)

    monkeypatch.setattr(publish_docs.security, "run", run)
    monkeypatch.setattr(publish_docs.subprocess, "run", lambda *args, **_kwargs: subprocess.CompletedProcess(args[0], changed))
    publish_docs.set_domain()
    assert any(arguments[1] == "commit" for arguments in operations) is bool(changed)
