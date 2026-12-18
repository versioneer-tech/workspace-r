# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .models import ExportHTTP, ExportS3, ExportSource, S3Export, validate_export_name

AWS_EXPORT_CONFIG_PATH = "/workspaces/datalab-exports.config"


def aws_export_config_name(username: str) -> str:
    name = re.sub(r"[^a-zA-Z0-9._@-]+", "-", username) or "user"
    return f"{name}.exports.awsconfig"


def aws_export_config(issuer: str, client_id: str) -> str:
    settings = {"issuer": issuer, "clientId": client_id}
    source = Path(__file__).with_name("export_credentials.py").read_text(encoding="utf-8")
    source = source.replace("settings: dict[str, Any] = {}", f"settings: dict[str, Any] = {settings!r}", 1)
    # AWS treats the indented lines as one argument. Restore the source line breaks before execution.
    lines = ["exec('\\n'.join((", *(json.dumps(line) + "," for line in source.split("\n")), ")))"]
    command = "\n    ".join(lines).replace("\\", "\\\\").replace('"', '\\"')
    return (
        "# Use the AWS CLI command for your export to supply its endpoint, region, and signing ID.\n"
        "[profile datalab-exports]\n"
        "region = not.set\n"
        "endpoint_url = https://datalab.not.set.invalid\n"
        "s3 =\n"
        "    addressing_style = path\n"
        f'credential_process = python3 -I -c "{command}"\n'
    )


def http_url(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
        return None
    value = value.strip()
    if " " in value:
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username and not parsed.password:
            return value
    except ValueError:
        pass
    return None


def export_inventory(
    spec: dict[str, Any],
    status: dict[str, Any],
    workspace: str,
    *,
    management: bool = False,
    allowed_private_exports: set[str] | None = None,
) -> list[S3Export]:
    settings = spec.get("s3")
    declared_exports = settings.get("exports") if isinstance(settings, dict) else None
    declarations = declared_exports if isinstance(declared_exports, dict) else {}
    published = status.get("exports")
    entries = published if isinstance(published, list) else []
    result: dict[str, S3Export] = {}
    for raw in entries:
        if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or type(raw.get("public")) is not bool:
            continue
        name = raw["name"]
        try:
            validate_export_name(name)
        except ValueError:
            continue
        declared = declarations.get(name)
        current = isinstance(declared, dict) and declared.get("public", False) is raw["public"]
        if allowed_private_exports is not None and (not current or raw["public"] or name not in allowed_private_exports):
            continue
        entry = S3Export(name=name, public=raw["public"], ready=current and raw.get("ready") is True)
        entry.state = "removing" if name not in declarations else "ready" if entry.ready else "preparing"
        http = raw.get("http")
        if current and isinstance(http, dict):
            entry.http = ExportHTTP(
                ready=http.get("ready") is True,
                share_url=http_url(http.get("shareUrl")),
                catalog_url=http_url(http.get("catalogUrl")),
            )
        s3 = raw.get("s3")
        if current and isinstance(s3, dict):
            endpoint = http_url(s3.get("endpointUrl"))
            signing_id = s3.get("signingId")
            entry.s3 = ExportS3(
                ready=s3.get("ready") is True
                and endpoint is not None
                and s3.get("bucket") == name
                and (entry.public or signing_id == f"{workspace}.s3.{name}"),
                endpoint_url=endpoint,
                bucket=name,
                region=s3.get("region") if isinstance(s3.get("region"), str) else None,
                signing_id=None if entry.public else signing_id if isinstance(signing_id, str) else None,
            )
        result.setdefault(name, entry)
    if management and allowed_private_exports is None:
        for name, declaration in declarations.items():
            try:
                validate_export_name(name)
                source = ExportSource.model_validate(declaration.get("source"))
            except (ValueError, AttributeError):
                continue
            entry = result.setdefault(name, S3Export(name=name))
            entry.source = source
            entry.public = declaration.get("public", False) is True
            catalog_name = declaration.get("catalogName", "")
            entry.catalog_name = catalog_name if isinstance(catalog_name, str) else None
    return sorted(result.values(), key=lambda entry: entry.name)
