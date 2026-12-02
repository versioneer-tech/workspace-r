# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

"""Check the shared OSS structure and immutable tool inputs."""

import json
import re
import tomllib
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/versioneer-tech/workspace-r"


def readme_checks(root: Path) -> list[str]:
    readme = (root / "README.md").read_text()
    sections = re.findall(r"^## (.+)$", readme, re.M)
    title = re.search(r"^# <img\b([^>]+)>\s+workspace-r\s*$", readme, re.M)
    attributes = dict(re.findall(r"""([\w-]+)=["']([^"']*)["']""", title[1])) if title else {}
    logo = attributes.get("src", "")
    badges = re.findall(r"^\[!\[[^]]+\]\(([^)]+)\)\]\(([^)]+)\)", readme, re.M)
    # Badge labels can describe the artifact; destinations identify their use.
    destinations = [target for source, target in badges if "/github/languages/" not in source]
    checks = {
        "README needs one title with the local 48 px logo and alt text.": len(re.findall(r"^# ", readme, re.M)) == 1
        and attributes.get("height") == "48"
        and bool(attributes.get("alt", "").strip())
        and bool(logo)
        and not Path(logo).is_absolute()
        and (root / logo).is_file(),
        "README sections must follow the common order.": sections
        in [
            ["Documentation", "Development", "Security", "License"],
            ["Documentation", "Development", "Security", "Origins", "License"],
            ["Documentation", "Development", "Security", "Thanks", "License"],
        ],
        "README must not use a configured-status badge.": "Dependabot-configured" not in readme,
        "README badges must show CI, an optional release/package, then license.": len(destinations) in {2, 3}
        and destinations[0].startswith(REPOSITORY + "/actions/workflows/")
        and destinations[-1] == "LICENSE"
        and (len(destinations) == 2 or destinations[1].startswith((REPOSITORY + "/releases", REPOSITORY + "/pkgs/"))),
    }
    for link in ["https://workspace-r.versioneer.at/", "docs/workspace-management.md", "docs/api.md", "SECURITY.md", "LICENSE"]:
        checks[f"README is missing {link}."] = f"]({link})" in readme
    return [message for message, passed in checks.items() if not passed]


def site_checks(root: Path) -> list[str]:
    site = yaml.safe_load((root / "mkdocs.yml").read_text())
    theme = site.get("theme", {})
    extensions: dict[str, Any] = {}
    for item in site.get("markdown_extensions", []):
        extensions.update({item: {}} if isinstance(item, str) else item)
    navigation = site.get("nav", [])
    extra = site.get("extra", {})
    checks = {
        "MkDocs must reject link and anchor warnings.": site.get("strict") is True
        and all(site.get("validation", {}).get("links", {}).get(key) == "warn" for key in ["anchors", "unrecognized_links"]),
        "MkDocs must use the canonical site and repository URLs.": site.get("site_url") == "https://workspace-r.versioneer.at/"
        and site.get("repo_url") == REPOSITORY,
        "MkDocs must use Material, English, and common local artwork.": theme.get("name") == "material"
        and theme.get("language") == "en"
        and all(
            theme.get(key) == value and (root / "docs" / value).is_file()
            for key, value in [("logo", "imgs/logo.png"), ("favicon", "imgs/favicon.ico")]
        ),
        "MkDocs needs white primary color and shared features.": any(
            palette.get("primary") == "white" for palette in theme.get("palette", [])
        )
        and {"content.code.copy", "search.suggest", "toc.follow"} <= set(theme.get("features", [])),
        "MkDocs needs search, mike, fences, admonitions, and heading links.": {"search", "mike"} <= set(site.get("plugins", []))
        and {"admonition", "pymdownx.superfences"} <= extensions.keys()
        and extensions.get("toc", {}).get("permalink") is True,
        "MkDocs navigation must follow the common order.": [next(iter(item)) for item in navigation]
        == ["Home", "How-to guides", "Reference guides", "Security"],
        "Architecture must be under Reference guides.": any("Architecture" in item for item in navigation[2].get("Reference guides", [])),
        "MkDocs needs the repository Security link.": navigation[-1].get("Security") == REPOSITORY + "/blob/main/SECURITY.md",
        "MkDocs needs the version selector and common footer.": extra.get("version", {}).get("provider") == "mike"
        and {REPOSITORY, "https://versioneer.at/"} <= {item.get("link") for item in extra.get("social", [])},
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


def pin_checks(root: Path, hooks: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for path in (root / ".github").rglob("*"):
        if path.suffix not in {".yml", ".yaml"}:
            continue
        errors.extend(
            f"{path.relative_to(root)}: Action needs a full commit pin."
            for reference in re.findall(r"\buses:\s*[\"']?([^\s\"']+)", path.read_text())
            if not reference.startswith("./") and not re.fullmatch(r"[^@]+@[0-9a-f]{40}", reference)
        )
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
    errors = readme_checks(ROOT) + site_checks(ROOT) + tool_checks(ROOT)
    if errors:
        raise SystemExit("\n".join(errors))
    print("OSS style checks pass.")
