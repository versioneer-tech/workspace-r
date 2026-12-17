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
from functools import cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
SHA256 = re.compile(r"[0-9a-f]{64}")
ADVISORY = re.compile(r"CVE-\d{4}-\d{4,}|GHSA(?:-[a-z0-9]{4}){3}")
VULNERABILITY_EXCEPTIONS = Path("scripts/vulnerability-exceptions.json")
DEPENDENCY_FIELDS = ("dependencies_sha256", "package", "installed_version")
UI_BUILD_FIELDS = ("npm_sha256", "lockfile_sha256")
VERSION = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-(alpha|beta|rc)\.(0|[1-9]\d*))?")
BUILD_IMAGES = {"build-api.tar": "test-workspace-r:api-checks", "build-ui.tar": "test-workspace-r:ui-checks"}
SOURCE_INVENTORIES = {"uv.lock": "uv", "scripts/external/package-lock.json": "npm", "workspace_ui/management/package-lock.json": "npm"}
NPM_PROJECTS = ("workspace_ui/management", "scripts/external")

VulnerabilityExceptions = dict[tuple[str, ...], dict[str, Any]]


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


def scan_scopes(manifest: dict[str, Any]) -> dict[str, tuple[str, str]]:
    scopes = {"image": ("runtime", f"workspace-r@{manifest['image_digest']}"), "source": ("source", "source")}
    scopes.update(
        (f"build-image-{index}", (archive, f"{Path(archive).stem}@{digest}"))
        for index, (archive, digest) in enumerate(manifest["build_images"].items())
    )
    return scopes


def verify_reports(candidate: Path, reports: Path, manifest: dict[str, Any]) -> None:
    summary = json.loads((reports / "scan-summary.json").read_text())
    scopes = scan_scopes(manifest)
    required = {"tool-versions.json", "npm-audit.json", VULNERABILITY_EXCEPTIONS.name, "external-components.json", "summary.md"}
    required.update(name + suffix for name in scopes for suffix in (".json", ".cdx.json"))
    if (
        summary.get("passed") is not True
        or summary.get("errors") != []
        or summary.get("commit") != manifest["commit"]
        or summary.get("image_digest") != manifest["image_digest"]
        or set(summary.get("scopes", {})) != {label for label, _ in scopes.values()} | {"native-audits"}
        or any(item.get("passed") is not True or item.get("blocking") != 0 for item in summary["scopes"].values())
        or not required <= summary["files"].keys()
        or summary["manifest_sha256"] != checksum(candidate / "security-manifest.json")
    ):
        message = "Candidate has no complete passing scan record"
        raise ValueError(message)
    for name, expected in summary["files"].items():
        if Path(name).name != name or checksum(reports / name) != expected:
            message = "Scan report checksum does not match"
            raise ValueError(message)
    verify_scan_policy(candidate, reports, scopes)


def verify_scan_policy(candidate: Path, reports: Path, scopes: dict[str, tuple[str, str]]) -> None:
    policy = (ROOT / VULNERABILITY_EXCEPTIONS).read_bytes()
    if policy != (reports / VULNERABILITY_EXCEPTIONS.name).read_bytes():
        message = "Vulnerability exception policy changed; rescan the candidate"
        raise ValueError(message)
    exceptions = parse_vulnerability_exceptions(policy)
    today = datetime.now(UTC).date()
    errors = []
    with tempfile.TemporaryDirectory(prefix="workspace-r-verify-") as temporary:
        source = Path(temporary)
        unpack(candidate / "source.tar.gz", source)
        check_external_components(source)
        build_inputs = ui_build_inputs(source) if any("npm_sha256" in entry for entry in exceptions.values()) else None
        for name, (label, scope) in scopes.items():
            report = json.loads((reports / f"{name}.json").read_text())
            inventory(report, label)
            sbom_inventory(reports / f"{name}.cdx.json")
            assessment = assess(report, scope, exceptions, today, build_inputs=build_inputs if label == "build-ui.tar" else None)
            errors.extend(finding_summary(assessment)["errors"])
        audits = json.loads((reports / "npm-audit.json").read_text())
        errors.extend(finding_summary(assess({"Results": audit_findings(source, audits)}, scope="native-audits"))["errors"])
    if errors:
        message = "Saved reports fail the current security policy: " + "; ".join(errors)
        raise ValueError(message)


def acceptance_date(value: object) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        message = "Vulnerability exception dates must use YYYY-MM-DD"
        raise ValueError(message)
    return date.fromisoformat(value)


def exception_identity(entry: dict[str, Any]) -> tuple[str, ...]:
    required = {"type", "scope", "severity", "advisories", "accepted_on", "accepted_by"}
    optional = {"accepted_reason", "expires_on", "mitigation"}
    dependency = entry["type"] == "dependency"
    ui_build = bool(entry.keys() & set(UI_BUILD_FIELDS))
    fields = DEPENDENCY_FIELDS if dependency else UI_BUILD_FIELDS if ui_build else ()
    required.update(fields)
    if not required <= entry.keys() or entry.keys() - required - optional:
        message = "Invalid vulnerability exception fields"
        raise ValueError(message)
    severity, scope = entry["severity"], entry["scope"]
    if severity not in ("HIGH", "CRITICAL") or (dependency and severity != "HIGH"):
        message = "Invalid vulnerability exception severity"
        raise ValueError(message)
    if not isinstance(scope, str) or not ((dependency and scope == "source") or re.fullmatch(r"[^@\s]+@sha256:[0-9a-f]{64}", scope)):
        message = "Vulnerability exceptions require an immutable image or source scope"
        raise ValueError(message)
    if ui_build and (not scope.startswith("node:") or "expires_on" not in entry):
        message = "UI build exceptions require pinned inputs and an expiry date"
        raise ValueError(message)
    if any(not isinstance(entry[field], str) or not entry[field].strip() for field in fields):
        message = "Incomplete vulnerability exception identity"
        raise ValueError(message)
    if any(not SHA256.fullmatch(entry[field]) for field in fields if field.endswith("_sha256")):
        message = "Invalid vulnerability exception checksum"
        raise ValueError(message)
    return tuple(entry[field] for field in fields) if dependency else ()


def validate_acceptance(entry: dict[str, Any]) -> None:
    accepted_on, accepted_by = acceptance_date(entry["accepted_on"]), entry["accepted_by"]
    if not isinstance(accepted_by, str) or not re.fullmatch(r"[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+", accepted_by):
        message = "Vulnerability exceptions need an accepted_by email address"
        raise ValueError(message)
    if "expires_on" in entry and acceptance_date(entry["expires_on"]) <= accepted_on:
        message = "Vulnerability exception expiry must follow acceptance"
        raise ValueError(message)
    for field in ("accepted_reason", "mitigation"):
        if field in entry and (not isinstance(entry[field], str) or not entry[field].strip()):
            message = f"Vulnerability exception {field} must be non-empty text"
            raise ValueError(message)


def parse_vulnerability_exceptions(data: bytes | str) -> VulnerabilityExceptions:
    policy = json.loads(data)
    if (
        not isinstance(policy, dict)
        or set(policy) != {"schema", "exceptions"}
        or policy["schema"] != 5
        or not isinstance(policy["exceptions"], list)
    ):
        message = "Invalid vulnerability exception policy"
        raise ValueError(message)
    exceptions: VulnerabilityExceptions = {}
    for entry in policy["exceptions"]:
        if not isinstance(entry, dict) or entry.get("type") not in ("image", "dependency"):
            message = "Invalid vulnerability exception type"
            raise ValueError(message)
        identity = exception_identity(entry)
        validate_acceptance(entry)
        advisories = entry["advisories"]
        if not isinstance(advisories, list) or not advisories:
            message = "Vulnerability exceptions need CVE or GHSA advisories"
            raise ValueError(message)
        for advisory in advisories:
            if not isinstance(advisory, str) or not ADVISORY.fullmatch(advisory):
                message = "Invalid vulnerability advisory identifier"
                raise ValueError(message)
            key = (entry["scope"], entry["severity"], advisory, *identity)
            if key in exceptions:
                message = f"Duplicate vulnerability exception: {' '.join(key[:3])}"
                raise ValueError(message)
            exceptions[key] = entry
    return exceptions


def ui_build_inputs(source: Path) -> dict[str, str]:
    dockerfile = (source / "Dockerfile").read_text()
    image = re.search(r"^FROM (node:\S+@sha256:[0-9a-f]{64}) AS ui-deps$", dockerfile, re.MULTILINE)
    npm = re.search(r"^ADD --checksum=sha256:([0-9a-f]{64}) https://registry\.npmjs\.org/npm/\S+ /tmp/npm\.tgz$", dockerfile, re.MULTILINE)
    if image is None or npm is None:
        message = "Missing pinned UI build inputs"
        raise ValueError(message)
    return {"scope": image[1], "npm_sha256": npm[1], "lockfile_sha256": checksum(source / "workspace_ui/management/package-lock.json")}


def dependency_checksum(scope: str, report: dict[str, Any]) -> str:
    # Bind the exception to the inventory regardless of report order or checkout path.
    packages = sorted(
        json.dumps(
            {
                "type": result.get("Type"),
                "class": result.get("Class"),
                "purl": (package.get("Identifier") or {}).get("PURL"),
                **{
                    key: package.get(key)
                    for key in ("Name", "Version", "Epoch", "Release", "Arch", "SrcName", "SrcVersion", "SrcEpoch", "SrcRelease")
                },
            },
            sort_keys=True,
        )
        for result in report.get("Results") or []
        for package in result.get("Packages") or []
    )
    os_info = report.get("Metadata", {}).get("OS") or {}
    identity = {"scope": scope, "packages": packages, "os": {key: os_info.get(key) for key in ("Family", "Name")}}
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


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


def finding_exception(
    exceptions: VulnerabilityExceptions,
    key: tuple[str, ...],
    build_inputs: dict[str, str] | None,
    result: dict[str, Any],
    item: dict[str, Any],
) -> dict[str, Any] | None:
    entry = exceptions.get(key)
    if entry and "npm_sha256" not in entry:
        return entry
    if build_inputs and key[0].startswith("build-ui@") and len(key) == 3 and npm_bundled_tar(result, item):
        ui_entry = exceptions.get((build_inputs["scope"], *key[1:]))
        if ui_entry and all(ui_entry.get(field) == build_inputs[field] for field in UI_BUILD_FIELDS):
            return ui_entry
    return None


def assess(
    report: dict[str, Any],
    scope: str = "source",
    exceptions: VulnerabilityExceptions | None = None,
    today: date | None = None,
    *,
    build_inputs: dict[str, str] | None = None,
) -> dict[str, Any]:
    today = today or datetime.now(UTC).date()
    exceptions = exceptions or {}
    digest = dependency_checksum(scope, report)
    assessment: dict[str, Any] = {"errors": [], "blocking": [], "accepted": [], "unfixed_high": [], "dependencies_sha256": digest}
    if (report.get("Metadata", {}).get("OS") or {}).get("EOSL"):
        assessment["errors"].append("Image OS has reached end of support")
    for result in report.get("Results") or []:
        if result.get("Secrets"):
            assessment["errors"].append("Secret scan found a secret")
        for item in result.get("Vulnerabilities") or []:
            severity = item.get("Severity")
            if severity not in ("HIGH", "CRITICAL"):
                continue
            finding = {**item, "Target": result.get("Target", ""), "scope": scope}
            has_fix = bool((item.get("FixedVersion") or "").strip())
            key: tuple[str, ...] = (scope, severity, item.get("VulnerabilityID", ""))
            if severity == "HIGH" and not has_fix:
                assessment["unfixed_high"].append(finding)
                key += (digest, item.get("PkgName"), item.get("InstalledVersion"))
            entry = finding_exception(exceptions, key, build_inputs, result, item)
            if (
                entry
                and date.fromisoformat(entry["accepted_on"]) <= today
                and ("expires_on" not in entry or today < date.fromisoformat(entry["expires_on"]))
                and (not has_fix or entry.get("accepted_reason"))
            ):
                assessment["accepted"].append({**finding, "exception": entry})
            else:
                assessment["blocking"].append(finding)
    return assessment


@cache
def audit_image() -> str:
    # Build only the pinned npm tool stage. Daily scans never build release sources.
    result = run(
        ["docker", "build", "--quiet", "--target", "ui-deps", "-"],
        input=(ROOT / "Dockerfile").read_text(),
        text=True,
        capture_output=True,
        timeout=300,
    )
    image = result.stdout.strip()
    if not DIGEST.fullmatch(image):
        msg = "Missing npm tool image ID"
        raise ValueError(msg)
    return image


def npm_command(source: Path | None = None) -> list[str]:
    args = ["docker", "run", "--rm", "--read-only", "--user", "node", "--tmpfs", "/cache", "-e", "npm_config_cache=/cache/npm"]
    if source is None:
        return [*args, "--network", "none", audit_image(), "npm", "--version"]
    return [
        *args,
        "--mount",
        f"type=bind,src={source.resolve()},dst=/audit,readonly",
        "--workdir",
        "/audit",
        audit_image(),
        "npm",
        "audit",
        "--json",
        "--ignore-scripts",
    ]


def tool_versions(reports: Path, cache: Path) -> None:
    version = json.loads(run([tool("trivy"), "--cache-dir", cache, "--version", "--format", "json"], capture_output=True, text=True).stdout)
    npm = run(npm_command(), capture_output=True, text=True, timeout=30).stdout.strip()
    write_json(
        reports / "tool-versions.json",
        {
            "trivy": version,
            "tools": json.loads((ROOT / "scripts/tools.json").read_text()),
            "npm": npm,
        },
    )
    if "npm@" + npm != json.loads((ROOT / "workspace_ui/management/package.json").read_text())["packageManager"]:
        msg = "Native npm audit tool differs from the pinned frontend version"
        raise ValueError(msg)


def audit_sources(source: Path, reports: Path) -> dict[str, Any]:
    audits = {}
    for directory in NPM_PROJECTS:
        result = subprocess.run(npm_command(source / directory), capture_output=True, text=True, check=False, timeout=120)
        (reports / (directory.replace("/", "-") + "-audit.log")).write_text(result.stdout + result.stderr)
        audit = json.loads(result.stdout)
        audits[directory] = audit
        write_json(reports / "npm-audit.json", audits)
        if result.returncode not in {0, 1} or not isinstance(audit, dict) or (result.returncode and not audit.get("vulnerabilities")):
            message = "npm audit failed"
            raise ValueError(message)
    return audits


def audit_packages(audit: dict[str, Any], packages: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(audit, dict) or "error" in audit or not isinstance(audit.get("vulnerabilities"), dict):
        msg = "Invalid native npm audit"
        raise ValueError(msg)
    findings = []
    for name, finding in audit["vulnerabilities"].items():
        if not isinstance(finding, dict) or finding.get("severity") not in ("info", "low", "moderate", "high", "critical"):
            msg = f"Missing npm audit severity for {name}"
            raise ValueError(msg)
        nodes = finding.get("nodes")
        if not isinstance(nodes, list) or not nodes:
            msg = f"Missing npm audit package locations for {name}"
            raise ValueError(msg)
        for node in nodes:
            if not isinstance(node, str) or not packages.get(node, {}).get("version"):
                msg = f"Unknown npm audit package location for {name}"
                raise ValueError(msg)
            findings.append(
                {
                    "VulnerabilityID": "npm:" + name,
                    "PkgName": name,
                    "InstalledVersion": packages[node]["version"],
                    "Severity": finding["severity"].upper(),
                    "FixedVersion": str(finding["fixAvailable"]) if finding.get("fixAvailable") else "",
                }
            )
    return findings


def audit_findings(source: Path, audits: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(audits, dict) or set(audits) != set(NPM_PROJECTS):
        message = "Missing native dependency audit"
        raise ValueError(message)
    results = []
    for directory, audit in audits.items():
        packages = json.loads((source / directory / "package-lock.json").read_text())["packages"]
        results.append({"Target": directory + "/package-lock.json", "Vulnerabilities": audit_packages(audit, packages)})
    return results


def finding_summary(assessment: dict[str, Any]) -> dict[str, Any]:
    errors = [
        *assessment["errors"],
        *(
            f"{item['Severity']} {item.get('VulnerabilityID', 'unknown advisory')}: "
            f"{item.get('PkgName', 'unknown package')} {item.get('InstalledVersion', '')} ({item['Target']})"
            for item in assessment["blocking"]
        ),
    ]
    return {
        "passed": not errors,
        "errors": errors,
        "blocking": len(assessment["blocking"]),
        "accepted": len(assessment["accepted"]),
        "unfixed_high": len(assessment["unfixed_high"]),
        "dependencies_sha256": assessment["dependencies_sha256"],
    }


def scan_target(
    arguments: list[Any],
    reports: Path,
    name: str,
    label: str,
    scope: str,
    exceptions: VulnerabilityExceptions,
    today: date,
    build_inputs: dict[str, str] | None,
) -> dict[str, Any]:
    assessment: dict[str, Any] = {"errors": []}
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
        assessment = assess(report, scope, exceptions, today, build_inputs=build_inputs)
        inventory(report, label)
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
    return assessment


def write_scan_summary(reports: Path, summary: dict[str, Any]) -> None:
    lines = [
        "# Security scan",
        "",
        "Result: **" + ("PASS" if summary["passed"] else "FAIL") + "**",
        "",
        "Counts are package occurrences. Unfixed HIGH includes accepted findings. Unavailable counts are unknown.",
        "",
        "| Scope | Result | Blocking | Accepted | Unfixed HIGH |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for scope, assessment in summary["scopes"].items():
        result = "PASS" if assessment["passed"] else "FAIL"
        counts = " | ".join(str(assessment.get(key, "unknown")) for key in ("blocking", "accepted", "unfixed_high"))
        lines.append(f"| `{scope}` | {result} | {counts} |")
    if summary["errors"]:
        lines.extend(["", "## Errors", "", *["- " + error for error in summary["errors"]]])
    lines.extend(["", "See scan-summary.json and the scope reports for findings, checksums, and coverage limits."])
    (reports / "summary.md").write_text("\n".join(lines) + "\n")


def scan(candidate: Path, reports: Path) -> None:
    reports.mkdir(parents=True, exist_ok=False)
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
            policy = (ROOT / VULNERABILITY_EXCEPTIONS).read_bytes()
            (reports / VULNERABILITY_EXCEPTIONS.name).write_bytes(policy)
            exceptions = parse_vulnerability_exceptions(policy)
            build_inputs = ui_build_inputs(source) if any("npm_sha256" in entry for entry in exceptions.values()) else None
            today = datetime.now(UTC).date()
            write_json(reports / "external-components.json", json.loads((source / "scripts/external/components.json").read_text()))
            assessments = {}
            for name, (label, scope) in scan_scopes(manifest).items():
                archive = "workspace-r.tar" if label == "runtime" else label
                arguments = ["fs", "--include-dev-deps", source] if label == "source" else ["image", "--input", candidate / archive]
                assessments[label] = scan_target(
                    arguments, reports, name, label, scope, exceptions, today, build_inputs if label == "build-ui.tar" else None
                )
            try:
                audits = audit_sources(source, reports)
                assessments["native-audits"] = assess({"Results": audit_findings(source, audits)}, scope="native-audits", today=today)
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                assessments["native-audits"] = {"errors": [str(error)]}
            for label, assessment in assessments.items():
                scope_summary = (
                    finding_summary(assessment) if "blocking" in assessment else {"passed": False, "errors": assessment["errors"]}
                )
                summary["scopes"][label] = scope_summary
                summary["errors"].extend(f"{label}: {error}" for error in scope_summary["errors"])
                summary["unfixed_high"].extend(assessment.get("unfixed_high", []))
                summary["accepted"].extend(assessment.get("accepted", []))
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
