# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

"""Check documentation inputs, locked dependencies, and immutable references."""

import json
import re
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/versioneer-tech/workspace-r"


def site_checks(root: Path) -> list[str]:
    site = yaml.safe_load((root / "mkdocs.yml").read_text())
    theme = site.get("theme", {})
    checks = {
        "MkDocs must reject link and anchor warnings.": site.get("strict") is True
        and all(site.get("validation", {}).get("links", {}).get(key) == "warn" for key in ["not_found", "anchors", "unrecognized_links"]),
        "MkDocs must use the canonical site and repository URLs.": site.get("site_url") == "https://workspace-r.versioneer.at/"
        and site.get("repo_url") == REPOSITORY,
        "MkDocs artwork must exist.": all(theme.get(key) and (root / "docs" / theme[key]).is_file() for key in ["logo", "favicon"]),
    }
    return [message for message, passed in checks.items() if not passed]


def tool_checks(root: Path) -> list[str]:
    errors = []
    project = tomllib.loads((root / "pyproject.toml").read_text())
    groups = {"docs", "tools", "test"}
    defaults = set(project.get("tool", {}).get("uv", {}).get("default-groups", []))
    if not groups <= project.get("dependency-groups", {}).keys() or defaults != groups:
        errors.append("uv needs default docs, tools, and test groups.")
    if project.get("tool", {}).get("uv", {}).get("package") is False or not (root / "uv.lock").is_file():
        errors.append("Keep application packaging and the committed uv lock.")
    hooks = yaml.safe_load((root / ".pre-commit-config.yaml").read_text())
    if hooks.get("default_install_hook_types") != ["pre-commit"]:
        errors.append("Install only the used hook stage.")
    errors.extend(
        "External hooks need full commit pins."
        for repo in hooks["repos"]
        if repo["repo"] != "local" and not re.fullmatch(r"[0-9a-f]{40}", str(repo.get("rev", "")))
    )
    if "commitizen" in ((root / "pyproject.toml").read_text() + (root / ".pre-commit-config.yaml").read_text()).lower():
        errors.append("Commitizen is outside the common tooling.")
    return errors + pin_checks(root, hooks)


def action_references(value: object) -> Iterator[str]:
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "uses":
                yield str(child)
            else:
                yield from action_references(child)
    elif isinstance(value, list):
        for child in value:
            yield from action_references(child)


def action_pin_errors(root: Path) -> list[str]:
    errors = []
    for directory in ("workflows", "actions"):
        for path in sorted((root / ".github" / directory).rglob("*")):
            if not path.is_file() or path.suffix not in {".yml", ".yaml"}:
                continue
            for reference in action_references(yaml.safe_load(path.read_text())):
                if reference.startswith("./"):
                    continue
                if reference.startswith("docker://"):
                    if not re.fullmatch(r"docker://[^@\s]+@sha256:[0-9a-f]{64}", reference):
                        errors.append(f"{path.relative_to(root)}: Docker Action needs an image digest.")
                elif not re.fullmatch(r"[^@\s]+@[0-9a-f]{40}", reference):
                    errors.append(f"{path.relative_to(root)}: Action needs a full commit pin.")
    return errors


def pin_checks(root: Path, hooks: dict[str, Any]) -> list[str]:
    errors = action_pin_errors(root)
    dockerfile = (root / "Dockerfile").read_text()
    stages = set(re.findall(r"^FROM \S+ AS (\S+)", dockerfile, re.M))
    images = re.findall(r"^FROM (\S+)|^COPY --from=([^\s/]+/\S+)", dockerfile, re.M)
    images += [
        (hook["entry"].split()[0], "") for repo in hooks["repos"] for hook in repo["hooks"] if hook.get("entry", "").startswith("ghcr.io/")
    ]
    for pair in images:
        image = next(value for value in pair if value)
        if image not in stages | {"scratch"} and not re.search(r"@sha256:[0-9a-f]{64}$", image):
            errors.append(f"Image needs a digest: {image}")
    for name, spec in json.loads((root / "scripts/tools.json").read_text()).items():
        if not re.fullmatch(r"[0-9a-f]{64}", spec.get("sha256", "")):
            errors.append(f"{name} needs a fixed download checksum.")
    return errors


if __name__ == "__main__":
    errors = site_checks(ROOT) + tool_checks(ROOT)
    if errors:
        raise SystemExit("\n".join(errors))
    print("Documentation and dependency checks pass.")
