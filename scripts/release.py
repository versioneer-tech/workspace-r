# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

"""Publish checked candidates and select published releases for scans."""

import argparse
import base64
import gzip
import json
import re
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


def verify_tag(repository: str, tag: str, commit: str) -> None:
    target = api(f"repos/{repository}/git/ref/tags/{tag}")["object"]
    while target["type"] == "tag":
        target = api(f"repos/{repository}/git/tags/{target['sha']}")["object"]
    if target["type"] != "commit" or target["sha"] != commit or not re.fullmatch(r"[a-f0-9]{40}", commit):
        msg = "Release tag does not match the candidate commit"
        raise ValueError(msg)


def download(repository: str, tag: str, candidate: Path) -> None:
    version_key(tag)
    info = api(f"repos/{repository}/releases/tags/{tag}")
    if info["draft"] or info["tag_name"] != tag:
        msg = "Expected the requested published release"
        raise ValueError(msg)
    candidate.mkdir(parents=True, exist_ok=False)
    for name in (
        "security-manifest.json",
        "publication.json",
        "release-checksums.txt",
        "workspace-r.tar",
        "source.tar.gz",
        *security.BUILD_IMAGES,
    ):
        security.run(["gh", "release", "download", tag, "--repo", repository, "--pattern", name, "--dir", candidate])
    checksums = {}
    for line in (candidate / "release-checksums.txt").read_text().splitlines():
        digest, name = line.split()
        if name in checksums or not security.SHA256.fullmatch(digest):
            msg = "Invalid release checksums"
            raise ValueError(msg)
        checksums[name] = digest
    for path in candidate.iterdir():
        if path.name != "release-checksums.txt" and checksums.get(path.name) != security.checksum(path):
            msg = f"Published checksum does not match: {path.name}"
            raise ValueError(msg)
    publication = json.loads((candidate / "publication.json").read_text())
    verify_tag(repository, tag, publication["commit"])
    manifest = security.verify(candidate, version=tag, commit=publication["commit"])
    if manifest.get("dirty") is not False or manifest["image_digest"] != publication["image_digest"]:
        msg = "Published candidate must be clean and match the publication record"
        raise ValueError(msg)
    digest = security.run(
        [security.tool("crane"), "digest", f"ghcr.io/{repository.lower()}@{manifest['image_digest']}"], capture_output=True, text=True
    ).stdout.strip()
    if digest != manifest["image_digest"]:
        msg = "Published image digest does not match"
        raise ValueError(msg)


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
        if "release not found" not in result.stderr.lower():
            message = "Cannot establish whether the release exists"
            raise ValueError(message)
        security.run(["gh", "release", "create", tag, "--repo", repository, "--verify-tag", "--draft", "--generate-notes"])
        result = security.run(view, capture_output=True, text=True)
    # The REST tag endpoint returns published releases only.
    info = json.loads(result.stdout)
    draft = info["isDraft"]
    check_and_upload(repository, tag, assets, info)
    return bool(draft)


def check_and_upload(repository: str, tag: str, assets: list[Path], info: dict[str, Any]) -> None:
    draft = info["isDraft"]
    existing = [asset["name"] for asset in info["assets"]]
    existing_names = set(existing)
    expected_names = {path.name for path in assets}
    if len(existing_names) != len(existing) or existing_names - expected_names:
        message = "Release has unexpected or duplicate assets"
        raise ValueError(message)
    if existing_names and "publication.json" not in existing_names:
        msg = "Existing assets have no saved candidate/report identity"
        raise ValueError(msg)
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


def registry_value(command: str, reference: str) -> str | None:
    result = subprocess.run([security.tool("crane"), command, reference], capture_output=True, text=True, check=False)
    if result.returncode == 0:
        return result.stdout.strip()
    if any(word in result.stderr for word in ("MANIFEST_UNKNOWN", "NAME_UNKNOWN")):
        return None
    msg = f"Cannot establish whether the release image exists: {reference}"
    raise ValueError(msg)


def may_promote(repository: str, tag: str, docs: list[dict[str, Any]] | None = None) -> bool:
    if "-" in tag:
        return False
    if docs is None:
        content = api(f"repos/{repository}/contents/versions.json?ref=gh-pages")
        docs = json.loads(base64.b64decode(content["content"]))
    stable = [item["tag_name"] for item in releases(repository) if not item["prerelease"]]
    stable.extend(item["version"] for item in docs)
    versions = [version_key(name) for name in stable if security.VERSION.fullmatch(name) and "-" not in name]
    image = registry_value("config", f"ghcr.io/{repository.lower()}:latest")
    if image is not None:
        label = json.loads(image)["config"]["Labels"]["version"]
        if "-" in label:
            msg = "Expected a stable version on the latest image"
            raise ValueError(msg)
        versions.append(version_key(label))
    # Equality lets a retry finish after only some destinations advanced.
    return all(version_key(tag) >= version for version in versions)


def release_assets(
    candidate: Path, reports: Path, directory: Path, manifest: dict[str, Any], candidate_id: str, reports_id: str
) -> list[Path]:
    publication = directory / "publication.json"
    security.write_json(
        publication,
        {
            "candidate_artifact_id": candidate_id,
            "reports_artifact_id": reports_id,
            "commit": manifest["commit"],
            "image_digest": manifest["image_digest"],
            "candidate_manifest_sha256": security.checksum(candidate / "security-manifest.json"),
            "scan_summary_sha256": security.checksum(reports / "scan-summary.json"),
        },
    )
    archive = directory / "scan-records.tar.gz"
    report_archive(reports, archive)
    # Bind even a partial draft to the original pair before uploading large assets.
    assets = [publication, candidate / "security-manifest.json", archive]
    assets.extend(candidate / name for name in sorted(manifest["files"]))
    assets.extend(reports / f"{name}.cdx.json" for name in security.scan_scopes(manifest))
    checksums = directory / "release-checksums.txt"
    checksums.write_text("".join(f"{security.checksum(path)}  {path.name}\n" for path in assets))
    return [*assets, checksums]


def check_image(reference: str, digest: str) -> bool:
    existing = registry_value("digest", reference)
    if existing is not None and existing != digest:
        msg = "Existing release image has another digest"
        raise ValueError(msg)
    return existing is not None


def publish(repository: str, tag: str, commit: str, candidate: Path, reports: Path, candidate_id: str, reports_id: str) -> None:
    version_key(tag)
    if not all(re.fullmatch(r"[1-9][0-9]*", value) for value in (candidate_id, reports_id)) or candidate_id == reports_id:
        msg = "Distinct saved candidate and report artifact IDs are required"
        raise ValueError(msg)
    manifest = security.verify(candidate, reports, version=tag, commit=commit)
    if manifest.get("dirty") is not False:
        msg = "Cannot publish a candidate from a dirty worktree"
        raise ValueError(msg)
    verify_tag(repository, tag, commit)
    image = f"ghcr.io/{repository.lower()}"
    reference = image + ":v" + tag
    digest = manifest["image_digest"]
    check_image(reference, digest)
    with tempfile.TemporaryDirectory(prefix="workspace-r-assets-") as directory:
        assets = release_assets(candidate, reports, Path(directory), manifest, candidate_id, reports_id)
        draft = upload_assets(repository, tag, assets)
    verify_tag(repository, tag, commit)
    if not check_image(reference, digest):
        security.run([security.tool("crane"), "push", candidate / "workspace-r.tar", reference])
    if not check_image(reference, digest):
        msg = "Registry did not preserve the checked image digest"
        raise ValueError(msg)
    latest = may_promote(repository, tag)
    verify_tag(repository, tag, commit)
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
        security.run([security.tool("crane"), "tag", image + "@" + digest, "latest"])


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
        if not args.tag or not args.commit:
            parser.error("publish requires --tag and --commit")
        publish(args.repository, args.tag, args.commit, args.candidate, args.reports, args.candidate_id, args.reports_id)


if __name__ == "__main__":
    main()
