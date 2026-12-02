# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import importlib.metadata
import importlib.util
import io
import json
import subprocess
import tarfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import release, security


@pytest.mark.parametrize(
    "release_version, installed_version",
    [
        ("1.0.0", "1.0.0"),
        ("1.0.0-rc.1", "1.0.0-rc.1"),
        ("1.0.0-rc.1", "1.0.0rc1"),
        ("1.0.0-alpha.1", "1.0.0a1"),
        ("1.0.0-beta.1", "1.0.0b1"),
        ("0.0.0.dev0+abc123", "0.0.0.dev0+abc123"),
    ],
)
def test_image_smoke_accepts_equivalent_package_versions(monkeypatch, tmp_path, release_version, installed_version):
    monkeypatch.setattr(security, "verify", lambda _candidate: {"version": release_version, "image_id": "test-image"})
    monkeypatch.setattr(importlib.metadata, "version", lambda _name: installed_version)
    checks = []

    def run(arguments) -> None:
        if arguments[-2] == "-c":
            exec(arguments[-1])  # noqa: S102 - Execute the generated smoke check with controlled metadata.
            checks.append("version")

    monkeypatch.setattr(security, "run", run)
    security.smoke(tmp_path)
    assert checks == ["version"]


def test_image_smoke_rejects_a_different_package_version(monkeypatch, tmp_path):
    monkeypatch.setattr(security, "verify", lambda _candidate: {"version": "1.0.0-rc.1", "image_id": "test-image"})
    monkeypatch.setattr(importlib.metadata, "version", lambda _name: "1.0.0rc2")

    def run(arguments) -> None:
        if arguments[-2] == "-c":
            exec(arguments[-1])  # noqa: S102 - Execute the generated smoke check with controlled metadata.

    monkeypatch.setattr(security, "run", run)
    with pytest.raises(AssertionError, match=r"Package version '1\.0\.0rc2' does not match"):
        security.smoke(tmp_path)


def test_release_scan_selection_uses_versions_and_excludes_drafts():
    items = [
        {"tag_name": tag, "draft": False, "prerelease": "-" in tag}
        for tag in ("1.9.0", "1.10.0", "1.10.0-rc.9", "1.11.0-rc.1", "1.11.0-rc.2", "1.11.0-alpha.1")
    ]
    items.append({"tag_name": "2.0.0", "draft": True, "prerelease": False})
    assert release.select(items, []) == ["1.10.0", "1.11.0-rc.2"]
    assert release.select(items, ["1.9.0"]) == ["1.9.0"]
    with pytest.raises(ValueError, match="published release"):
        release.select(items, ["2.0.0"])
    with pytest.raises(ValueError, match="published release"):
        release.select(items, ["missing"])


def test_release_scan_selection_without_stable_release():
    items = [{"tag_name": tag, "draft": False, "prerelease": True} for tag in ("1.0.0-rc.2", "1.0.0-rc.10")]
    assert release.select(items, []) == ["1.0.0-rc.10"]
    assert release.select([], []) == []


@pytest.mark.parametrize("state", ["missing", "draft", "published"])
def test_release_assets_support_creation_and_retries(monkeypatch, tmp_path, state):
    asset = tmp_path / "workspace-r.tar"
    asset.write_bytes(b"checked image")
    extra = tmp_path / "security-manifest.json"
    extra.write_text("{}")
    info = {"isDraft": state != "published", "assets": [] if state == "missing" else [{"name": asset.name}]}
    if state == "published":
        info["assets"].append({"name": extra.name})
    created = False
    uploaded = []

    def run(arguments, **kwargs: object) -> subprocess.CompletedProcess[str]:
        nonlocal created
        command = arguments[2]
        if command == "view":
            if state == "missing" and not created:
                return subprocess.CompletedProcess(arguments, 1, "", "release not found")
            return subprocess.CompletedProcess(arguments, 0, json.dumps(info), "")
        if command == "create":
            assert not created
            created = True
        elif command == "download":
            name = arguments[arguments.index("--pattern") + 1]
            (Path(arguments[-1]) / name).write_bytes((tmp_path / name).read_bytes())
        elif command == "upload":
            uploaded.append(Path(arguments[-1]).name)
        else:
            pytest.fail(f"Unexpected release operation: {arguments}")
        return subprocess.CompletedProcess(arguments, 0)

    monkeypatch.setattr(subprocess, "run", run)
    assert release.upload_assets("example/workspace-r", "1.0.0-rc.1", [asset, extra]) is (state != "published")
    assert created is (state == "missing")
    expected = {"missing": [asset.name, extra.name], "draft": [extra.name], "published": []}
    assert uploaded == expected[state]


@pytest.mark.parametrize("draft, existing, error", [(True, True, "differs"), (False, True, "differs"), (False, False, "missing")])
def test_release_assets_reject_changed_or_missing_published_files(monkeypatch, tmp_path, draft, existing, error):
    asset = tmp_path / "workspace-r.tar"
    asset.write_bytes(b"checked image")
    info = {"isDraft": draft, "assets": [{"name": asset.name}] if existing else []}

    def run(arguments, **kwargs: object) -> subprocess.CompletedProcess[str]:
        if arguments[2] == "view":
            return subprocess.CompletedProcess(arguments, 0, json.dumps(info), "")
        if arguments[2] == "download":
            (Path(arguments[-1]) / asset.name).write_bytes(b"different image")
            return subprocess.CompletedProcess(arguments, 0)
        pytest.fail(f"Unexpected release operation: {arguments}")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match=error):
        release.upload_assets("example/workspace-r", "1.0.0-rc.1", [asset])


def test_release_lookup_failure_does_not_create_a_draft(monkeypatch):
    def run(arguments, **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert arguments[2] == "view"
        return subprocess.CompletedProcess(arguments, 1, "", "HTTP 403: Forbidden")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match="Cannot establish whether the release exists"):
        release.upload_assets("example/workspace-r", "1.0.0-rc.1", [])


@pytest.mark.parametrize("severity, fixed, blocks", [("CRITICAL", "", True), ("HIGH", "2", True), ("MEDIUM", "2", False)])
def test_artifact_vulnerability_policy(severity, fixed, blocks):
    report = {
        "Results": [
            {
                "Target": "runtime",
                "Vulnerabilities": [
                    {
                        "VulnerabilityID": "CVE-test",
                        "PkgName": "package",
                        "InstalledVersion": "1",
                        "Severity": severity,
                        "FixedVersion": fixed,
                    }
                ],
            }
        ]
    }
    errors, deferred = security.policy(report, [], date(2026, 11, 29))
    assert bool(errors) is blocks
    assert deferred == []


def test_unfixed_high_is_reported_and_acceptance_requires_current_details():
    identity = {"Target": "runtime", "VulnerabilityID": "CVE-test", "PkgName": "package", "InstalledVersion": "1"}
    report = {"Results": [{"Target": "runtime", "Vulnerabilities": [{**identity, "Severity": "HIGH"}]}]}
    exception = {**identity, "owner": "maintainers", "reason": "No fix", "mitigation": "Restricted endpoint", "review_date": "2026-11-30"}
    errors, deferred = security.policy(report, [], date(2026, 11, 29))
    assert errors == []
    assert deferred[0]["accepted"] is False
    errors, deferred = security.policy(report, [exception], date(2026, 11, 29))
    assert errors == []
    assert deferred[0]["accepted"] is True
    for change in ({"review_date": "2026-11-28"}, {"owner": ""}, {"InstalledVersion": "0"}):
        errors, deferred = security.policy(report, [{**exception, **change}], date(2026, 11, 29))
        assert errors == []
        assert deferred[0]["accepted"] is False


def test_unsupported_os_and_detected_secrets_block_scans():
    report = {"Metadata": {"OS": {"EOSL": True}}, "Results": [{"Secrets": [{"RuleID": "test"}]}]}
    errors, _ = security.policy(report, [], date(2026, 11, 29))
    assert len(errors) == 2


def test_scan_failure_reports_the_cause_and_preserves_the_failed_record(tmp_path, monkeypatch):
    def reject_candidate(_candidate) -> None:
        message = "Candidate checksum does not match: workspace-r.tar"
        raise ValueError(message)

    monkeypatch.setattr(security, "verify", reject_candidate)
    monkeypatch.setattr(security, "tool_versions", lambda *_args: None)
    reports = tmp_path / "reports"
    with pytest.raises(ValueError, match=r"Candidate checksum does not match: workspace-r\.tar") as error:
        security.scan(tmp_path / "candidate", reports)
    assert str(reports / "scan-summary.json") in str(error.value)
    summary = json.loads((reports / "scan-summary.json").read_text())
    assert summary["passed"] is False
    assert summary["errors"] == ["Candidate checksum does not match: workspace-r.tar"]


@pytest.mark.parametrize("name", ["image", "build-image-0", "source"])
def test_only_source_inventories_can_omit_the_operating_system(name):
    report = {"Results": [{"Packages": [{"Name": "package"}]}]}
    if name == "source":
        security.inventory(report, name)
    else:
        with pytest.raises(ValueError, match="Missing image OS inventory"):
            security.inventory(report, name)


def test_source_archive_cannot_write_outside_its_destination(tmp_path):
    archive = tmp_path / "source.tar"
    with tarfile.open(archive, "w") as bundle:
        member = tarfile.TarInfo("../outside")
        member.size = 4
        bundle.addfile(member, io.BytesIO(b"test"))
    with pytest.raises(ValueError, match="Unsafe source archive"):
        security.unpack(archive, tmp_path / "source")
    assert not (tmp_path / "outside").exists()


def test_report_archive_is_stable_for_publication_retries(tmp_path):
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "scan.json").write_text('{"passed": true}')
    first, second = tmp_path / "first.tar.gz", tmp_path / "second.tar.gz"
    release.report_archive(reports, first)
    release.report_archive(reports, second)
    assert first.read_bytes() == second.read_bytes()


def test_candidate_verification_rejects_changed_bytes_and_missing_scan_inventory(tmp_path, monkeypatch):
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    for name in ("workspace-r.tar", "source.tar.gz", *security.BUILD_IMAGES):
        (candidate / name).write_bytes(b"saved artifact")
    manifest = {
        "version": "1.0.0",
        "commit": "a" * 40,
        "image_digest": "sha256:" + "b" * 64,
        "build_images": dict.fromkeys(security.BUILD_IMAGES, "sha256:" + "b" * 64),
        "files": {name: security.checksum(candidate / name) for name in ("workspace-r.tar", "source.tar.gz", *security.BUILD_IMAGES)},
    }
    security.write_json(candidate / "security-manifest.json", manifest)
    monkeypatch.setattr(security, "run", lambda *_args, **_kwargs: SimpleNamespace(stdout=manifest["image_digest"]))
    assert security.verify(candidate, version="1.0.0")["commit"] == "a" * 40
    with pytest.raises(ValueError, match="identity does not match"):
        security.verify(candidate, version="2.0.0")
    reports = tmp_path / "reports"
    security.write_json(
        reports / "scan-summary.json",
        {"passed": True, "files": {}, "manifest_sha256": security.checksum(candidate / "security-manifest.json")},
    )
    with pytest.raises(ValueError, match="complete passing scan record"):
        security.verify(candidate, reports)
    (candidate / "workspace-r.tar").write_bytes(b"changed")
    with pytest.raises(ValueError, match="checksum does not match"):
        security.verify(candidate)


def test_dirty_candidate_cannot_be_published(monkeypatch, tmp_path):
    monkeypatch.setattr(security, "verify", lambda *_args, **_kwargs: {"dirty": True})
    with pytest.raises(ValueError, match="dirty worktree"):
        release.publish("example/workspace-r", "1.0.0", "a" * 40, tmp_path, tmp_path, "1", "2")


@pytest.mark.parametrize("severity, blocks", [("CRITICAL", True), ("HIGH", False)])
def test_verification_reapplies_the_current_vulnerability_policy(tmp_path, monkeypatch, severity, blocks):
    candidate, reports = tmp_path / "candidate", tmp_path / "reports"
    candidate.mkdir()
    source = tmp_path / "source"
    for directory in ("workspace_ui/management", "scripts/external"):
        security.write_json(source / directory / "package-lock.json", {"packages": {}})
    with tarfile.open(candidate / "source.tar.gz", "w:gz") as bundle:
        for path in source.rglob("package-lock.json"):
            bundle.add(path, arcname=str(path.relative_to(source)))
    manifest = {"build_images": security.BUILD_IMAGES}
    security.write_json(candidate / "security-manifest.json", manifest)
    identity = {"Target": "runtime", "VulnerabilityID": "CVE-test", "PkgName": "package", "InstalledVersion": "1"}
    exceptions = []
    if severity == "HIGH":
        exceptions = [{**identity, "owner": "maintainers", "reason": "No fix", "mitigation": "Isolation", "review_date": "2000-01-01"}]
    monkeypatch.setattr(security, "ROOT", tmp_path)
    security.write_json(tmp_path / "scripts/vulnerability-exceptions.json", exceptions)
    security.write_json(reports / "vulnerability-exceptions.json", exceptions)
    for name in ("tool-versions", "external-components"):
        security.write_json(reports / f"{name}.json", {})
    security.write_json(
        reports / "npm-audit.json", {key: {"vulnerabilities": {}} for key in ("workspace_ui/management", "scripts/external")}
    )
    for name in ("image", "source", "build-image-0", "build-image-1"):
        report = {"Metadata": {"OS": {"Family": "debian"}}, "Results": [{"Target": "runtime", "Packages": [{"Name": "package"}]}]}
        if name == "image":
            report["Results"][0]["Vulnerabilities"] = [{**identity, "Severity": severity}]
        security.write_json(reports / f"{name}.json", report)
        security.write_json(reports / f"{name}.cdx.json", {"bomFormat": "CycloneDX", "components": [{"name": "package"}]})
    security.write_json(
        reports / "scan-summary.json",
        {
            "passed": True,
            "manifest_sha256": security.checksum(candidate / "security-manifest.json"),
            "files": {path.name: security.checksum(path) for path in reports.iterdir()},
        },
    )
    if blocks:
        with pytest.raises(ValueError, match="current security policy"):
            security.verify_reports(candidate, reports, manifest)
    else:
        security.verify_reports(candidate, reports, manifest)


@pytest.mark.parametrize(
    "paths, expected",
    [
        (["README.md", "docs/workspace-tokens.md"], True),
        (["docs/index.md", "docs/imgs/logo.png"], True),
        (["mkdocs.yml"], False),
        (["scripts/check_docs.py"], False),
        (["docs/fixtures/data.json"], False),
        ([".github/workflows/ci.yml"], False),
        (["workspace_api/views.py"], False),
        (["docs/script.py"], False),
        (["uv.lock"], False),
        ([], False),
    ],
)
def test_check_selection_is_conservative(paths, expected):
    spec = importlib.util.spec_from_file_location("ci_checks", Path(__file__).parents[2] / "scripts/ci-checks.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.documentation_only(paths) is expected
