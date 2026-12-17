# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

"""Publish checked candidates and select published releases for scans."""

import argparse
import gzip
import json
import subprocess
import tarfile
import tempfile
from pathlib import Path
from typing import Any

from scripts import security


def api(path: str) -> Any:
    return json.loads(security.run(["gh", "api", path], capture_output=True, text=True).stdout)


def releases(repository: str) -> list[dict[str, Any]]:
    pages = json.loads(
        security.run(["gh", "api", "--paginate", "--slurp", f"repos/{repository}/releases"], capture_output=True, text=True).stdout
    )
    return [item for page in pages for item in page if not item["draft"]]


def version_key(tag: str) -> tuple[int, int, int, int, int]:
    match = security.VERSION.fullmatch(tag)
    if match is None:
        message = "Invalid release tag"
        raise ValueError(message)
    major, minor, patch, stage, number = match.groups()
    return int(major), int(minor), int(patch), {"alpha": 0, "beta": 1, "rc": 2, None: 3}[stage], int(number or 0)


def select_releases(items: list[dict[str, Any]], tags: str = "") -> list[str]:
    published = {item["tag_name"]: item for item in items if not item["draft"] and security.VERSION.fullmatch(item["tag_name"])}
    if tags.strip():
        requested = [tag.strip() for tag in tags.split(",")]
        if any(tag not in published for tag in requested):
            message = "Every requested tag must identify a published release"
            raise ValueError(message)
        return sorted(set(requested), key=version_key)
    stable = [tag for tag, item in published.items() if not item["prerelease"] and "-" not in tag]
    latest = max(stable, key=version_key) if stable else None
    candidates = [tag for tag in published if "-rc." in tag and (latest is None or version_key(tag)[:3] > version_key(latest)[:3])]
    selected = ([latest] if latest else []) + ([max(candidates, key=version_key)] if candidates else [])
    if not selected:
        message = "No supported published release selected: scheduled scans require a stable release or release candidate"
        raise ValueError(message)
    return selected


def download(repository: str, tag: str, candidate: Path) -> None:
    version_key(tag)
    info = api(f"repos/{repository}/releases/tags/{tag}")
    if info["draft"]:
        message = "Cannot scan a draft release"
        raise ValueError(message)
    candidate.mkdir(parents=True, exist_ok=False)
    for name in ("security-manifest.json", "workspace-r.tar", "source.tar.gz", *security.BUILD_IMAGES):
        security.run(["gh", "release", "download", tag, "--repo", repository, "--pattern", name, "--dir", candidate])
    manifest = security.verify(candidate, version=tag)
    digest = security.run(
        [security.tool("crane"), "digest", f"ghcr.io/{repository.lower()}@{manifest['image_digest']}"], capture_output=True, text=True
    ).stdout.strip()
    if digest != manifest["image_digest"]:
        message = "Published image digest does not match"
        raise ValueError(message)


def report_archive(reports: Path, target: Path) -> None:
    # Fixed headers let a retry compare the same report bytes.
    with (
        target.open("wb") as output,
        gzip.GzipFile(fileobj=output, mode="wb", mtime=0, filename="") as compressed,
        tarfile.open(fileobj=compressed, mode="w") as bundle,
    ):
        for path in sorted(reports.iterdir()):
            if path.is_file():
                info = tarfile.TarInfo("scan-records/" + path.name)
                info.size = path.stat().st_size
                with path.open("rb") as source:
                    bundle.addfile(info, source)


def upload_assets(repository: str, tag: str, assets: list[Path]) -> bool:
    view = ["gh", "release", "view", tag, "--repo", repository, "--json", "isDraft,assets"]
    result = subprocess.run(view, capture_output=True, text=True, check=False)
    if result.returncode:
        if "release not found" not in result.stderr.lower() and "HTTP 404" not in result.stderr:
            message = "Cannot establish whether the release exists"
            raise ValueError(message)
        security.run(["gh", "release", "create", tag, "--repo", repository, "--verify-tag", "--draft", "--generate-notes"])
        result = security.run(view, capture_output=True, text=True)
    # The REST tag endpoint returns published releases only.
    info = json.loads(result.stdout)
    draft = info["isDraft"]
    existing = [asset["name"] for asset in info["assets"]]
    existing_names = set(existing)
    expected_names = {path.name for path in assets}
    if len(existing_names) != len(existing) or existing_names - expected_names:
        message = "Release has unexpected or duplicate assets"
        raise ValueError(message)
    if not draft and existing_names != expected_names:
        message = "Published release is missing a checked asset"
        raise ValueError(message)

    # Check all existing files before making any changes to the draft.
    with tempfile.TemporaryDirectory(prefix="workspace-r-release-") as temporary:
        for path in assets:
            if path.name in existing_names:
                security.run(["gh", "release", "download", tag, "--repo", repository, "--pattern", path.name, "--dir", temporary])
                if security.checksum(Path(temporary) / path.name) != security.checksum(path):
                    message = "Existing release asset differs: " + path.name
                    raise ValueError(message)
        for path in assets:
            if path.name not in existing_names:
                security.run(["gh", "release", "upload", tag, "--repo", repository, path])
    return draft


def publish(repository: str, tag: str, commit: str, candidate: Path, reports: Path, candidate_id: str, reports_id: str) -> None:
    version_key(tag)
    manifest = security.verify(candidate, reports, version=tag, commit=commit)
    if manifest["dirty"]:
        message = "Cannot publish a candidate from a dirty worktree"
        raise ValueError(message)
    image = f"ghcr.io/{repository.lower()}"
    reference = image + ":v" + tag
    existing = subprocess.run([security.tool("crane"), "digest", reference], capture_output=True, text=True, check=False)
    if existing.returncode == 0 and existing.stdout.strip() != manifest["image_digest"]:
        message = "Existing release image has another digest"
        raise ValueError(message)
    if existing.returncode:
        if not any(word in existing.stderr for word in ("MANIFEST_UNKNOWN", "NAME_UNKNOWN")):
            message = "Cannot establish whether the release image exists"
            raise ValueError(message)
        security.run([security.tool("crane"), "push", candidate / "workspace-r.tar", reference])
    actual = security.run([security.tool("crane"), "digest", reference], capture_output=True, text=True).stdout.strip()
    if actual != manifest["image_digest"]:
        message = "Registry did not preserve the checked image digest"
        raise ValueError(message)
    security.write_json(
        candidate / "publication.json",
        {"candidate_artifact_id": candidate_id, "reports_artifact_id": reports_id, "commit": commit, "image_digest": actual},
    )
    report_archive(reports, candidate / "scan-records.tar.gz")
    for path in reports.glob("*.cdx.json"):
        (candidate / path.name).write_bytes(path.read_bytes())
    assets = sorted(path for path in candidate.iterdir() if path.is_file() and path.name != "release-checksums.txt")
    checksums = candidate / "release-checksums.txt"
    checksums.write_text("".join(f"{security.checksum(path)}  {path.name}\n" for path in assets))
    assets.append(checksums)
    draft = upload_assets(repository, tag, assets)
    stable = [
        item["tag_name"]
        for item in releases(repository)
        if not item["prerelease"] and security.VERSION.fullmatch(item["tag_name"]) and "-" not in item["tag_name"]
    ]
    latest = "-" not in tag and (not stable or version_key(tag) >= max(map(version_key, stable)))
    if draft:
        security.run(
            [
                "gh",
                "release",
                "edit",
                tag,
                "--repo",
                repository,
                "--draft=false",
                "--latest=" + str(latest).lower(),
                "--prerelease=" + str("-" in tag).lower(),
            ]
        )
    if latest:
        security.run([security.tool("crane"), "tag", image + "@" + actual, "latest"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("select", "download", "publish"))
    parser.add_argument("--repository", required=True)
    parser.add_argument("--commit")
    parser.add_argument("--tag")
    parser.add_argument("--tags", default="", help="Comma-separated published release tags")
    parser.add_argument("--candidate", type=Path, default=Path("build/candidate"))
    parser.add_argument("--reports", type=Path, default=Path("build/security"))
    parser.add_argument("--candidate-id", default="")
    parser.add_argument("--reports-id", default="")
    args = parser.parse_args()
    if args.command == "select":
        print(json.dumps({"include": [{"tag": tag} for tag in select_releases(releases(args.repository), args.tags)]}))
    elif args.command == "download":
        try:
            download(args.repository, args.tag, args.candidate)
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            security.write_json(args.reports / "scan-summary.json", {"passed": False, "errors": [str(error)]})
            raise
    else:
        publish(args.repository, args.tag, args.commit, args.candidate, args.reports, args.candidate_id, args.reports_id)


if __name__ == "__main__":
    main()
