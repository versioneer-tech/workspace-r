# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

"""Check local Markdown links, images, and section anchors."""

import subprocess
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

import markdown

ROOT = Path(__file__).resolve().parents[1]
SOURCE_URL = "https://github.com/versioneer-tech/workspace-r/blob/main/"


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


def check_links(root: Path) -> list[str]:
    names = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=root).decode().split("\0")
    paths = {root / name for name in names if name.endswith(".md") and not name.startswith((".codex/", "build/"))}
    documents = {path.resolve(): Links(path.read_text()) for path in paths if path.is_file()}
    errors = []
    for path, document in documents.items():
        for link in document.links:
            target = urlsplit(link)
            if link.startswith(SOURCE_URL):
                resolved = (root / unquote(urlsplit(link.removeprefix(SOURCE_URL)).path)).resolve()
            elif target.scheme or target.netloc:
                continue
            else:
                resolved = (path.parent / unquote(target.path)).resolve() if target.path else path
            if not resolved.exists():
                errors.append(f"{path.relative_to(root)}: missing {link}")
            elif target.fragment and resolved in documents and unquote(target.fragment) not in documents[resolved].anchors:
                errors.append(f"{path.relative_to(root)}: missing anchor {link}")
    return errors


if __name__ == "__main__":
    if errors := check_links(ROOT):
        raise SystemExit("\n".join(errors))
    print("Documentation links and anchors pass.")
