# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

"""Report changes to the tags of pinned build and hook images."""

import json
import re
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def image_references(source: Path) -> list[str]:
    dockerfile = (source / "Dockerfile").read_text()
    references = set(re.findall(r"(?:^FROM |^COPY --from=)(\S+@sha256:[0-9a-f]{64})", dockerfile, re.M))
    hooks = yaml.safe_load((source / ".pre-commit-config.yaml").read_text())
    references.update(hook["entry"].split()[0] for repo in hooks["repos"] for hook in repo["hooks"] if "@sha256:" in hook.get("entry", ""))
    if not references:
        message = "No pinned build or hook images found"
        raise ValueError(message)
    return sorted(references)


def current_digest(source: Path, tag: str, config: str) -> str:
    result = subprocess.run(
        [source / "build/tools/crane", "digest", tag],
        env={"DOCKER_CONFIG": config},
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    current = result.stdout.strip()
    if not DIGEST.fullmatch(current):
        message = "Registry returned an invalid image digest"
        raise ValueError(message)
    return current


def report_updates(source: Path, reports: Path) -> bool:
    reports.mkdir(parents=True, exist_ok=True)
    results = []
    # Public lookups must not use a developer's registry credentials.
    with tempfile.TemporaryDirectory(prefix="workspace-r-registry-") as temporary:
        for reference in image_references(source):
            tag, pinned = reference.rsplit("@", 1)
            item = {"image": tag, "pinned": pinned}
            try:
                current = current_digest(source, tag, temporary)
                item.update(current=current, changed=str(current != pinned).lower())
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                item["error"] = str(error)
            results.append(item)
    (reports / "updates.json").write_text(json.dumps({"checked_at": datetime.now(UTC).isoformat(), "images": results}, indent=2) + "\n")
    lines = [
        "# Image digest updates",
        "",
        "Review separate digest pull requests together. A changed digest does not approve an image or change an exception.",
        "",
        "| Image | Pinned digest | Current digest | Changed |",
        "| --- | --- | --- | --- |",
    ]
    lines.extend(
        f"| {item['image']} | {item['pinned']} | {item.get('current', 'Lookup failed; see updates.json')} | "
        f"{item.get('changed', 'unknown')} |"
        for item in results
    )
    (reports / "summary.md").write_text("\n".join(lines) + "\n")
    return any("error" in item for item in results)


if __name__ == "__main__":
    raise SystemExit(report_updates(ROOT, ROOT / "build/image-updates"))
