# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import importlib.metadata
import importlib.util
import io
import json
import subprocess
import tarfile
from datetime import UTC, date, datetime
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
    assert release.select_releases(items, " ") == ["1.10.0", "1.11.0-rc.2"]
    assert release.select_releases(items, " 1.10.0, 1.9.0,1.10.0 ") == ["1.9.0", "1.10.0"]
    with pytest.raises(ValueError, match="published release"):
        release.select_releases(items, "1.9.0,2.0.0")
    with pytest.raises(ValueError, match="published release"):
        release.select_releases(items, "missing")


def test_release_scan_selection_without_stable_release():
    items = [{"tag_name": tag, "draft": False, "prerelease": True} for tag in ("1.0.0-rc.2", "1.0.0-rc.10")]
    assert release.select_releases(items) == ["1.0.0-rc.10"]


@pytest.mark.parametrize(
    "items",
    [
        [],
        [{"tag_name": "1.0.0", "draft": True, "prerelease": False}],
        [{"tag_name": "1.0.0-alpha.1", "draft": False, "prerelease": True}],
        [{"tag_name": "unversioned", "draft": False, "prerelease": False}],
    ],
)
def test_empty_default_release_selection_fails(items):
    with pytest.raises(ValueError, match="No supported published release selected"):
        release.select_releases(items)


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


@pytest.mark.parametrize(
    "draft, existing, error",
    [
        (True, ["workspace-r.tar"], "differs"),
        (False, ["checksums.txt", "workspace-r.tar"], "differs"),
        (False, ["workspace-r.tar"], "missing"),
        (True, ["unexpected.txt"], "unexpected"),
        (True, ["workspace-r.tar", "workspace-r.tar"], "duplicate"),
    ],
)
def test_release_asset_checks_finish_before_uploads(monkeypatch, tmp_path, draft, existing, error):
    asset = tmp_path / "workspace-r.tar"
    asset.write_bytes(b"checked image")
    checksums = tmp_path / "checksums.txt"
    checksums.write_bytes(b"checked sums")
    info = {"isDraft": draft, "assets": [{"name": name} for name in existing]}

    def run(arguments, **kwargs: object) -> subprocess.CompletedProcess[str]:
        if arguments[2] == "view":
            return subprocess.CompletedProcess(arguments, 0, json.dumps(info), "")
        if arguments[2] == "download":
            name = arguments[arguments.index("--pattern") + 1]
            (Path(arguments[-1]) / name).write_bytes(b"different image" if name == asset.name else checksums.read_bytes())
            return subprocess.CompletedProcess(arguments, 0)
        pytest.fail(f"Unexpected release operation: {arguments}")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match=error):
        release.upload_assets("example/workspace-r", "1.0.0-rc.1", [checksums, asset])


def test_release_lookup_failure_does_not_create_a_draft(monkeypatch):
    def run(arguments, **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert arguments[2] == "view"
        return subprocess.CompletedProcess(arguments, 1, "", "HTTP 403: Forbidden")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match="Cannot establish whether the release exists"):
        release.upload_assets("example/workspace-r", "1.0.0-rc.1", [])


@pytest.mark.parametrize(
    "severity, fixed, blocks",
    [("CRITICAL", "", True), ("HIGH", "2", True), ("HIGH", "", True), ("HIGH", "  ", True), ("MEDIUM", "2", False)],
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
    assessment = security.assess(report)
    assert bool(assessment["blocking"]) is blocks
    assert bool(assessment["unfixed_high"]) is (severity == "HIGH" and not fixed.strip())


@pytest.fixture
def exception_policy():
    return {
        "schema": 5,
        "exceptions": [
            {
                "type": "image",
                "scope": "node:22-alpine@sha256:" + "a" * 64,
                "severity": "HIGH",
                "npm_sha256": "b" * 64,
                "lockfile_sha256": "c" * 64,
                "advisories": ["CVE-2026-12345"],
                "accepted_on": "2026-12-02",
                "accepted_by": "oss@versioneer.at",
                "accepted_reason": "Temporary UI build acceptance",
                "mitigation": "Pinned inputs and isolated build",
                "expires_on": "2026-12-09",
            }
        ],
    }


UI_BUILD_SCOPE = "build-ui@sha256:" + "c" * 64


@pytest.fixture
def tar_report():
    return {
        "Results": [
            {
                "Target": "Node.js",
                "Class": "lang-pkgs",
                "Type": "node-pkg",
                "Vulnerabilities": [
                    {
                        "VulnerabilityID": "CVE-2026-12345",
                        "Severity": "HIGH",
                        "FixedVersion": "8.0.0",
                        "PkgName": "tar",
                        "PkgID": "tar@7.5.22",
                        "InstalledVersion": "7.5.22",
                        "PkgIdentifier": {"PURL": "pkg:npm/tar@7.5.22"},
                        "PkgPath": "usr/local/lib/node_modules/npm/node_modules/tar/package.json",
                    }
                ],
            }
        ],
    }


def scan_report(scope: str) -> dict[str, Any]:
    package = {"Name": "test-package", "Version": "1.0.0"}
    if scope == "source":
        return {
            "Results": [
                {"Target": target, "Class": "lang-pkgs", "Type": kind, "Packages": [package]}
                for target, kind in (
                    ("uv.lock", "uv"),
                    ("scripts/external/package-lock.json", "npm"),
                    ("workspace_ui/management/package-lock.json", "npm"),
                )
            ]
        }
    return {
        "Metadata": {"OS": {"Family": "alpine", "Name": "3.24.4"}},
        "Results": [
            {"Target": "test.tar (alpine 3.24.4)", "Class": "os-pkgs", "Type": "alpine", "Packages": [package]},
            {
                "Target": "Node.js" if scope == "build-ui.tar" else "Python",
                "Class": "lang-pkgs",
                "Type": "node-pkg" if scope == "build-ui.tar" else "python-pkg",
                "Packages": [package],
            },
        ],
    }


@pytest.mark.parametrize("severity", ["HIGH", "CRITICAL"])
@pytest.mark.parametrize("scope", [UI_BUILD_SCOPE, "build-api@sha256:" + "b" * 64, "source"])
def test_image_acceptance_covers_only_listed_findings_in_its_build_scope(exception_policy, severity, scope, tar_report):
    exceptions = security.parse_vulnerability_exceptions(json.dumps(exception_policy))
    result = tar_report["Results"][0]
    result["Vulnerabilities"] = [
        {**result["Vulnerabilities"][0], "VulnerabilityID": identifier, "Severity": severity}
        for identifier in ("CVE-2026-12345", "CVE-2026-67890")
    ]
    assessment = security.assess(tar_report, scope, exceptions, date(2026, 12, 2), build_inputs=exception_policy["exceptions"][0])
    if scope == UI_BUILD_SCOPE and severity == "HIGH":
        (finding,) = assessment["accepted"]
        assert finding["VulnerabilityID"] == "CVE-2026-12345"
        assert finding["exception"]["expires_on"] == "2026-12-09"
        assert len(assessment["blocking"]) == 1
    else:
        assert not assessment["accepted"]
        assert len(assessment["blocking"]) == 2


@pytest.mark.parametrize("today", [date(2026, 12, 1), date(2026, 12, 9)])
def test_image_acceptance_is_inactive_before_start_and_on_expiry(exception_policy, today, tar_report):
    exceptions = security.parse_vulnerability_exceptions(json.dumps(exception_policy))
    assessment = security.assess(tar_report, UI_BUILD_SCOPE, exceptions, today, build_inputs=exception_policy["exceptions"][0])
    assert len(assessment["blocking"]) == 1


@pytest.mark.parametrize("key", ["scope", "npm_sha256", "lockfile_sha256"])
def test_changed_build_inputs_require_another_acceptance(exception_policy, key, tar_report):
    exceptions = security.parse_vulnerability_exceptions(json.dumps(exception_policy))
    inputs = {**exception_policy["exceptions"][0], key: "changed"}
    assessment = security.assess(tar_report, UI_BUILD_SCOPE, exceptions, date(2026, 12, 2), build_inputs=inputs)
    assert len(assessment["blocking"]) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"accepted_by": ""},
        {"mitigation": None},
        {"expires_on": "invalid"},
        {"expires_on": "2026-12-02"},
        {"scope": "node:latest"},
        {"npm_sha256": ""},
        {"lockfile_sha256": "invalid"},
        {"advisories": None},
        {"advisories": []},
        {"advisories": ["invalid"]},
        {"advisories": ["CVE-2026-12345", "CVE-2026-12345"]},
    ],
)
def test_invalid_exceptions_are_rejected(exception_policy, change):
    exception_policy["exceptions"][0].update(change)
    with pytest.raises(ValueError):
        security.parse_vulnerability_exceptions(json.dumps(exception_policy))


def test_image_exception_requires_its_digest_and_a_reason_to_defer_a_fix(exception_policy, tar_report):
    scope = "workspace-r@sha256:" + "a" * 64
    entry = exception_policy["exceptions"][0]
    entry["scope"] = scope
    del entry["npm_sha256"], entry["lockfile_sha256"]
    exceptions = security.parse_vulnerability_exceptions(json.dumps(exception_policy))
    today = date(2026, 12, 2)
    assert len(security.assess(tar_report, scope, exceptions, today)["accepted"]) == 1
    assert len(security.assess(tar_report, "workspace-r@sha256:" + "b" * 64, exceptions, today)["blocking"]) == 1

    del entry["accepted_reason"]
    exceptions = security.parse_vulnerability_exceptions(json.dumps(exception_policy))
    assert len(security.assess(tar_report, scope, exceptions, today)["blocking"]) == 1


def test_image_acceptance_cannot_waive_os_support_or_secrets(exception_policy, tar_report):
    exceptions = security.parse_vulnerability_exceptions(json.dumps(exception_policy))
    tar_report["Metadata"] = {"OS": {"EOSL": True}}
    tar_report["Results"][0]["Secrets"] = [{"RuleID": "test"}]
    assessment = security.assess(tar_report, UI_BUILD_SCOPE, exceptions, date(2026, 12, 2), build_inputs=exception_policy["exceptions"][0])
    assert len(assessment["accepted"]) == 1
    assert not security.finding_summary(assessment)["passed"]
    assert len(assessment["errors"]) == 2


@pytest.mark.parametrize(
    ("part", "key", "value"),
    [
        ("result", "Target", "Other Node.js"),
        ("result", "Target", None),
        ("result", "Class", "os-pkgs"),
        ("result", "Type", "npm"),
        ("package", "PkgName", "other-package"),
        ("package", "PkgID", "tar@8.0.0"),
        ("package", "InstalledVersion", "8.0.0"),
        ("package", "PkgIdentifier", {"PURL": "pkg:npm/other@7.5.22"}),
        ("package", "PkgPath", "ui/node_modules/tar/package.json"),
        *[("package", key, None) for key in ("PkgName", "PkgID", "InstalledVersion", "PkgIdentifier", "PkgPath")],
    ],
)
def test_tar_acceptance_requires_reviewed_package_identity_and_location(exception_policy, tar_report, part, key, value):
    exceptions = security.parse_vulnerability_exceptions(json.dumps(exception_policy))
    result = tar_report["Results"][0]
    if part == "package":
        # A second copy must stay blocked even when a reviewed copy is present.
        result["Vulnerabilities"].append({**result["Vulnerabilities"][0], key: value})
    else:
        result[key] = value
    assessment = security.assess(tar_report, UI_BUILD_SCOPE, exceptions, date(2026, 12, 2), build_inputs=exception_policy["exceptions"][0])
    assert len(assessment["blocking"]) == 1
    assert len(assessment["accepted"]) == (1 if part == "package" else 0)


@pytest.mark.parametrize("scope", ["source", "workspace-r@sha256:" + "a" * 64])
def test_dependency_exception_covers_only_an_unfixed_high_in_the_reviewed_inventory(scope):
    report = scan_report("source" if scope == "source" else "runtime")
    result = report["Results"][0]
    finding = {"VulnerabilityID": "CVE-2026-12345", "PkgName": "test-package", "InstalledVersion": "1.0.0", "Severity": "HIGH"}
    result["Vulnerabilities"] = [finding]
    entry = {
        "type": "dependency",
        "scope": scope,
        "severity": "HIGH",
        "advisories": ["CVE-2026-12345"],
        "dependencies_sha256": security.dependency_checksum(scope, report),
        "package": "test-package",
        "installed_version": "1.0.0",
        "accepted_on": "2026-12-02",
        "accepted_by": "oss@versioneer.at",
    }
    exceptions = security.parse_vulnerability_exceptions(json.dumps({"schema": 5, "exceptions": [entry]}))
    today = date(2026, 12, 2)
    assessment = security.assess(report, scope, exceptions, today)
    assert len(assessment["accepted"]) == len(assessment["unfixed_high"]) == 1
    assert not assessment["blocking"]

    result["Vulnerabilities"].extend([{**finding, "PkgName": "other-package"}, {**finding, "FixedVersion": "2.0"}])
    assessment = security.assess(report, scope, exceptions, today)
    assert len(assessment["blocking"]) == 2
    assert len(assessment["accepted"]) == 1

    result["Packages"].append({"Name": "new-package", "Version": "2.0"})
    assessment = security.assess(report, scope, exceptions, today)
    assert len(assessment["blocking"]) == 3
    assert not assessment["accepted"]


@pytest.fixture
def external_source(tmp_path):
    source = tmp_path / "source"
    root = Path(__file__).resolve().parents[2]
    for name in (
        "scripts/external/package.json",
        "scripts/external/package-lock.json",
        "scripts/external/components.json",
        "workspace_ui/management/package-lock.json",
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


def save_test_source(source: Path, candidate: Path) -> None:
    with tarfile.open(candidate / "source.tar.gz", "w:gz") as bundle:
        for path in source.rglob("*"):
            if path.is_file():
                bundle.add(path, arcname=str(path.relative_to(source)))


@pytest.fixture
def accepted_candidate(tmp_path, monkeypatch, exception_policy, external_source, tar_report):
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
    entry["advisories"].append("CVE-2026-12346")
    (source / "Dockerfile").write_text(
        f"FROM {entry['scope']} AS ui-deps\n"
        f"ADD --checksum=sha256:{entry['npm_sha256']} https://registry.npmjs.org/npm/-/npm-11.tgz /tmp/npm.tgz\n"
    )
    entry["lockfile_sha256"] = security.checksum(source / "workspace_ui/management/package-lock.json")
    monkeypatch.setattr(security, "datetime", SimpleNamespace(now=lambda _tz: datetime(2026, 12, 8, 23, 59, tzinfo=UTC)))
    security.write_json(tmp_path / "scripts/vulnerability-exceptions.json", exception_policy)
    save_test_source(source, candidate)
    monkeypatch.setattr(security, "verify", lambda _candidate: manifest)

    def run(arguments, **_kwargs: object) -> None:
        output = Path(arguments[arguments.index("--output") + 1])
        if "convert" in arguments:
            security.write_json(output, {"bomFormat": "CycloneDX", "components": [{"name": "package"}]})
        else:
            scope = "source" if "fs" in arguments else "build-ui.tar" if candidate / "build-ui.tar" in arguments else "runtime"
            data = scan_report(scope)
            if scope == "build-ui.tar":
                data["Results"][1].update(tar_report["Results"][0])
                data["Results"][1]["Vulnerabilities"].append(
                    {**tar_report["Results"][0]["Vulnerabilities"][0], "VulnerabilityID": "CVE-2026-12346"}
                )
            security.write_json(output, data)

    def audit(_source, target) -> dict[str, Any]:
        audits: dict[str, Any] = {key: {"vulnerabilities": {}} for key in ("workspace_ui/management", "scripts/external")}
        security.write_json(target / "npm-audit.json", audits)
        return audits

    monkeypatch.setattr(security, "run", run)
    monkeypatch.setattr(security, "audit_sources", audit)
    monkeypatch.setattr(security, "tool_versions", lambda target, _cache: security.write_json(target / "tool-versions.json", {}))
    security.scan(candidate, reports)
    return candidate, reports, manifest


@pytest.mark.parametrize("change", ["expiry", "policy", "package", "location", "source-inventory", "os-inventory", "sbom"])
def test_image_acceptance_is_retained_and_rechecked_during_publication(tmp_path, monkeypatch, exception_policy, accepted_candidate, change):
    candidate, reports, manifest = accepted_candidate
    summary = json.loads((reports / "scan-summary.json").read_text())
    assert summary["passed"] is True
    assert len(summary["accepted"]) == 2
    assert summary["unfixed_high"] == []
    assert summary["scopes"]["build-ui.tar"]["accepted"] == 2
    assert summary["scopes"]["build-ui.tar"]["unfixed_high"] == 0
    build_report = reports / "build-image-0.json"
    assert len(json.loads(build_report.read_text())["Results"][1]["Vulnerabilities"]) == 2
    (tmp_path / "Dockerfile").write_text("unrelated live checkout")
    security.verify_reports(candidate, reports, manifest)
    expected = "current security policy"
    if change == "expiry":
        monkeypatch.setattr(security, "datetime", SimpleNamespace(now=lambda _tz: datetime(2026, 12, 9, tzinfo=UTC)))
    elif change == "policy":
        exception_policy["exceptions"][0]["accepted_reason"] = "Changed assessment requires another scan"
        security.write_json(tmp_path / "scripts/vulnerability-exceptions.json", exception_policy)
        expected = "exception policy changed"
    else:
        report_path = reports / "source.json" if change == "source-inventory" else build_report
        if change == "sbom":
            report_path = reports / "build-image-0.cdx.json"
        report = json.loads(report_path.read_text())
        if change in {"package", "location"}:
            report["Results"][1]["Vulnerabilities"][0]["PkgName" if change == "package" else "PkgPath"] = "other"
        elif change in {"source-inventory", "os-inventory"}:
            report["Results"].pop(0)
            expected = "inventory"
        else:
            report["components"] = []
            expected = "SBOM component inventory"
        security.write_json(report_path, report)
        summary["files"][report_path.name] = security.checksum(report_path)
        security.write_json(reports / "scan-summary.json", summary)
    with pytest.raises(ValueError, match=expected):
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


def test_scan_refuses_to_reuse_reports_directory(tmp_path):
    reports = tmp_path / "reports"
    reports.mkdir()
    summary = reports / "scan-summary.json"
    summary.write_bytes(b'{"passed": false}')
    with pytest.raises(FileExistsError, match="reports"):
        security.scan(tmp_path / "candidate", reports)
    assert list(reports.iterdir()) == [summary]
    assert summary.read_bytes() == b'{"passed": false}'


@pytest.mark.parametrize("failure", ["scanner", "inventory", "sbom", "external", "audit"])
def test_scan_failures_retain_reports_and_block_publication(tmp_path, monkeypatch, external_source, failure):
    candidate, reports = tmp_path / "candidate", tmp_path / "reports"
    manifest = {"commit": "a" * 40, "image_digest": "sha256:" + "b" * 64, "build_images": {}, "coverage_limits": []}
    security.write_json(candidate / "security-manifest.json", manifest)
    if failure == "external":
        security.write_json(external_source / "scripts/external/components.json", [])
    save_test_source(external_source, candidate)
    monkeypatch.setattr(security, "ROOT", tmp_path)
    security.write_json(tmp_path / security.VULNERABILITY_EXCEPTIONS, {"schema": 5, "exceptions": []})
    monkeypatch.setattr(security, "verify", lambda _candidate: manifest)
    monkeypatch.setattr(security, "tool_versions", lambda *_args: None)

    def run(arguments, **_kwargs: object) -> None:
        output = Path(arguments[arguments.index("--output") + 1])
        if failure == "scanner":
            raise subprocess.CalledProcessError(1, [str(argument) for argument in arguments])
        if "convert" in arguments:
            security.write_json(output, {"bomFormat": "CycloneDX", "components": [] if failure == "sbom" else [{"name": "test"}]})
            return
        report = {} if failure == "inventory" else scan_report("source" if "fs" in arguments else "runtime")
        security.write_json(output, report)

    def audit(_source, target) -> dict[str, Any]:
        if failure == "audit":
            message = "Native dependency audit failed"
            raise ValueError(message)
        audits: dict[str, Any] = {key: {"vulnerabilities": {}} for key in ("workspace_ui/management", "scripts/external")}
        security.write_json(target / "npm-audit.json", audits)
        return audits

    monkeypatch.setattr(security, "run", run)
    monkeypatch.setattr(security, "audit_sources", audit)
    with pytest.raises(ValueError, match="Candidate security policy failed"):
        security.scan(candidate, reports)
    summary = json.loads((reports / "scan-summary.json").read_text())
    assert summary["passed"] is False
    assert summary["errors"]
    assert summary["files"]["summary.md"] == security.checksum(reports / "summary.md")
    if failure != "external":
        assert set(summary["scopes"]) == {"runtime", "source", "native-audits"}
    if failure in {"inventory", "sbom"}:
        assert summary["files"]["image.json"] == security.checksum(reports / "image.json")
        assert summary["files"]["source.json"] == security.checksum(reports / "source.json")
    with pytest.raises(ValueError, match="complete passing scan record"):
        security.verify_reports(candidate, reports, manifest)


@pytest.mark.parametrize("scope", ["runtime", "build-api.tar", "build-ui.tar", "source"])
def test_only_source_inventories_can_omit_the_operating_system(scope):
    report = scan_report(scope)
    report.pop("Metadata", None)
    if scope == "source":
        security.inventory(report, scope)
    else:
        with pytest.raises(ValueError, match="image OS inventory"):
            security.inventory(report, scope)


@pytest.mark.parametrize("change", ["family", "version", "class", "type", "target", "packages", "native"])
@pytest.mark.parametrize("scope", ["runtime", "build-api.tar", "build-ui.tar"])
def test_image_inventories_require_alpine_packages_and_native_dependencies(scope, change):
    report = scan_report(scope)
    security.inventory(report, scope)
    if change in {"family", "version"}:
        report["Metadata"]["OS"].pop("Family" if change == "family" else "Name")
    elif change == "native":
        report["Results"].pop(1)
    else:
        key = {"class": "Class", "type": "Type", "target": "Target", "packages": "Packages"}[change]
        report["Results"][0].pop(key)
    with pytest.raises(ValueError, match="inventory"):
        security.inventory(report, scope)


@pytest.mark.parametrize("target", ["uv.lock", "scripts/external/package-lock.json", "workspace_ui/management/package-lock.json"])
@pytest.mark.parametrize("change", ["target", "type", "packages"])
def test_source_inventories_require_each_dependency_target(target, change):
    report = scan_report("source")
    security.inventory(report, "source")
    result = next(item for item in report["Results"] if item["Target"] == target)
    result.pop({"target": "Target", "type": "Type", "packages": "Packages"}[change])
    with pytest.raises(ValueError, match="Missing dependency inventory"):
        security.inventory(report, "source")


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


@pytest.mark.parametrize("severity, fixed", [("CRITICAL", ""), ("HIGH", ""), ("HIGH", "2")])
def test_verification_reapplies_the_current_vulnerability_policy(tmp_path, monkeypatch, exception_policy, severity, fixed, external_source):
    candidate, reports = tmp_path / "candidate", tmp_path / "reports"
    candidate.mkdir()
    source = external_source
    security.write_json(source / "workspace_ui/management/package-lock.json", {"packages": {}})
    save_test_source(source, candidate)
    manifest = {"image_digest": "sha256:" + "b" * 64, "build_images": security.BUILD_IMAGES}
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
        scope = {"image": "runtime", "source": "source", "build-image-0": "build-api.tar", "build-image-1": "build-ui.tar"}[name]
        report = scan_report(scope)
        if name == "image":
            report["Results"][0]["Vulnerabilities"] = [{**identity, "Severity": severity, "FixedVersion": fixed}]
        security.write_json(reports / f"{name}.json", report)
        security.write_json(reports / f"{name}.cdx.json", {"bomFormat": "CycloneDX", "components": [{"name": "package"}]})
    (reports / "summary.md").write_text("Security scan summary")
    security.write_json(
        reports / "scan-summary.json",
        {
            "passed": True,
            "manifest_sha256": security.checksum(candidate / "security-manifest.json"),
            "files": {path.name: security.checksum(path) for path in reports.iterdir()},
        },
    )
    with pytest.raises(ValueError, match="current security policy"):
        security.verify_reports(candidate, reports, manifest)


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
    spec = importlib.util.spec_from_file_location("ci_checks", Path(__file__).parents[2] / "scripts/ci-checks.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.documentation_only(paths) is expected


@pytest.mark.parametrize("fixed", [False, True])
def test_native_audit_high_blocks_regardless_of_fix_availability(tmp_path, fixed):
    audits = {}
    for directory in ("workspace_ui/management", "scripts/external"):
        security.write_json(tmp_path / directory / "package-lock.json", {"packages": {"node_modules/test-package": {"version": "1.0"}}})
        audits[directory] = {"vulnerabilities": {}}
    audits["workspace_ui/management"]["vulnerabilities"] = {
        "test-package": {"severity": "high", "nodes": ["node_modules/test-package"], "fixAvailable": fixed}
    }
    report = {"Results": security.audit_findings(tmp_path, audits)}
    assessment = security.assess(report, scope="native-audits")
    assert len(assessment["blocking"]) == 1
    assert len(assessment["unfixed_high"]) == int(not fixed)
    assert not assessment["accepted"]
