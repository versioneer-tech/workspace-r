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
from typing import Any

import pytest

from scripts import release, security


@pytest.mark.parametrize(
    "release_version, installed_version, matches",
    [
        ("1.0.0", "1.0.0", True),
        ("1.0.0-rc.1", "1.0.0-rc.1", True),
        ("1.0.0-rc.1", "1.0.0rc1", True),
        ("1.0.0-alpha.1", "1.0.0a1", True),
        ("1.0.0-beta.1", "1.0.0b1", True),
        ("0.0.0.dev0+abc123", "0.0.0.dev0+abc123", True),
        ("1.0.0-rc.1", "1.0.0rc2", False),
    ],
)
def test_image_smoke_checks_the_installed_package_version(monkeypatch, tmp_path, release_version, installed_version, matches):
    monkeypatch.setattr(security, "verify", lambda _candidate: {"version": release_version, "image_id": "test-image"})
    monkeypatch.setattr(importlib.metadata, "version", lambda _name: installed_version)
    checks = []

    def run(arguments) -> None:
        if arguments[-2] == "-c":
            exec(arguments[-1])  # noqa: S102 - Execute the smoke check with controlled metadata.
            checks.append("version")

    monkeypatch.setattr(security, "run", run)
    if matches:
        security.smoke(tmp_path)
        assert checks == ["version"]
    else:
        with pytest.raises(AssertionError, match="does not match"):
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


@pytest.mark.parametrize(
    "severity, fixed, blocks", [("CRITICAL", "", True), ("HIGH", "2", True), ("HIGH", "", False), ("MEDIUM", "2", False)]
)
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
    errors, deferred = security.policy(report, {}, date(2026, 11, 29))
    assert bool(errors) is blocks
    if severity == "HIGH" and not fixed:
        assert deferred[0]["accepted"] is False
    else:
        assert deferred == []


@pytest.fixture
def exception_policy():
    return {
        "schema": 3,
        "owner": "maintainers",
        "reason": "Temporary UI build acceptance",
        "mitigation": "Pinned inputs and isolated build",
        "tracking": "SECURITY.md#temporary-vulnerability-exceptions",
        "accepted_on": "2026-12-02",
        "expires_on": "2026-12-09",
        "exceptions": [
            {
                "scope": "build-ui.tar",
                "image": "node:22-alpine@sha256:" + "a" * 64,
                "npm_sha256": "b" * 64,
                "lockfile_sha256": "c" * 64,
            }
        ],
    }


@pytest.mark.parametrize("severity", ["HIGH", "CRITICAL"])
@pytest.mark.parametrize("scope", ["build-ui.tar", "build-api.tar", "runtime", "source", ""])
def test_image_acceptance_covers_new_findings_only_in_its_build_scope(tmp_path, exception_policy, severity, scope):
    path = tmp_path / "exceptions.json"
    security.write_json(path, exception_policy)
    exceptions = security.load_vulnerability_exceptions(path)
    inputs = exception_policy["exceptions"][0]
    report = {
        "Results": [
            {"Target": "new-package", "Vulnerabilities": [{"VulnerabilityID": "CVE-new", "Severity": severity, "FixedVersion": "2"}]}
        ]
    }
    errors, deferred = security.policy(report, exceptions, date(2026, 12, 2), scope=scope, build_inputs=inputs)
    assert bool(errors) is (scope != "build-ui.tar")
    assert len(deferred) == (1 if scope == "build-ui.tar" else 0)
    if deferred:
        assert deferred[0]["exception"]["expires_on"] == "2026-12-09"


@pytest.mark.parametrize("today", [date(2026, 12, 1), date(2026, 12, 9)])
def test_image_acceptance_is_inactive_before_start_and_on_expiry(tmp_path, exception_policy, today):
    path = tmp_path / "exceptions.json"
    security.write_json(path, exception_policy)
    exceptions = security.load_vulnerability_exceptions(path)
    report = {"Results": [{"Vulnerabilities": [{"Severity": "CRITICAL"}]}]}
    errors, deferred = security.policy(report, exceptions, today, scope="build-ui.tar", build_inputs=exception_policy["exceptions"][0])
    assert len(errors) == 1
    assert deferred == []


@pytest.mark.parametrize("key", ["image", "npm_sha256", "lockfile_sha256"])
def test_changed_build_inputs_require_another_acceptance(tmp_path, exception_policy, key):
    path = tmp_path / "exceptions.json"
    security.write_json(path, exception_policy)
    exceptions = security.load_vulnerability_exceptions(path)
    inputs = {**exception_policy["exceptions"][0], key: "changed"}
    report = {"Results": [{"Vulnerabilities": [{"Severity": "CRITICAL"}]}]}
    errors, deferred = security.policy(report, exceptions, date(2026, 12, 2), scope="build-ui.tar", build_inputs=inputs)
    assert len(errors) == 1
    assert deferred == []


@pytest.mark.parametrize(
    "change", [{"schema": 1}, {"owner": ""}, {"mitigation": None}, {"expires_on": "invalid"}, {"expires_on": "2026-12-02"}]
)
def test_incomplete_or_invalid_shared_assessments_are_rejected(tmp_path, exception_policy, change):
    path = tmp_path / "exceptions.json"
    security.write_json(path, {**exception_policy, **change})
    with pytest.raises(ValueError):
        security.load_vulnerability_exceptions(path)


@pytest.mark.parametrize("change", [{"scope": "runtime"}, {"image": "node:latest"}, {"npm_sha256": ""}, {"lockfile_sha256": "invalid"}])
def test_image_exceptions_require_the_approved_scope_and_immutable_inputs(tmp_path, exception_policy, change):
    path = tmp_path / "exceptions.json"
    exception_policy["exceptions"][0].update(change)
    security.write_json(path, exception_policy)
    with pytest.raises(ValueError, match="pinned inputs"):
        security.load_vulnerability_exceptions(path)


@pytest.mark.parametrize("accepted", [False, True])
def test_image_acceptance_cannot_waive_os_support_or_secrets(tmp_path, exception_policy, accepted):
    path = tmp_path / "exceptions.json"
    security.write_json(path, exception_policy)
    exceptions = security.load_vulnerability_exceptions(path)
    report = {
        "Metadata": {"OS": {"EOSL": True}},
        "Results": [{"Secrets": [{"RuleID": "test"}], "Vulnerabilities": [{"Severity": "CRITICAL"}]}],
    }
    errors, deferred = security.policy(
        report, exceptions if accepted else {}, date(2026, 12, 2), scope="build-ui.tar", build_inputs=exception_policy["exceptions"][0]
    )
    assert len(errors) == (2 if accepted else 3)
    assert bool(deferred) is accepted


@pytest.fixture
def external_source(tmp_path):
    source = tmp_path / "source"
    root = Path(__file__).resolve().parents[2]
    for name in (
        "scripts/external/package.json",
        "scripts/external/package-lock.json",
        "scripts/external/components.json",
        "workspace_ui/luigi-shell/ui.html",
        "workspace_ui/luigi-shell/standalone/index.html",
    ):
        target = source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((root / name).read_bytes())
    return source


@pytest.mark.parametrize("kind", ["missing", "unexpected", "component", "version", "sha384", "lock", "runtime"])
def test_external_inventory_rejects_mismatches_with_useful_details(external_source, kind):
    security.check_external_components(external_source)
    path = external_source / "scripts/external/components.json"
    records = json.loads(path.read_text())
    url = records[0]["url"]
    expected = url
    if kind == "missing":
        records.pop(0)
    elif kind == "unexpected":
        expected = "https://example.test/unexpected.js"
        records.append({**records[0], "url": expected})
    elif kind == "lock":
        path = external_source / "scripts/external/package-lock.json"
        lock = json.loads(path.read_text())
        lock["packages"]["node_modules/@luigi-project/core"]["version"] = "0.0.0"
        security.write_json(path, lock)
        expected = "@luigi-project/core"
    elif kind == "runtime":
        shell = external_source / "workspace_ui/luigi-shell/ui.html"
        shell.write_text(shell.read_text().replace(url, "https://example.test/other.css"))
    else:
        records[0][kind] = "invalid"
    if kind != "lock":
        security.write_json(path, records)
    with pytest.raises(ValueError) as error:
        security.check_external_components(external_source)
    assert expected in str(error.value)


def test_image_acceptance_is_retained_and_rechecked_during_publication(tmp_path, monkeypatch, exception_policy, external_source):
    monkeypatch.setattr(security, "ROOT", tmp_path)
    candidate, reports = tmp_path / "candidate", tmp_path / "reports"
    manifest = {
        "commit": "a" * 40,
        "image_digest": "sha256:" + "b" * 64,
        "build_images": {"build-ui.tar": "sha256:" + "c" * 64},
        "coverage_limits": [],
    }
    security.write_json(candidate / "security-manifest.json", manifest)
    source = external_source
    security.write_json(source / "workspace_ui/management/package-lock.json", {"packages": {}})
    entry = exception_policy["exceptions"][0]
    (source / "Dockerfile").write_text(
        f"FROM {entry['image']} AS ui-deps\n"
        f"ADD --checksum=sha256:{entry['npm_sha256']} https://registry.npmjs.org/npm/-/npm-11.tgz /tmp/npm.tgz\n"
    )
    entry["lockfile_sha256"] = security.checksum(source / "workspace_ui/management/package-lock.json")
    exception_policy["expires_on"] = "9999-12-31"
    security.write_json(tmp_path / "scripts/vulnerability-exceptions.json", exception_policy)
    with tarfile.open(candidate / "source.tar.gz", "w:gz") as bundle:
        for path in source.rglob("*"):
            if path.is_file():
                bundle.add(path, arcname=str(path.relative_to(source)))
    monkeypatch.setattr(security, "verify", lambda _candidate: manifest)

    def run(arguments, **_kwargs: object) -> None:
        output = Path(arguments[arguments.index("--output") + 1])
        if "convert" in arguments:
            security.write_json(output, {"bomFormat": "CycloneDX", "components": [{"name": "package"}]})
        else:
            data: dict[str, Any] = {"Metadata": {"OS": {"Family": "alpine"}}, "Results": [{"Packages": [{"Name": "package"}]}]}
            if candidate / "build-ui.tar" in arguments:
                data["Results"][0]["Vulnerabilities"] = [{"VulnerabilityID": "CVE-new", "Severity": "CRITICAL"}]
            security.write_json(output, data)

    def audit(_source, target, _exceptions) -> tuple[list, list]:
        security.write_json(
            target / "npm-audit.json", {key: {"vulnerabilities": {}} for key in ("workspace_ui/management", "scripts/external")}
        )
        return [], []

    monkeypatch.setattr(security, "run", run)
    monkeypatch.setattr(security, "audit_sources", audit)
    monkeypatch.setattr(security, "tool_versions", lambda target, _cache: security.write_json(target / "tool-versions.json", {}))
    security.scan(candidate, reports)
    summary = json.loads((reports / "scan-summary.json").read_text())
    assert summary["passed"] is True
    assert summary["accepted"][0]["VulnerabilityID"] == "CVE-new"
    assert json.loads((reports / "build-image-0.json").read_text())["Results"][0]["Vulnerabilities"][0]["Severity"] == "CRITICAL"
    (tmp_path / "Dockerfile").write_text("unrelated live checkout")
    security.verify_reports(candidate, reports, manifest)
    manifest["build_images"] = {"build-api.tar": "sha256:" + "c" * 64}
    with pytest.raises(ValueError, match="current security policy"):
        security.verify_reports(candidate, reports, manifest)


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


@pytest.mark.parametrize("failure", ["scanner", "inventory", "sbom", "external"])
def test_scan_failures_retain_reports_and_block_publication(tmp_path, monkeypatch, external_source, failure):
    candidate, reports = tmp_path / "candidate", tmp_path / "reports"
    manifest = {"commit": "a" * 40, "image_digest": "sha256:" + "b" * 64, "build_images": {}, "coverage_limits": []}
    security.write_json(candidate / "security-manifest.json", manifest)
    if failure == "external":
        security.write_json(external_source / "scripts/external/components.json", [])
    with tarfile.open(candidate / "source.tar.gz", "w:gz") as bundle:
        for path in external_source.rglob("*"):
            if path.is_file():
                bundle.add(path, arcname=str(path.relative_to(external_source)))
    monkeypatch.setattr(security, "verify", lambda _candidate: manifest)
    monkeypatch.setattr(security, "load_vulnerability_exceptions", dict)
    monkeypatch.setattr(security, "tool_versions", lambda *_args: None)

    def run(arguments, **_kwargs: object) -> None:
        output = Path(arguments[arguments.index("--output") + 1])
        if failure == "scanner" or "convert" in arguments:
            raise subprocess.CalledProcessError(1, [str(argument) for argument in arguments])
        report = {} if failure == "inventory" else {"Metadata": {"OS": {"Family": "alpine"}}, "Results": [{"Packages": [{"Name": "test"}]}]}
        security.write_json(output, report)

    monkeypatch.setattr(security, "run", run)
    with pytest.raises(ValueError, match="Candidate security policy failed"):
        security.scan(candidate, reports)
    summary = json.loads((reports / "scan-summary.json").read_text())
    assert summary["passed"] is False
    assert summary["errors"]
    if failure in {"inventory", "sbom"}:
        assert summary["files"]["image.json"] == security.checksum(reports / "image.json")
    with pytest.raises(ValueError, match="complete passing scan record"):
        security.verify_reports(candidate, reports, manifest)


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
def test_verification_reapplies_the_current_vulnerability_policy(
    tmp_path, monkeypatch, exception_policy, severity, blocks, external_source
):
    candidate, reports = tmp_path / "candidate", tmp_path / "reports"
    candidate.mkdir()
    source = external_source
    security.write_json(source / "workspace_ui/management/package-lock.json", {"packages": {}})
    with tarfile.open(candidate / "source.tar.gz", "w:gz") as bundle:
        for path in source.rglob("*"):
            if path.is_file():
                bundle.add(path, arcname=str(path.relative_to(source)))
    manifest = {"build_images": security.BUILD_IMAGES}
    security.write_json(candidate / "security-manifest.json", manifest)
    identity = {"Target": "runtime", "VulnerabilityID": "CVE-test", "PkgName": "package", "InstalledVersion": "1"}
    exception_policy["exceptions"] = []
    exceptions = exception_policy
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
