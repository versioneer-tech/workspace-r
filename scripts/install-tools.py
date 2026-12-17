# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

"""Install tools from archives with fixed checksums."""

import argparse
import hashlib
import json
import platform
import re
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from typing import Any


def install(name: str, spec: dict[str, Any], destination: Path) -> None:
    expected = spec.get("sha256")
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
        message = f"{name}: missing fixed SHA-256"
        raise ValueError(message)
    with tempfile.TemporaryDirectory(prefix="workspace-r-tool-") as temporary:
        archive = Path(temporary) / "download"
        with urllib.request.urlopen(spec["url"], timeout=60) as response, archive.open("wb") as output:  # noqa: S310
            shutil.copyfileobj(response, output)
        with archive.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != expected:
            message = f"{name}: download checksum does not match"
            raise ValueError(message)
        with tarfile.open(archive) as bundle:
            member = bundle.getmember(spec["member"])
            if not member.isfile():
                message = f"{name}: archive member is not a file"
                raise ValueError(message)
            source = bundle.extractfile(member)
            if source is None:
                message = f"{name}: archive member is missing"
                raise ValueError(message)
            with source:
                data = source.read()
        destination.mkdir(parents=True, exist_ok=True)
        target = destination / name
        target.write_bytes(data)
        target.chmod(0o755)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tools", nargs="+")
    parser.add_argument("--directory", type=Path, default=Path("build/tools"))
    args = parser.parse_args()
    if (platform.system(), platform.machine()) != ("Linux", "x86_64"):
        parser.error("The fixed tool archives support Linux AMD64 only.")
    specs = json.loads(Path(__file__).with_name("tools.json").read_text())
    for name in args.tools:
        install(name, specs[name], args.directory)


if __name__ == "__main__":
    main()
