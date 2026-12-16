# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

"""Save, scan, and verify a container candidate."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tarfile
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
VERSION = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-(alpha|beta|rc)\.(0|[1-9]\d*))?")
BUILD_IMAGES = {"build-api.tar": "test-workspace-r:api-checks", "build-ui.tar": "test-workspace-r:ui-checks"}
SOURCE_INVENTORIES = {"uv.lock": "uv", "scripts/external/package-lock.json": "npm", "workspace_ui/management/package-lock.json": "npm"}


def run(arguments: list[Any], **kwargs: Any) -> subprocess.CompletedProcess:
    return subprocess.run([str(argument) for argument in arguments], check=True, **kwargs)


def tool(name: str) -> Path:
    return ROOT / "build" / "tools" / name


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source_paths(source: Path) -> list[Path]:
    data = run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=source, capture_output=True).stdout
    paths = sorted({Path(name.decode()) for name in data.split(b"\0") if name})
    private = {".aws", ".docker", ".kube", ".ssh", ".config", ".git-credentials", ".netrc", ".npmrc", ".pypirc"}
    result = []
    for path in paths:
        if any(part in private or part.startswith(".env") for part in path.parts) or path.suffix in {".key", ".kubeconfig"}:
            continue
        if path.parts[0] in {".git", ".codex", ".venv", "build", "dist"}:
            continue
        if (source / path).is_file() and not any((source / Path(*path.parts[:i])).is_symlink() for i in range(1, len(path.parts) + 1)):
            result.append(path)
    return result


def unpack(archive: Path, destination: Path) -> None:
    with tarfile.open(archive) as bundle:
        for member in bundle:
            path = Path(member.name)
            if not member.isfile() or path.is_absolute() or ".." in path.parts:
                message = "Unsafe source archive member"
                raise ValueError(message)
            stream = bundle.extractfile(member)
            if stream is None:
                message = "Missing archive member"
                raise ValueError(message)
            target = destination / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with stream, target.open("wb") as output:
                shutil.copyfileobj(stream, output)


def check_external_components(source: Path) -> None:
    directory = source / "scripts/external"
    package = json.loads((directory / "package.json").read_text())
    lock = json.loads((directory / "package-lock.json").read_text())
    version = package["dependencies"]["@luigi-project/core"]
    records = json.loads((directory / "components.json").read_text())
    expected = {f"https://cdn.jsdelivr.net/npm/@luigi-project/core@{version}/luigi.{extension}" for extension in ("css", "js")}
    actual = {record["url"] for record in records}
    differences = {"missing": sorted(expected - actual), "unexpected": sorted(actual - expected)}
    if any(differences.values()):
        detail = "; ".join(f"{kind}: {', '.join(values)}" for kind, values in differences.items() if values)
        message = f"External component inventory differs ({detail})"
        raise ValueError(message)
    if len(records) != len(expected):
        message = "External component inventory has duplicate URLs"
        raise ValueError(message)
    if (
        lock["packages"]["node_modules/@luigi-project/core"]["version"] != version
        or lock["packages"][""]["dependencies"] != package["dependencies"]
    ):
        message = f"External component lock does not match @luigi-project/core {version}"
        raise ValueError(message)
    for record in records:
        if (
            record["component"] != "@luigi-project/core"
            or record["version"] != version
            or not re.fullmatch(r"sha384-[A-Za-z0-9+/]{64}", record["sha384"])
        ):
            message = f"External component identity or integrity hash is invalid: {record['url']}"
            raise ValueError(message)
        for name in ("workspace_ui/luigi-shell/ui.html", "workspace_ui/luigi-shell/standalone/index.html"):
            if f'{record["url"]}" integrity="{record["sha384"]}" crossorigin="anonymous"' not in (source / name).read_text():
                message = f"Runtime CDN reference does not match the scanned inventory: {name}: {record['url']}"
                raise ValueError(message)


def prepare(candidate: Path, version: str, commit: str, image: str, allow_dirty: bool) -> None:
    check_external_components(ROOT)
    head = run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = bool(run(["git", "status", "--porcelain"], capture_output=True).stdout)
    if head != commit or not re.fullmatch(r"[a-f0-9]{40}", commit) or (dirty and not allow_dirty):
        message = "Candidate source must match the commit and have a clean worktree"
        raise ValueError(message)
    candidate.mkdir(parents=True, exist_ok=False)
    run(["docker", "save", "--output", candidate / "workspace-r.tar", image])
    build_images = {}
    for name, reference in BUILD_IMAGES.items():
        run(["docker", "save", "--output", candidate / name, reference])
        build_images[name] = run([tool("crane"), "digest", "--tarball", candidate / name], capture_output=True, text=True).stdout.strip()
    digest = run([tool("crane"), "digest", "--tarball", candidate / "workspace-r.tar"], capture_output=True, text=True).stdout.strip()
    if not DIGEST.fullmatch(digest):
        message = "Invalid candidate image digest"
        raise ValueError(message)
    info = json.loads(run(["docker", "image", "inspect", image], capture_output=True, text=True).stdout)[0]
    labels = info["Config"].get("Labels") or {}
    if labels.get("org.opencontainers.image.revision") != commit or labels.get("version") != version:
        message = "Candidate image labels do not match its source and version"
        raise ValueError(message)
    with tarfile.open(candidate / "source.tar.gz", "w:gz") as bundle:
        for path in source_paths(ROOT):
            bundle.add(ROOT / path, arcname=str(path), recursive=False)
    write_json(
        candidate / "security-manifest.json",
        {
            "version": version,
            "commit": commit,
            "dirty": dirty,
            "image_digest": digest,
            "image_id": info["Id"],
            "platform": info["Os"] + "/" + info["Architecture"],
            "build_images": build_images,
            "base_images": sorted(set(re.findall(r"(?:FROM |COPY --from=)(\S+@sha256:[0-9a-f]{64})", (ROOT / "Dockerfile").read_text()))),
            "files": {name: checksum(candidate / name) for name in ("workspace-r.tar", "source.tar.gz", *BUILD_IMAGES)},
            "coverage_limits": [
                "External services and their images are deployment responsibilities.",
                "Pinned standalone CI lint and scan tools are outside the saved build-image inventories.",
                "Scanner matching can miss vendored and dynamically loaded components.",
                "CDN files are pinned; the external npm lock is scanned separately.",
            ],
        },
    )


def verify(candidate: Path, reports: Path | None = None, version: str | None = None, commit: str | None = None) -> dict[str, Any]:
    manifest = json.loads((candidate / "security-manifest.json").read_text())
    if (version is not None and manifest["version"] != version) or (commit is not None and manifest["commit"] != commit):
        message = "Candidate identity does not match"
        raise ValueError(message)
    if (
        set(manifest["files"]) != {"workspace-r.tar", "source.tar.gz", *BUILD_IMAGES}
        or set(manifest["build_images"]) != BUILD_IMAGES.keys()
        or not DIGEST.fullmatch(manifest["image_digest"])
    ):
        message = "Candidate inventory is incomplete"
        raise ValueError(message)
    for name, expected in manifest["files"].items():
        if checksum(candidate / name) != expected:
            message = f"Candidate checksum does not match: {name}"
            raise ValueError(message)
    actual = run([tool("crane"), "digest", "--tarball", candidate / "workspace-r.tar"], capture_output=True, text=True).stdout.strip()
    if actual != manifest["image_digest"]:
        message = "Candidate image manifest digest does not match"
        raise ValueError(message)
    for name, expected in manifest["build_images"].items():
        actual = run([tool("crane"), "digest", "--tarball", candidate / name], capture_output=True, text=True).stdout.strip()
        if not DIGEST.fullmatch(expected) or actual != expected:
            message = "Build image manifest digest does not match"
            raise ValueError(message)
    if reports is not None:
        verify_reports(candidate, reports, manifest)
    return manifest


def inventory(report: dict[str, Any], scope: str) -> None:
    results = report.get("Results") or []
    if scope == "source":
        expected = [(target, "lang-pkgs", kind) for target, kind in SOURCE_INVENTORIES.items()]
    else:
        os_info = report.get("Metadata", {}).get("OS") or {}
        if os_info.get("Family") != "alpine" or not re.fullmatch(r"\d+\.\d+(?:\.\d+)?", str(os_info.get("Name", ""))):
            message = f"Missing or unexpected image OS inventory: {scope}; require Alpine family and version"
            raise ValueError(message)
        if not any(
            result.get("Class") == "os-pkgs"
            and result.get("Type") == "alpine"
            and str(result.get("Target", "")).endswith(f" (alpine {os_info['Name']})")
            and result.get("Packages")
            and all(package.get("Name") and package.get("Version") for package in result["Packages"])
            for result in results
        ):
            message = f"Missing image OS package inventory: {scope}"
            raise ValueError(message)
        expected = [("Node.js", "lang-pkgs", "node-pkg")] if scope == "build-ui.tar" else [("Python", "lang-pkgs", "python-pkg")]
    for target, category, kind in expected:
        if not any(
            result.get("Target") == target
            and result.get("Class") == category
            and result.get("Type") == kind
            and any(package.get("Name") and package.get("Version") for package in result.get("Packages") or [])
            for result in results
        ):
            message = f"Missing dependency inventory: {scope}: {target} ({kind})"
            raise ValueError(message)


def sbom_inventory(path: Path) -> None:
    sbom = json.loads(path.read_text())
    if sbom.get("bomFormat") != "CycloneDX" or not sbom.get("components"):
        message = f"Missing SBOM component inventory: {path.name}"
        raise ValueError(message)


def verify_reports(candidate: Path, reports: Path, manifest: dict[str, Any]) -> None:
    summary = json.loads((reports / "scan-summary.json").read_text())
    scopes = {"image": "runtime", "source": "source"}
    scopes.update({f"build-image-{index}": archive for index, archive in enumerate(manifest["build_images"])})
    names = list(scopes)
    required = {"tool-versions.json", "npm-audit.json", "vulnerability-exceptions.json", "external-components.json", "summary.md"}
    required.update(name + suffix for name in names for suffix in (".json", ".cdx.json"))
    if (
        not summary["passed"]
        or not required <= summary["files"].keys()
        or summary["manifest_sha256"] != checksum(candidate / "security-manifest.json")
    ):
        message = "Candidate has no complete passing scan record"
        raise ValueError(message)
    for name, expected in summary["files"].items():
        if Path(name).name != name or checksum(reports / name) != expected:
            message = "Scan report checksum does not match"
            raise ValueError(message)
    exception_path = ROOT / "scripts/vulnerability-exceptions.json"
    if checksum(exception_path) != checksum(reports / "vulnerability-exceptions.json"):
        message = "Vulnerability acceptances changed; scan the candidate again"
        raise ValueError(message)
    exceptions = load_vulnerability_exceptions()
    errors = []
    with tempfile.TemporaryDirectory(prefix="workspace-r-verify-") as temporary:
        source = Path(temporary)
        unpack(candidate / "source.tar.gz", source)
        check_external_components(source)
        build_inputs = ui_build_inputs(source) if exceptions else {}
        for name in names:
            report = json.loads((reports / f"{name}.json").read_text())
            inventory(report, scopes[name])
            sbom_inventory(reports / f"{name}.cdx.json")
            findings, _ = policy(report, exceptions, datetime.now(UTC).date(), scope=scopes[name], build_inputs=build_inputs)
            errors.extend(findings)
        audits = json.loads((reports / "npm-audit.json").read_text())
        findings, _ = policy({"Results": audit_findings(source, audits)}, exceptions, datetime.now(UTC).date())
        errors.extend(findings)
    if errors:
        message = "Saved reports fail the current security policy: " + "; ".join(errors)
        raise ValueError(message)


def load_vulnerability_exceptions(path: Path | None = None) -> dict[str, dict[str, Any]]:
    data = json.loads((path or ROOT / "scripts/vulnerability-exceptions.json").read_text())
    if not isinstance(data, dict) or data.get("schema") != 4 or not isinstance(data.get("exceptions"), list):
        message = "Invalid vulnerability exception policy"
        raise ValueError(message)
    fields = ("owner", "reason", "mitigation", "tracking", "accepted_on", "expires_on")
    if any(not isinstance(data.get(key), str) or not data[key].strip() for key in fields):
        message = "Incomplete vulnerability exception assessment"
        raise ValueError(message)
    if date.fromisoformat(data["accepted_on"]) >= date.fromisoformat(data["expires_on"]):
        message = "Invalid vulnerability exception review period"
        raise ValueError(message)
    exceptions = {}
    for entry in data["exceptions"]:
        if (
            not isinstance(entry, dict)
            or entry.get("scope") != "build-ui.tar"
            or entry["scope"] in exceptions
            or not isinstance(entry.get("image"), str)
            or not re.fullmatch(r"node:[^@\s]+@sha256:[0-9a-f]{64}", entry["image"])
            or any(
                not isinstance(entry.get(key), str) or not re.fullmatch(r"[0-9a-f]{64}", entry[key])
                for key in ("npm_sha256", "lockfile_sha256")
            )
        ):
            message = "UI build exceptions require unique scope and pinned inputs"
            raise ValueError(message)
        cves = entry.get("cves")
        if (
            not isinstance(cves, list)
            or not cves
            or any(not isinstance(cve, str) or not re.fullmatch(r"CVE-\d{4}-\d{4,}|GHSA(?:-[a-z0-9]{4}){3}", cve) for cve in cves)
            or len(cves) != len(set(cves))
        ):
            message = "UI build exceptions require unique CVE or GHSA identifiers"
            raise ValueError(message)
        exceptions[entry["scope"]] = {**entry, **{key: data[key] for key in fields}}
    return exceptions


def ui_build_inputs(source: Path) -> dict[str, str]:
    dockerfile = (source / "Dockerfile").read_text()
    image = re.search(r"^FROM (node:\S+@sha256:[0-9a-f]{64}) AS ui-deps$", dockerfile, re.MULTILINE)
    npm = re.search(r"^ADD --checksum=sha256:([0-9a-f]{64}) https://registry\.npmjs\.org/npm/\S+ /tmp/npm\.tgz$", dockerfile, re.MULTILINE)
    if image is None or npm is None:
        message = "Missing pinned UI build inputs"
        raise ValueError(message)
    return {"image": image[1], "npm_sha256": npm[1], "lockfile_sha256": checksum(source / "workspace_ui/management/package-lock.json")}


def blocking_finding(item: dict[str, Any]) -> bool:
    return item.get("Severity") in {"CRITICAL", "HIGH"}


def npm_bundled_tar(result: dict[str, Any], item: dict[str, Any]) -> bool:
    # Identity and path are from the reviewed Trivy Node.js result, not a basename match.
    return (
        result.get("Target") == "Node.js"
        and result.get("Class") == "lang-pkgs"
        and result.get("Type") == "node-pkg"
        and item.get("PkgName") == "tar"
        and item.get("PkgID") == "tar@7.5.22"
        and item.get("InstalledVersion") == "7.5.22"
        and item.get("PkgPath") == "usr/local/lib/node_modules/npm/node_modules/tar/package.json"
        and isinstance(item.get("PkgIdentifier"), dict)
        and item["PkgIdentifier"].get("PURL") == "pkg:npm/tar@7.5.22"
    )


def policy(
    report: dict[str, Any],
    exceptions: dict[str, dict[str, Any]],
    today: date,
    *,
    scope: str = "",
    build_inputs: dict[str, str] | None = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    errors: list[str] = []
    deferred: list[dict[str, Any]] = []
    acceptance = exceptions.get(scope, {}) if scope == "build-ui.tar" else {}
    inputs = build_inputs or {}
    active = bool(
        acceptance
        and date.fromisoformat(acceptance["accepted_on"]) <= today < date.fromisoformat(acceptance["expires_on"])
        and inputs
        and all(acceptance[key] == inputs.get(key) for key in ("image", "npm_sha256", "lockfile_sha256"))
    )
    if report.get("Metadata", {}).get("OS", {}).get("EOSL"):
        errors.append("Runtime OS is unsupported")
    for result in report.get("Results", []):
        if result.get("Secrets"):
            errors.append("Source secret scan found a secret")
        for item in result.get("Vulnerabilities", []):
            severity = item.get("Severity")
            identity = {key: item.get(key, "") for key in ("VulnerabilityID", "PkgID", "PkgName", "InstalledVersion")}
            identity["Target"] = result.get("Target", "")
            identity["PkgPath"] = item.get("PkgPath", "")
            fix_available = bool((item.get("FixedVersion") or "").strip())
            if severity in {"CRITICAL", "HIGH"}:
                blocks = blocking_finding(item)
                accepted = bool(blocks and active and item.get("VulnerabilityID") in acceptance["cves"] and npm_bundled_tar(result, item))
                if blocks and not accepted:
                    errors.append(str(identity))
                if accepted or (severity == "HIGH" and not fix_available):
                    deferred.append(
                        {
                            **identity,
                            "scope": scope,
                            "severity": severity,
                            "accepted": accepted,
                            "fix_available": fix_available,
                            **({"exception": acceptance} if accepted else {}),
                        }
                    )
    return errors, deferred


def tool_versions(reports: Path, cache: Path) -> None:
    version = json.loads(run([tool("trivy"), "--cache-dir", cache, "--version", "--format", "json"], capture_output=True, text=True).stdout)
    write_json(
        reports / "tool-versions.json",
        {
            "trivy": version,
            "tools": json.loads((ROOT / "scripts/tools.json").read_text()),
            "npm": run(["npm", "--version"], capture_output=True, text=True).stdout.strip(),
        },
    )


def audit_sources(source: Path, reports: Path, exceptions: dict[str, dict[str, Any]]) -> tuple[list[str], list[dict[str, Any]]]:
    audits = {}
    for directory in ("workspace_ui/management", "scripts/external"):
        result = subprocess.run(
            ["npm", "audit", "--json", "--ignore-scripts"], cwd=source / directory, capture_output=True, text=True, check=False, timeout=120
        )
        (reports / (directory.replace("/", "-") + "-audit.log")).write_text(result.stdout + result.stderr)
        audit = json.loads(result.stdout)
        audits[directory] = audit
        write_json(reports / "npm-audit.json", audits)
        if result.returncode not in {0, 1} or "error" in audit or "vulnerabilities" not in audit:
            message = "npm audit failed"
            raise ValueError(message)
    return policy({"Results": audit_findings(source, audits)}, exceptions, datetime.now(UTC).date())


def audit_findings(source: Path, audits: dict[str, Any]) -> list[dict[str, Any]]:
    if set(audits) != {"workspace_ui/management", "scripts/external"}:
        message = "Missing native dependency audit"
        raise ValueError(message)
    results = []
    for directory, audit in audits.items():
        packages = json.loads((source / directory / "package-lock.json").read_text())["packages"]
        findings: list[dict[str, Any]] = []
        for name, finding in audit["vulnerabilities"].items():
            findings.extend(
                {
                    "VulnerabilityID": "npm:" + name,
                    "PkgName": name,
                    "InstalledVersion": packages[node]["version"],
                    "Severity": finding["severity"].upper(),
                    "FixedVersion": str(finding["fixAvailable"]) if finding.get("fixAvailable") else "",
                }
                for node in finding.get("nodes", [])
            )
        results.append({"Target": directory + "/package-lock.json", "Vulnerabilities": findings})
    return results


def finding_summary(report: dict[str, Any], errors: list[str], deferred: list[dict[str, Any]]) -> dict[str, Any]:
    accepted = sum(item["accepted"] for item in deferred)
    return {
        "passed": not errors,
        "errors": errors,
        "blockers": sum(blocking_finding(item) for result in report.get("Results", []) for item in result.get("Vulnerabilities", []))
        - accepted,
        "accepted_blockers": accepted,
        "unfixed_high": sum(item["severity"] == "HIGH" and not item["fix_available"] and not item["accepted"] for item in deferred),
    }


def scan_target(
    arguments: list[Any],
    reports: Path,
    name: str,
    scope: str,
    exceptions: dict[str, dict[str, Any]],
    build_inputs: dict[str, str],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    assessment: dict[str, Any] = {"passed": False, "errors": []}
    deferred: list[dict[str, Any]] = []
    try:
        with (reports / f"{name}.log").open("w") as log:
            run(
                [
                    tool("trivy"),
                    *arguments,
                    "--config",
                    "",
                    "--ignorefile",
                    "/dev/null",
                    "--ignore-unfixed=false",
                    "--severity",
                    "UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL",
                    "--scanners",
                    "vuln,secret",
                    "--list-all-pkgs",
                    "--format",
                    "json",
                    "--output",
                    reports / f"{name}.json",
                    "--timeout",
                    "10m",
                    "--cache-dir",
                    ROOT / "build/trivy-cache",
                    "--quiet",
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        report = json.loads((reports / f"{name}.json").read_text())
        errors, deferred = policy(report, exceptions, datetime.now(UTC).date(), scope=scope, build_inputs=build_inputs)
        assessment.update(finding_summary(report, errors, deferred))
        inventory(report, scope)
        run(
            [
                tool("trivy"),
                "convert",
                "--scanners",
                "vuln",
                "--format",
                "cyclonedx",
                "--output",
                reports / f"{name}.cdx.json",
                reports / f"{name}.json",
            ]
        )
        sbom_inventory(reports / f"{name}.cdx.json")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        assessment["errors"].append(str(error))
    assessment["passed"] = not assessment["errors"]
    if scope in exceptions:
        assessment["exception_expires_on"] = exceptions[scope]["expires_on"]
    return assessment, deferred


def write_scan_summary(reports: Path, summary: dict[str, Any]) -> None:
    lines = [
        "# Security scan",
        "",
        "Result: **" + ("PASS" if summary["passed"] else "FAIL") + "**",
        "",
        "Counts are package occurrences; unfixed HIGH excludes accepted blockers. Unavailable counts are unknown.",
        "",
        "| Scope | Result | Blockers | Accepted blockers | Unfixed HIGH | Exception expiry (UTC) |",
        "| --- | --- | ---: | ---: | ---: | --- |",
    ]
    for scope, assessment in summary["scopes"].items():
        result = "PASS" if assessment["passed"] else "FAIL"
        counts = " | ".join(str(assessment.get(key, "unknown")) for key in ("blockers", "accepted_blockers", "unfixed_high"))
        lines.append(f"| `{scope}` | {result} | {counts} | {assessment.get('exception_expires_on', '—')} |")
    if summary["errors"]:
        lines.extend(["", "## Errors", "", *["- " + error for error in summary["errors"]]])
    lines.extend(["", "See scan-summary.json and the scope reports for findings, checksums, and coverage limits."])
    (reports / "summary.md").write_text("\n".join(lines) + "\n")


def scan(candidate: Path, reports: Path) -> None:
    reports.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {"passed": False, "errors": [], "files": {}, "scopes": {}, "unfixed_high": [], "accepted": []}
    cache = ROOT / "build/trivy-cache"
    try:
        manifest = verify(candidate)
        summary.update(
            {
                "manifest_sha256": checksum(candidate / "security-manifest.json"),
                "image_digest": manifest["image_digest"],
                "commit": manifest["commit"],
                "scanned_at": datetime.now(UTC).isoformat(),
                "coverage_limits": manifest["coverage_limits"],
            }
        )
        with tempfile.TemporaryDirectory(prefix="workspace-r-scan-") as temporary:
            source = Path(temporary)
            unpack(candidate / "source.tar.gz", source)
            check_external_components(source)
            exception_path = ROOT / "scripts/vulnerability-exceptions.json"
            exceptions = load_vulnerability_exceptions()
            build_inputs = ui_build_inputs(source) if exceptions else {}
            shutil.copyfile(exception_path, reports / "vulnerability-exceptions.json")
            write_json(reports / "external-components.json", json.loads((source / "scripts/external/components.json").read_text()))
            targets = [
                ("image", "runtime", ["image", "--input", candidate / "workspace-r.tar"]),
                ("source", "source", ["fs", "--include-dev-deps", source]),
            ]
            targets.extend(
                (f"build-image-{index}", name, ["image", "--input", candidate / name])
                for index, name in enumerate(manifest["build_images"])
            )
            for name, scope, arguments in targets:
                assessment, deferred = scan_target(arguments, reports, name, scope, exceptions, build_inputs)
                summary["scopes"][scope] = assessment
                summary["errors"].extend(f"{scope}: {error}" for error in assessment["errors"])
                summary["unfixed_high"].extend(item for item in deferred if not item["accepted"])
                summary["accepted"].extend(item for item in deferred if item["accepted"])
            summary["scopes"]["native-audits"] = {"passed": False, "errors": []}
            try:
                errors, deferred = audit_sources(source, reports, exceptions)
                audits = json.loads((reports / "npm-audit.json").read_text())
                summary["scopes"]["native-audits"] = finding_summary({"Results": audit_findings(source, audits)}, errors, deferred)
                summary["errors"].extend(f"native-audits: {error}" for error in errors)
                summary["unfixed_high"].extend(item for item in deferred if not item["accepted"])
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                summary["scopes"]["native-audits"]["errors"].append(str(error))
                summary["errors"].append(f"native-audits: {error}")
        summary["passed"] = not summary["errors"]
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        summary["errors"].append(str(error))
    finally:
        try:
            tool_versions(reports, cache)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            summary["errors"].append(str(error))
            summary["passed"] = False
        write_scan_summary(reports, summary)
        summary["files"] = {path.name: checksum(path) for path in reports.iterdir() if path.is_file() and path.name != "scan-summary.json"}
        write_json(reports / "scan-summary.json", summary)
    if not summary["passed"]:
        failures = "\n".join(f"- {error}" for error in summary["errors"])
        message = f"Candidate security policy failed:\n{failures}\nSee {reports / 'scan-summary.json'}"
        raise ValueError(message)


def smoke(candidate: Path) -> None:
    manifest = verify(candidate)
    run(["docker", "load", "--input", candidate / "workspace-r.tar"])
    image = manifest["image_id"]
    # Package metadata can retain the tag spelling while wheel names normalize it.
    package_version = re.sub(
        r"-(alpha|beta|rc)\.(\d+)$", lambda match: {"alpha": "a", "beta": "b", "rc": "rc"}[match[1]] + match[2], manifest["version"]
    )
    run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            image,
            "python",
            "-c",
            (
                "import importlib.metadata as m; actual = m.version('workspace-r'); "
                f"expected = {(manifest['version'], package_version)!r}; "
                "assert actual in expected, f'Package version {actual!r} does not match {expected!r}'"
            ),
        ]
    )
    with tempfile.TemporaryDirectory(prefix="workspace-r-smoke-") as temporary:
        kubeconfig = Path(temporary) / "config"
        kubeconfig.write_text(
            "apiVersion: v1\nkind: Config\nclusters:\n- name: test\n  cluster:\n    server: https://127.0.0.1:9\n"
            "contexts:\n- name: test\n  context:\n    cluster: test\n    user: test\n"
            "current-context: test\nusers:\n- name: test\n  user: {}\n"
        )
        run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--mount",
                f"type=bind,src={kubeconfig},dst=/tmp/test-config,readonly",
                "--mount",
                f"type=bind,src={ROOT / 'scripts/smoke_image.py'},dst=/home/app/smoke_image.py,readonly",
                "-e",
                "KUBECONFIG=/tmp/test-config",
                "-e",
                "AUTH_MODE=gateway",
                "-e",
                "UI_MODE=ui",
                image,
                "python",
                "/home/app/smoke_image.py",
            ]
        )
    run(["docker", "run", "--rm", "--network", "none", image, "gunicorn", "--version"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "smoke", "scan", "verify"))
    parser.add_argument("--candidate", type=Path, default=ROOT / "build/candidate")
    parser.add_argument("--reports", type=Path, default=ROOT / "build/security")
    parser.add_argument("--version")
    parser.add_argument("--commit")
    parser.add_argument("--image", default="test-workspace-r:candidate")
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args()
    if args.command == "prepare":
        if not args.version or not args.commit:
            parser.error("prepare requires --version and --commit")
        prepare(args.candidate, args.version, args.commit, args.image, args.allow_dirty)
    elif args.command == "smoke":
        smoke(args.candidate)
    elif args.command == "scan":
        scan(args.candidate, args.reports)
    else:
        verify(args.candidate, args.reports, args.version, args.commit)


if __name__ == "__main__":
    main()
