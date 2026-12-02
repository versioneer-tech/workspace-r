# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

"""Report weekly updates for fixed tools outside native package manifests."""

import json
import re
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def latest_release(url: str) -> str:
    field = "version"
    if url != "https://registry.npmjs.org/npm/latest":
        match = re.match(r"https://github.com/([^/]+/[^/]+)/releases/", url)
        if match is None:
            message = "No upstream release source"
            raise ValueError(message)
        url = "https://api.github.com/repos/" + match[1] + "/releases/latest"
        field = "tag_name"
    request = urllib.request.Request(  # noqa: S310 - Both branches use fixed HTTPS hosts.
        url, headers={"User-Agent": "workspace-r-update-check"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - The upstream URL is fixed above.
        return str(json.load(response)[field]).lstrip("v")


def main() -> bool:
    results = []
    specs = json.loads((ROOT / "scripts/tools.json").read_text())
    frontend = json.loads((ROOT / "workspace_ui/management/package.json").read_text())
    specs["npm"] = {"version": frontend["packageManager"].removeprefix("npm@"), "url": "https://registry.npmjs.org/npm/latest"}
    for name, spec in specs.items():
        item = {"tool": name, "current": spec["version"]}
        try:
            item["latest"] = latest_release(spec["url"])
        except (OSError, ValueError, KeyError) as error:
            item["error"] = str(error)
        results.append(item)
    reports = ROOT / "build/tool-updates"
    reports.mkdir(parents=True, exist_ok=True)
    (reports / "updates.json").write_text(json.dumps({"checked_at": datetime.now(UTC).isoformat(), "tools": results}, indent=2) + "\n")
    lines = [
        "# Tool updates",
        "",
        "Review versions and upstream checksums before changing the tool manifest.",
        "",
        "| Tool | Current | Upstream |",
        "| --- | --- | --- |",
    ]
    lines.extend(f"| {item['tool']} | {item['current']} | {item.get('latest', 'Lookup failed; see updates.json')} |" for item in results)
    (reports / "summary.md").write_text("\n".join(lines) + "\n")
    return any("error" in item for item in results)


if __name__ == "__main__":
    raise SystemExit(main())
