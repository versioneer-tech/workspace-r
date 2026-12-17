# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import json
import subprocess
from pathlib import Path

import pytest

from scripts import release, security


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
    asset = tmp_path / "publication.json"
    asset.write_bytes(b"checked identity")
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
        (True, ["checksums.txt"], "identity"),
        (True, ["publication.json"], "differs"),
        (False, ["checksums.txt", "publication.json"], "differs"),
        (False, ["publication.json"], "missing"),
        (True, ["unexpected.txt"], "unexpected"),
        (True, ["workspace-r.tar", "workspace-r.tar"], "duplicate"),
    ],
)
def test_release_asset_checks_finish_before_uploads(monkeypatch, tmp_path, draft, existing, error):
    asset = tmp_path / "publication.json"
    asset.write_bytes(b"checked identity")
    checksums = tmp_path / "checksums.txt"
    checksums.write_bytes(b"checked sums")
    info = {"isDraft": draft, "assets": [{"name": name} for name in existing]}

    def run(arguments, **kwargs: object) -> subprocess.CompletedProcess[str]:
        if arguments[2] == "view":
            return subprocess.CompletedProcess(arguments, 0, json.dumps(info), "")
        if arguments[2] == "download":
            name = arguments[arguments.index("--pattern") + 1]
            (Path(arguments[-1]) / name).write_bytes(b"different identity" if name == asset.name else checksums.read_bytes())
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


def test_report_archive_is_stable_for_publication_retries(tmp_path):
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "scan.json").write_text('{"passed": true}')
    first, second = tmp_path / "first.tar.gz", tmp_path / "second.tar.gz"
    release.report_archive(reports, first)
    release.report_archive(reports, second)
    assert first.read_bytes() == second.read_bytes()


def test_dirty_candidate_cannot_be_published(monkeypatch, tmp_path):
    monkeypatch.setattr(security, "verify", lambda *_args, **_kwargs: {"dirty": True})
    with pytest.raises(ValueError, match="dirty worktree"):
        release.publish("example/workspace-r", "1.0.0", "a" * 40, tmp_path, tmp_path, "1", "2")


@pytest.mark.parametrize("newer", ["release", "docs", "image", "none"])
def test_stable_alias_uses_the_newest_version_across_destinations(monkeypatch, newer):
    def version(destination: str) -> str:
        return "1.10.0" if newer == destination else "1.9.9"

    monkeypatch.setattr(release, "releases", lambda _: [{"tag_name": version("release"), "prerelease": False}])
    image = {"config": {"Labels": {"version": version("image")}}}
    monkeypatch.setattr(release, "registry_value", lambda *_args: json.dumps(image))
    assert release.may_promote("test/project", "1.9.9", [{"version": version("docs")}]) is (newer == "none")


@pytest.mark.parametrize("cause", ["success", "dirty", "commit", "tag", "image", "checksum"])
def test_daily_download_checks_published_identity(tmp_path, monkeypatch, cause):
    commit, digest = "a" * 40, "sha256:" + "b" * 64
    tag = "1.0.0"
    assets = tmp_path / "release"
    assets.mkdir()
    files = ("workspace-r.tar", "source.tar.gz", *security.BUILD_IMAGES)
    for name in files:
        (assets / name).write_bytes(b"saved artifact")
    manifest = {
        "version": tag,
        "dirty": cause == "dirty",
        "commit": "f" * 40 if cause == "commit" else commit,
        "image_digest": digest,
        "build_images": dict.fromkeys(security.BUILD_IMAGES, digest),
        "files": {name: security.checksum(assets / name) for name in files},
    }
    security.write_json(assets / "security-manifest.json", manifest)
    security.write_json(assets / "publication.json", {"commit": commit, "image_digest": "other" if cause == "image" else digest})
    sums = "".join(f"{security.checksum(path)}  {path.name}\n" for path in assets.iterdir())
    (assets / "release-checksums.txt").write_text(sums if cause != "checksum" else "")

    def api(path) -> dict:
        if "/releases/" in path:
            return {"draft": False, "tag_name": tag}
        return {"object": {"type": "commit", "sha": "c" * 40 if cause == "tag" else commit}}

    def run(args, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if args[0] == "gh":
            name = args[args.index("--pattern") + 1]
            (args[-1] / name).write_bytes((assets / name).read_bytes())
        else:
            assert args[1] == "digest"
        return subprocess.CompletedProcess(args, 0, digest)

    monkeypatch.setattr(release, "api", api)
    monkeypatch.setattr(security, "run", run)
    if cause == "success":
        release.download("test/project", tag, tmp_path / "candidate")
    else:
        with pytest.raises(ValueError, match=r"identity|published|Published|Release tag"):
            release.download("test/project", tag, tmp_path / "candidate")


@pytest.mark.parametrize("change", ["retry", "new-pair", "moved-tag", "conflict"])
def test_publication_retry_checks_pair_tag_and_image_before_finalizing(tmp_path, monkeypatch, change):
    commit, digest = "a" * 40, "sha256:" + "b" * 64
    manifest = {"commit": commit, "dirty": False, "image_digest": digest, "files": {}, "build_images": {}}
    security.write_json(tmp_path / "security-manifest.json", manifest)
    reports = tmp_path / "reports"
    security.write_json(reports / "scan-summary.json", {"passed": True})
    for key in ("image", "source"):
        security.write_json(reports / f"{key}.cdx.json", {"components": []})
    monkeypatch.setattr(security, "verify", lambda *_args, **_kwargs: manifest)
    monkeypatch.setattr(release, "registry_value", lambda *_args: "other" if change == "conflict" else digest)
    calls = []

    def api(_path) -> dict:
        moved = change == "moved-tag" and "upload" in calls
        return {"object": {"type": "commit", "sha": "f" * 40 if moved else commit}}

    def run(args, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        assert args[0] == "gh" and args[1] == "release"
        calls.append(args[2])
        if args[2] == "view":
            return subprocess.CompletedProcess(args, 0, json.dumps({"isDraft": True, "assets": [{"name": "publication.json"}]}))
        if args[2] == "download":
            (Path(args[-1]) / "publication.json").write_bytes(original)
        if args[2] == "edit":
            assert "--latest=false" in args and "--prerelease=true" in args
        return subprocess.CompletedProcess(args, 0)

    original = release.release_assets(tmp_path, reports, tmp_path, manifest, "1", "2")[0].read_bytes()
    assert json.loads(original)["reports_artifact_id"] == "2"
    monkeypatch.setattr(release, "api", api)
    monkeypatch.setattr(subprocess, "run", run)
    args = ("test/project", "1.0.0-rc.1", commit, tmp_path, reports, "1", "3" if change == "new-pair" else "2")
    if change == "retry":
        release.publish(*args)
        assert calls[-1] == "edit"
    else:
        with pytest.raises(ValueError, match=r"differs|tag does not match|another digest"):
            release.publish(*args)
        assert "edit" not in calls
        assert ("upload" in calls) is (change == "moved-tag")
