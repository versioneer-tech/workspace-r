# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

"""Check local Markdown links, images, and section anchors."""

import subprocess
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import SplitResult, unquote, urlsplit

import markdown

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "versioneer-tech/workspace-r"
SOURCE_URL = f"https://github.com/{REPOSITORY}/blob/main/"
SOURCE_URLS = (SOURCE_URL, f"https://github.com/{REPOSITORY}/tree/main/", f"https://raw.githubusercontent.com/{REPOSITORY}/main/")


class Links(HTMLParser):
    def __init__(self, content: str) -> None:
        super().__init__()
        self.links: list[str] = []
        self.anchors: set[str] = set()
        self.feed(markdown.markdown(content, extensions=["toc", "tables", "pymdownx.superfences"]))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if anchor := values.get("id"):
            self.anchors.add(anchor)
        if tag in {"a", "img"} and (target := values.get("href" if tag == "a" else "src")):
            self.links.append(target)


def resolve_link(root: Path, source: Path, link: str, target: SplitResult) -> Path | None:
    for prefix in SOURCE_URLS:
        if link.startswith(prefix):
            return (root / unquote(target.path.removeprefix(urlsplit(prefix).path))).resolve()
    if target.scheme or target.netloc:
        return None
    return (source.parent / unquote(target.path)).resolve() if target.path else source


def check_links(root: Path) -> list[str]:
    root = root.resolve()
    names = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=root).decode().split("\0")
    paths = sorted({root / name for name in names if name.endswith(".md") and not name.startswith((".codex/", "build/"))})
    documents = {}
    errors = []
    for path in paths:
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            errors.append(f"{path.relative_to(root)}: Markdown file leaves the repository")
        elif resolved.is_file():
            documents[resolved] = Links(resolved.read_text())

    for path, document in documents.items():
        for link in document.links:
            target = urlsplit(link)
            destination = resolve_link(root, path, link, target)
            if destination is None:
                continue
            if not destination.is_relative_to(root):
                errors.append(f"{path.relative_to(root)}: link leaves the repository: {link}")
            elif not destination.exists():
                errors.append(f"{path.relative_to(root)}: missing {link}")
            elif target.fragment and destination in documents and unquote(target.fragment) not in documents[destination].anchors:
                errors.append(f"{path.relative_to(root)}: missing anchor {link}")
    return errors


if __name__ == "__main__":
    if errors := check_links(ROOT):
        raise SystemExit("\n".join(errors))
    print("Documentation links and anchors pass.")
