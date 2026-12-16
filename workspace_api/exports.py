# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

from typing import Any
from urllib.parse import urlsplit

from .models import ExportHTTP, ExportS3, ExportSource, S3Export, validate_export_name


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


def export_inventory(spec: dict[str, Any], status: dict[str, Any], workspace: str, *, management: bool = False) -> list[S3Export]:
    settings = spec.get("s3")
    declarations = settings.get("exports") or {} if isinstance(settings, dict) else {}
    if not isinstance(declarations, dict):
        declarations = {}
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
    if management:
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
