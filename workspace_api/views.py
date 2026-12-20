# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import base64
import hashlib
import json
import logging
import re
import uuid
from collections.abc import Mapping, Sequence
from contextlib import suppress
from datetime import UTC, datetime
from http import HTTPStatus
from importlib.metadata import version as package_version
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import kubernetes.client
import kubernetes.client.rest
import requests
from authlib.jose import JoseError, JsonWebToken
from fastapi import HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from kubernetes import client as k8s_client
from kubernetes import config as k8s_config
from kubernetes.client.rest import ApiException
from kubernetes.dynamic import DynamicClient
from kubernetes.dynamic.exceptions import ResourceNotFoundError
from pydantic import ValidationError
from slugify import slugify

from workspace_api import app, config, templates

from .exports import AWS_EXPORT_CONFIG_PATH, aws_export_config, aws_export_config_name, export_inventory
from .exports import http_url as _http_url
from .models import (
    EXPORT_NAME_PATTERN,
    RESOURCE_NAME_PATTERN,
    Bucket,
    BucketAccessRequest,
    BucketLifecycleRule,
    BucketLifecycleRuleMode,
    BucketPermission,
    Connection,
    ConnectionSecretRef,
    CredentialReference,
    Credentials,
    DataBrowser,
    Datalab,
    Endpoint,
    ExportCreate,
    ExportRemoval,
    Membership,
    MembershipRole,
    OAuth2Connection,
    S3Export,
    Storage,
    Store,
    StoreType,
    UserContext,
    UserPermission,
    VCluster,
    VClusterGroup,
    VClusterGroupCreate,
    Volume,
    VolumeBinding,
    VolumeCreate,
    Workspace,
    WorkspaceCreate,
    WorkspaceEdit,
    WorkspaceListItem,
    WorkspaceProviderOptions,
    WorkspaceProviderSelection,
    WorkspaceStatus,
    validate_resource_name,
)
from .volumes import OBJECT_API, REMOVALS_ANNOTATION, VolumeInventory, VolumeRemoval, field, removals

logger = logging.getLogger(__name__)


def _with_prefix(name: str) -> str:
    p = (config.PREFIX_FOR_NAME or "").strip()
    p = p.rstrip("-")
    return f"{p}-{name}" if p else name


def _workspace_name_pattern() -> str:
    p = (config.PREFIX_FOR_NAME or "").strip().rstrip("-")
    if p:
        return rf"^{re.escape(p)}-[a-z0-9]([-a-z0-9]*[a-z0-9])?$"
    return r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$"


def _iso(ts: datetime | None) -> str | None:
    if ts is None:
        return None
    return ts.isoformat() if isinstance(ts, datetime) else str(ts)


def _to_datetime(ts: Any) -> datetime | None:
    if ts is None:
        return None
    if isinstance(ts, datetime):
        return ts
    s = str(ts).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.fromisoformat(s)


WORKSPACE_NAME_PATTERN = _workspace_name_pattern()
workspace_path_type = Path(..., pattern=WORKSPACE_NAME_PATTERN)

API_STORAGE = "versioneer.at/v1"
API_DATALAB = "versioneer.at/v1"
API_ENVIRONMENT = "apiextensions.crossplane.io/v1beta1"
API_COMPOSITION = "apiextensions.crossplane.io/v1"
KIND_ENVIRONMENT = "EnvironmentConfig"
KIND_COMPOSITION = "Composition"
KIND_STORAGE = "Storage"
KIND_DATALAB = "Datalab"
CRD_STORAGE = "storages.versioneer.at"
CRD_DATALAB = "datalabs.versioneer.at"
STORAGE_ENVIRONMENT_LABEL = "storages.versioneer.at/name"
DATALAB_ENVIRONMENT_LABEL = "datalabs.versioneer.at/name"
STORAGE_BACKEND_LABEL = "storages.versioneer.at/backend"
DATALAB_BACKEND_LABEL = "datalabs.versioneer.at/backend"


@app.on_event("startup")
async def load_k8s_config() -> None:
    if config.AUTH_MODE not in {"gateway", "no"}:
        message = "AUTH_MODE must be 'gateway' or 'no'."
        raise ValueError(message)
    _configured_store_types()
    try:
        k8s_config.load_kube_config()
    except k8s_config.ConfigException:
        try:
            k8s_config.load_incluster_config()
        except k8s_config.ConfigException:
            logger.exception("Failed to load Kubernetes configuration")
            raise


def current_namespace() -> str:
    try:
        return open("/var/run/secrets/kubernetes.io/serviceaccount/namespace").read().strip()
    except FileNotFoundError:
        return "workspace"


def _dyn() -> DynamicClient:
    return DynamicClient(kubernetes.client.ApiClient())


def _res_required(api: str, kind: str) -> Any:
    resource = _res_optional(api, kind)
    if resource is None:
        raise HTTPException(
            status_code=HTTPStatus.SERVICE_UNAVAILABLE,
            detail=f"CRD for {kind} ({api}) is not installed",
        )
    return resource


def _provider_disabled(kind: str) -> bool:
    setting = {KIND_STORAGE: "DISABLE_STORAGE", KIND_DATALAB: "DISABLE_DATALAB"}.get(kind)
    return bool(setting and _as_bool(getattr(config, setting, "false")))


def _res_optional(api: str, kind: str) -> Any:
    if _provider_disabled(kind):
        return None
    try:
        return _dyn().resources.get(api_version=api, kind=kind)
    except ResourceNotFoundError:
        return None
    except ApiException as e:
        if e.status == HTTPStatus.NOT_FOUND:
            return None
        raise


def fetch_secret(secret_name: str, namespace: str) -> k8s_client.V1Secret | None:
    try:
        return k8s_client.CoreV1Api().read_namespaced_secret(
            name=secret_name,
            namespace=namespace,
        )
    except ApiException as e:
        if e.status == HTTPStatus.NOT_FOUND:
            return None
        raise


def _to_b64_json(obj: Any) -> str:
    return base64.b64encode(json.dumps(obj).encode("utf-8")).decode("utf-8")


@app.get("/status", status_code=HTTPStatus.OK, tags=["System"], summary="Health and provider configuration")
async def status() -> Response:
    return JSONResponse(
        {
            "ok": True,
            "storage_enabled": not _provider_disabled(KIND_STORAGE),
            "datalab_enabled": not _provider_disabled(KIND_DATALAB),
        }
    )


def _get_cr(api_version: str, kind: str, name: str, required: bool) -> Any | None:
    api = _res_required(api_version, kind) if required else _res_optional(api_version, kind)
    if api is None:
        return None
    try:
        return api.get(name=name, namespace=current_namespace())
    except ApiException as e:
        if e.status == HTTPStatus.NOT_FOUND:
            return None
        raise


def _to_spec_dict(obj: Any) -> dict[str, Any] | None:
    if obj is None:
        return None
    spec = getattr(obj, "spec", None)
    if spec is None:
        return None
    return spec.to_dict() if hasattr(spec, "to_dict") else spec


def _as_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    if v is None:
        return False
    if isinstance(v, int | float):
        return v != 0
    s = str(v).strip().lower()
    return s in {"true", "1", "yes", "y", "on"}


def _workspace_permissions(request: Request, workspace_name: str) -> set[UserPermission]:
    user_ctx = request.state.user

    workspace_perms = set()
    if "*" in user_ctx["workspaces"]:
        workspace_perms |= user_ctx["workspaces"]["*"]
    if workspace_name in user_ctx["workspaces"]:
        workspace_perms |= user_ctx["workspaces"][workspace_name]
    if not {"ws_access", "ws_admin"}.intersection(_workspace_roles(request, workspace_name)):
        workspace_perms.discard(UserPermission.VIEW_OAUTH2_CREDENTIALS)
    return workspace_perms


def _require_workspace_permission(request: Request, workspace_name: str, permission: UserPermission) -> None:
    if permission not in _workspace_permissions(request, workspace_name):
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail="Forbidden")


def _workspace_roles(request: Request, workspace_name: str) -> set[str]:
    resources = getattr(request.state, "token_claims", {}).get("resource_access", {})
    access = resources.get(workspace_name, {}) if isinstance(resources, dict) else {}
    roles = access.get("roles", []) if isinstance(access, dict) else []
    return {role for role in roles if isinstance(role, str)} if isinstance(roles, list) else set()


def _workspace_profile_roles(request: Request, workspace_name: str) -> set[str]:
    return {role for role in _workspace_roles(request, workspace_name) if role.startswith(("vclusters_", "s3_"))}


def _require_admin(request: Request) -> None:
    if not request.state.user.get("is_admin"):
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail="Workspace API administrator role required")


WorkspaceProvider = Literal["storage", "datalab"]
PROVIDER_RESOURCES = {"storage": (API_STORAGE, KIND_STORAGE), "datalab": (API_DATALAB, KIND_DATALAB)}
PROVIDER_ENVIRONMENT_LABELS = {"storage": STORAGE_ENVIRONMENT_LABEL, "datalab": DATALAB_ENVIRONMENT_LABEL}


def _configuration_get(api: Any, name: str, kind: str) -> dict[str, Any]:
    try:
        resource = api.get(name=name)
    except ApiException as e:
        if e.status == HTTPStatus.NOT_FOUND:
            raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail=f"{kind} '{name}' does not exist") from e
        raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=f"Cannot read {kind} resources") from e
    return resource.to_dict() if hasattr(resource, "to_dict") else resource


def _configuration_api(api_version: str, kind: str) -> Any:
    try:
        return _res_required(api_version, kind)
    except ApiException as e:
        raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=f"Cannot access {kind} resources") from e


def _configuration_list(api_version: str, kind: str, **kwargs: Any) -> list[Any]:
    api = _configuration_api(api_version, kind)
    try:
        return list(api.get(**kwargs).items)
    except ApiException as e:
        raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=f"Cannot list {kind} resources") from e


def _composition_matches(composition: dict[str, Any], provider: WorkspaceProvider) -> bool:
    api_version, kind = PROVIDER_RESOURCES[provider]
    target = (composition.get("spec") or {}).get("compositeTypeRef") or {}
    return target == {"apiVersion": api_version, "kind": kind}


def _environment_matches(environment: Any, provider: WorkspaceProvider) -> bool:
    data = environment.to_dict() if hasattr(environment, "to_dict") else environment
    labels = (data.get("metadata") or {}).get("labels") or {}
    return PROVIDER_ENVIRONMENT_LABELS[provider] in labels


def _provider_composition(name: str, provider: WorkspaceProvider) -> dict[str, Any]:
    composition = _configuration_get(_configuration_api(API_COMPOSITION, KIND_COMPOSITION), name, KIND_COMPOSITION)
    if not _composition_matches(composition, provider):
        raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail=f"Composition '{name}' does not target {provider}")
    return composition


def _resolve_provider_selection(
    selection: WorkspaceProviderSelection | None, provider: WorkspaceProvider
) -> tuple[WorkspaceProviderSelection, dict[str, Any]]:
    if selection is None:
        raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail=f"Select a {provider} composition")
    composition = _provider_composition(selection.composition, provider)
    if selection.environment_name is not None:
        if selection.environment_name == selection.composition:
            raise HTTPException(
                status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail="Omit the override to use the composition's default config"
            )
        environment = _configuration_get(
            _configuration_api(API_ENVIRONMENT, KIND_ENVIRONMENT), selection.environment_name, KIND_ENVIRONMENT
        )
        if not _environment_matches(environment, provider):
            raise HTTPException(
                status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
                detail=f"EnvironmentConfig is not labeled for {provider}",
            )
    return selection, composition


def _provider_create_body(
    name: str, provider: WorkspaceProvider, selection: WorkspaceProviderSelection, composition: dict[str, Any]
) -> dict[str, Any]:
    api_version, kind = PROVIDER_RESOURCES[provider]
    spec: dict[str, Any] = {"crossplane": {"compositionRef": {"name": selection.composition}}}
    metadata: dict[str, Any] = {"name": name}
    backend = ((composition.get("metadata") or {}).get("labels") or {}).get("provider")
    if backend:
        metadata["labels"] = {(STORAGE_BACKEND_LABEL if provider == "storage" else DATALAB_BACKEND_LABEL): backend}
        if provider == "storage":
            # The installed CloudFerro scripts check this selector even with a ref.
            spec["crossplane"]["compositionSelector"] = {"matchLabels": {"provider": backend}}
    if selection.environment_name is not None:
        spec["environmentName"] = selection.environment_name
    return {"apiVersion": api_version, "kind": kind, "metadata": metadata, "spec": spec}


@app.get(
    "/compositions",
    response_model=WorkspaceProviderOptions,
    tags=["Workspaces"],
    summary="List provider compositions",
)
async def list_compositions(request: Request, response: Response, provider: WorkspaceProvider) -> WorkspaceProviderOptions:
    _require_admin(request)
    response.headers["Cache-Control"] = "no-store"
    if _res_optional(*PROVIDER_RESOURCES[provider]) is None:
        return WorkspaceProviderOptions(available=False)
    resources = _configuration_list(API_COMPOSITION, KIND_COMPOSITION)
    compositions = [item.to_dict() if hasattr(item, "to_dict") else item for item in resources]
    return WorkspaceProviderOptions(
        available=True,
        compositions=sorted(item["metadata"]["name"] for item in compositions if _composition_matches(item, provider)),
    )


@app.get(
    "/environments",
    response_model=list[str],
    tags=["Workspaces"],
    summary="List configuration overrides for a provider composition",
)
async def list_environments(request: Request, response: Response, provider: WorkspaceProvider, composition: str) -> list[str]:
    _require_admin(request)
    response.headers["Cache-Control"] = "no-store"
    if _res_optional(*PROVIDER_RESOURCES[provider]) is None:
        return []
    _provider_composition(composition, provider)
    resources = _configuration_list(API_ENVIRONMENT, KIND_ENVIRONMENT, label_selector=PROVIDER_ENVIRONMENT_LABELS[provider])
    return sorted(
        name for item in resources if _environment_matches(item, provider) and (name := _resource_name(item)) and name != composition
    )


@app.get(AWS_EXPORT_CONFIG_PATH, response_class=Response, tags=["Workspaces"], summary="Download the AWS config for S3 exports")
def download_aws_export_config(request: Request) -> Response:
    if _provider_disabled(KIND_DATALAB):
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="S3 exports are unavailable")
    environments = _configuration_list(API_ENVIRONMENT, KIND_ENVIRONMENT, label_selector=DATALAB_ENVIRONMENT_LABEL)
    logins = set()
    for environment in environments:
        iam = field(field(environment, "data"), "iam")
        issuer = _http_url(field(iam, "issuerURL"))
        client_id = _clean_str(field(iam, "exportLoginClientId"))
        scope_name = _clean_str(field(field(iam, "s3ExportsScopeRef"), "name"))
        if issuer and urlsplit(issuer).scheme == "https" and scope_name and client_id and all(33 <= ord(char) <= 126 for char in client_id):
            logins.add((issuer.rstrip("/"), client_id))
    if not logins:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="No S3 export login is configured")
    if len(logins) > 1:
        issuer = getattr(request.state, "token_claims", {}).get("iss")
        logins = {login for login in logins if login[0] == issuer}
        if len(logins) != 1:
            raise HTTPException(status_code=HTTPStatus.CONFLICT, detail="Cannot select a single S3 export login for this issuer")
    issuer, client_id = logins.pop()
    filename = aws_export_config_name(request.state.user.get("username") or "")
    return Response(
        aws_export_config(issuer, client_id),
        media_type="text/plain",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


def _resource_name(obj: Any) -> str | None:
    if isinstance(obj, dict):
        metadata = obj.get("metadata") or {}
        return _clean_str(metadata.get("name")) if isinstance(metadata, dict) else None

    metadata = getattr(obj, "metadata", None)
    if isinstance(metadata, dict):
        return _clean_str(metadata.get("name"))
    return _clean_str(getattr(metadata, "name", None))


def _datalab_status(datalab: Any) -> dict[str, Any]:
    st = getattr(datalab, "status", None)
    if st is None:
        return {}
    if isinstance(st, dict):
        return st
    if hasattr(st, "to_dict"):
        return st.to_dict()
    return {}


def _bucketname_from(d: dict) -> str | None:
    return _clean_str(d.get("bucketName"))


def _bucket_lifecycle_rules_from_provider(d: dict[str, Any]) -> list[BucketLifecycleRule]:
    raw_rules = d.get("lifecycleRules") or []
    if not isinstance(raw_rules, list):
        return []

    rules: list[BucketLifecycleRule] = []
    for raw_rule in raw_rules:
        if not isinstance(raw_rule, dict):
            logger.warning("Skipping non-dict lifecycle rule: %r", raw_rule)
            continue

        target = _clean_str(raw_rule.get("target"))
        if target is None:
            logger.warning("Skipping invalid lifecycle rule %r: missing target", raw_rule)
            continue

        try:
            mode = BucketLifecycleRuleMode(_clean_str(raw_rule.get("mode")) or BucketLifecycleRuleMode.DELETE.value)
            rules.append(
                BucketLifecycleRule(
                    target=target,
                    mode=mode,
                    min_age=raw_rule.get("minAge"),
                    at=raw_rule.get("at"),
                )
            )
        except ValueError as e:
            logger.warning("Skipping invalid lifecycle rule %r: %s", raw_rule, e)

    return rules


def _bucket_lifecycle_rules_to_provider(rules: Sequence[BucketLifecycleRule]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for rule in rules or []:
        mode = getattr(rule.mode, "value", rule.mode)
        item: dict[str, Any] = {
            "target": rule.target,
            "mode": mode,
        }
        if rule.min_age is not None:
            item["minAge"] = rule.min_age
        elif rule.at is not None:
            item["at"] = _iso(rule.at)
        out.append(item)
    return out


def _dedup_preserve(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for it in items:
        if it and it not in seen:
            seen.add(it)
            out.append(it)
    return out


STORE_TYPES = {"postgres": StoreType.DATABASE, "valkey": StoreType.CACHE}
STORE_PROVIDER_TYPES = {value: key for key, value in STORE_TYPES.items()}


def _configured_store_types() -> list[StoreType]:
    supported = STORE_TYPES
    enabled = set()
    for raw_entry in config.STORES.split(","):
        entry = raw_entry.strip().lower()
        if not entry:
            continue
        if entry not in supported:
            message = "STORES must contain postgres or valkey."
            raise ValueError(message)
        enabled.add(supported[entry])
    return [store_type for store_type in StoreType if store_type in enabled]


def _available_store_types(datalab_installed: bool) -> list[StoreType]:
    return _configured_store_types() if datalab_installed else []


def _perm_from_str(s: str | None) -> BucketPermission:
    raw = (s or "none").strip().lower().replace("_", "").replace("-", "")

    match raw:
        case "none":
            return BucketPermission.NONE
        case "readwrite":
            return BucketPermission.READ_WRITE
        case "writeonly":
            return BucketPermission.WRITE_ONLY
        case "readonly":
            return BucketPermission.READ_ONLY
        case _:
            logger.warning("Unknown permission %r; defaulting to 'none'", s)
            return BucketPermission.NONE


def _extract_relevant_bucket_access_requests(
    discoverable_bucket_names: Sequence[str],
    current_principal: str,
    current_workspace_name: str,
) -> list[BucketAccessRequest]:
    storage_api = _res_required(API_STORAGE, KIND_STORAGE)
    try:
        storages = storage_api.get(namespace=current_namespace())
    except ApiException as e:
        raise HTTPException(status_code=HTTPStatus.BAD_GATEWAY, detail="Listing bucket access requests failed") from e
    storage_items = getattr(storages, "items", []) or []

    out: list[BucketAccessRequest] = []

    for obj in storage_items:
        workspace_name = (getattr(obj.metadata, "name", None) or "").strip()
        spec = _to_spec_dict(obj)
        if not isinstance(spec, dict):
            continue

        principal = (spec.get("principal") or "").strip()
        if not principal:
            continue

        requests = spec.get("bucketAccessRequests") or []
        if isinstance(requests, list):
            for r in requests:
                if not isinstance(r, dict):
                    logger.warning("Skipping non-dict bucket access request: %r", r)
                    continue

                bucket_name = (r.get("bucketName") or "").strip()
                if not bucket_name:
                    continue
                if not (principal == current_principal or (bucket_name in discoverable_bucket_names)):
                    continue

                req_at = r.get("requestedAt")
                if not req_at:
                    logger.warning("Missing requestedAt for bucket %s; skipping.", bucket_name)
                    continue

                reason = (r.get("reason") or "").strip().lower()

                if "readonly" in reason or "read-only" in reason:
                    perm = BucketPermission.READ_ONLY
                elif "writeonly" in reason or "write-only" in reason:
                    perm = BucketPermission.WRITE_ONLY
                else:
                    perm = BucketPermission.READ_WRITE

                req = BucketAccessRequest(
                    workspace=workspace_name,
                    bucket=bucket_name,
                    permission=perm,
                    request_timestamp=req_at,
                    grant_timestamp=None,
                    denied_timestamp=None,
                )
                req._principal = principal  # noqa: SLF001
                out.append(req)

    existing_buckets_names = {bar.bucket for bar in out}
    for obj in storage_items:
        spec = _to_spec_dict(obj)
        if not isinstance(spec, dict):
            continue

        buckets = spec.get("buckets") or []
        if isinstance(buckets, list):
            for b in buckets:
                if not isinstance(b, dict) or not _as_bool(b.get("discoverable")):
                    continue

                bucket_name = (b.get("bucketName") or "").strip()
                if not bucket_name or bucket_name in existing_buckets_names or bucket_name in discoverable_bucket_names:
                    continue

                req = BucketAccessRequest(
                    workspace=current_workspace_name,
                    bucket=bucket_name,
                    permission=BucketPermission.READ_WRITE,
                    request_timestamp=None,
                    grant_timestamp=None,
                    denied_timestamp=None,
                )
                req._principal = current_principal  # noqa: SLF001
                out.append(req)
                existing_buckets_names.add(bucket_name)

    for obj in storage_items:
        workspace_name = (getattr(obj.metadata, "name", None) or "").strip()
        spec = _to_spec_dict(obj)
        if not isinstance(spec, dict):
            continue

        grants = spec.get("bucketAccessGrants") or []
        if isinstance(grants, list):
            for g in grants:
                if not isinstance(g, dict):
                    continue

                grantee = (g.get("grantee") or "").strip()
                bucket_name = (g.get("bucketName") or "").strip()
                if not grantee or not bucket_name:
                    continue

                granted_at = g.get("grantedAt")
                if not granted_at:
                    logger.warning(
                        "Skipping grant for grantee %s on bucket %s: missing grantedAt",
                        grantee,
                        bucket_name,
                    )
                    continue

                for existing in out:
                    if (
                        existing.bucket == bucket_name and existing._principal == grantee  # noqa: SLF001
                    ):
                        existing.request_timestamp = g.get("requestedAt") or granted_at
                        perm = _perm_from_str(g.get("permission"))
                        existing.grant_timestamp = granted_at if perm != BucketPermission.NONE else None
                        existing.denied_timestamp = granted_at if perm == BucketPermission.NONE else None
                        break

    return out


def _clean_str(v: object) -> str | None:
    if v is None:
        return None
    if isinstance(v, str):
        s = v.strip()
        return s or None
    return None


def _endpoints_from_datalab(datalab: Any) -> list[Endpoint]:
    entries = _datalab_status(datalab).get("endpoints")
    if not isinstance(entries, list):
        return []
    endpoints = []
    for entry in entries:
        if not isinstance(entry, dict) or not (name := _clean_str(entry.get("name"))):
            continue
        url = _http_url(entry.get("url"))
        endpoints.append(Endpoint(name=name, url=url, ready=entry.get("ready") is True and url is not None))
    return endpoints


def _data_browser(datalab: Any) -> DataBrowser | None:
    data = _datalab_status(datalab).get("data")
    if not isinstance(data, dict):
        return None
    enabled = data.get("enabled") is True
    return DataBrowser(
        enabled=enabled,
        ready=enabled and data.get("ready") is True,
        read_only=data.get("readOnly") is True,
        url=_http_url(data.get("url")) if enabled else None,
    )


def _matches_connection_selector(connection: CredentialReference, selectors: Sequence[str]) -> bool:
    return any(
        selector in {"*", "*:*", f"{connection.type}:{connection.name}", f"{connection.type}:*", f"*:{connection.name}"}
        for selector in selectors
    )


def _oauth2_from_datalab(datalab: Any, workspace_name: str, *, resolve: Sequence[str]) -> list[OAuth2Connection]:
    connections = []
    for entry in _datalab_status(datalab).get("oauth2") or []:
        if not isinstance(entry, dict):
            continue
        try:
            connection = OAuth2Connection.model_validate(
                {
                    **{key: entry[key] for key in ("name", "type", "ready") if key in entry},
                    "issuer_url": entry.get("issuerUrl"),
                }
            )
        except ValidationError:
            logger.warning("Ignoring invalid OAuth2 metadata for workspace '%s'.", workspace_name)
            continue
        if _matches_connection_selector(connection, resolve):
            with suppress(ValidationError):
                connection.secret_ref = ConnectionSecretRef.model_validate(entry.get("secretRef"))
            _resolve_connection(connection)
            if connection.credentials is not None:
                secret = connection.credentials.get("clientSecret", "")
                connection.credentials = {"clientSecret": secret} if secret.strip() else None
                if connection.credentials is None:
                    connection.resolution_error = "invalid_secret"
        connections.append(connection)
    return connections


def _secret_ref_key(entry: Mapping[str, Any]) -> tuple[str, str] | None:
    ref = entry.get("secretRef")
    if isinstance(ref, dict) and isinstance(ref.get("namespace"), str) and isinstance(ref.get("name"), str):
        return ref["namespace"], ref["name"]
    return None


def _vcluster_connection_permitted(entry: Mapping[str, Any], datalab: Any, roles: set[str]) -> bool:
    instance, group = entry.get("instance"), entry.get("group")
    settings = ((_to_spec_dict(datalab) or {}).get("vclusters") or {}).get(instance)
    if not isinstance(settings, dict) or settings.get("hibernated") or not isinstance(group, str):
        return False
    if f"vclusters_{instance}_{group}" not in roles:
        return False
    if group == "cluster-admin":
        return entry.get("role") == "cluster-admin" and entry.get("targetNamespace") == "*"
    return any(
        profile.get("name") == group
        and profile.get("role") in {"view", "edit", "admin"}
        and entry.get("targetNamespace") == profile.get("namespace")
        and entry.get("role") == profile.get("role")
        for profile in settings.get("groups") or []
    )


def _proxy_only(request: Request, workspace_name: str) -> bool:
    roles = _workspace_roles(request, workspace_name)
    if roles.intersection({"ws_access", "ws_admin"}):
        return False
    return "ws_api" in roles or bool(_workspace_profile_roles(request, workspace_name))


def _resolve_proxy_connection(connection: Connection, request: Request, workspace_name: str, datalab: Any) -> None:
    client = _workspace_oauth_client(workspace_name, datalab)
    metadata = _discover_oauth_metadata(client.issuer_url)
    claims = _verified_workspace_claims(getattr(request.state, "access_token", ""), client, _workspace_signing_keys(metadata))
    if (
        not _payload_has_audience(claims, client.name)
        or not _payload_has_audience(claims, config.AUTH_AUDIENCE)
        or f"s3_{connection.name}" not in _workspace_roles(request, workspace_name)
    ):
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail={"error": "invalid_workspace_token"})
    connection.expiration = datetime.fromtimestamp(claims["exp"], UTC)
    connection.credentials = {
        "AWS_ACCESS_KEY_ID": connection.signing_id or "",
        "AWS_SECRET_ACCESS_KEY": connection.signing_id or "",
        "AWS_SESSION_TOKEN": request.state.access_token,
        "AWS_ENDPOINT_URL": connection.endpoint or "",
        "AWS_REGION": connection.region or "",
    }


def _s3_export_metadata(datalab: Any, workspace_name: str) -> list[Connection]:
    connections = []
    for entry in export_inventory(_to_spec_dict(datalab) or {}, _datalab_status(datalab), workspace_name):
        if entry.s3 is None:
            continue
        connections.append(
            Connection(
                name=entry.name,
                type="s3-export",
                ready=entry.s3.ready,
                endpoint=entry.s3.endpoint_url,
                region=entry.s3.region,
                role=None if entry.public else f"s3_{entry.name}",
                scope=None if entry.public else f"{workspace_name}:s3_{entry.name}",
                bucket=entry.s3.bucket,
                public=entry.public,
                signing_id=entry.s3.signing_id,
                credentials=None,
                expiration=None,
            )
        )
    return connections


def _connections_from_datalab(
    datalab: Any, workspace_name: str, *, request: Request, resolve: Sequence[str], resolve_export_credentials: bool
) -> list[Connection]:
    status = _datalab_status(datalab)
    entries = [entry for entry in status.get("connections") or [] if isinstance(entry, dict)]
    roles = _workspace_roles(request, workspace_name)
    general_credentials = UserPermission.VIEW_CONNECTION_CREDENTIALS in _workspace_permissions(request, workspace_name)
    # Build the denial set from raw metadata so invalid entries cannot enable aliases.
    oauth2_entries = [entry for entry in status.get("oauth2") or [] if isinstance(entry, dict)]
    oauth2_entries.extend(entry for entry in entries if entry.get("type") in {"oauth2", "client"})
    oauth2_refs = {ref for entry in oauth2_entries if (ref := _secret_ref_key(entry))}
    denied_vcluster_refs = {
        ref
        for entry in entries
        if entry.get("type") == "vcluster" and not _vcluster_connection_permitted(entry, datalab, roles) and (ref := _secret_ref_key(entry))
    }
    s3_refs = {ref for entry in entries if entry.get("type") == "s3" and (ref := _secret_ref_key(entry))}
    proxy_only = _proxy_only(request, workspace_name)
    exports = _s3_export_metadata(datalab, workspace_name)
    connections = []
    for entry in entries:
        try:
            connection = Connection.model_validate(
                {
                    **{
                        key: entry[key]
                        for key in ("name", "type", "ready", "endpoint", "region", "instance", "group", "role", "names")
                        if key in entry
                    },
                    "secret_ref": entry.get("secretRef"),
                    "target_namespace": entry.get("targetNamespace"),
                }
            )
        except ValidationError:
            logger.warning("Ignoring invalid connection metadata for workspace '%s'.", workspace_name)
            continue
        if not general_credentials and (
            connection.type != "vcluster" or f"vclusters_{connection.instance}_{connection.group}" not in roles
        ):
            continue
        ref = _secret_ref_key(entry)
        selected = _matches_connection_selector(connection, resolve)
        if ref in oauth2_refs or connection.type in {"oauth2", "client"}:
            if selected:
                connection.resolution_error = "oauth2_server_only"
        elif ref in denied_vcluster_refs or (connection.type == "vcluster" and not _vcluster_connection_permitted(entry, datalab, roles)):
            if selected:
                connection.resolution_error = "profile_not_permitted"
        elif connection.secret_ref is None:
            if selected:
                connection.resolution_error = "secret_not_found"
        elif proxy_only and (connection.type == "s3" or ref in s3_refs):
            connection.endpoint, connection.region = None, None
            if selected:
                connection.resolution_error = "s3_export_required" if exports else "s3_proxy_unavailable"
        elif selected:
            if general_credentials or (connection.type == "vcluster" and _vcluster_connection_permitted(entry, datalab, roles)):
                _resolve_connection(connection)
            else:
                connection.resolution_error = "not_permitted"
        connections.append(connection)
    for connection in exports:
        if not general_credentials and not connection.public and connection.role not in roles:
            continue
        if resolve_export_credentials and _matches_connection_selector(connection, resolve):
            if not connection.ready:
                connection.resolution_error = "s3_proxy_unavailable"
            elif connection.public:
                pass
            elif connection.role not in roles:
                connection.resolution_error = "s3_export_not_permitted"
            else:
                _resolve_proxy_connection(connection, request, workspace_name, datalab)
        connections.append(connection)
    return connections


def _resolve_connection(connection: CredentialReference) -> None:
    ref = connection.secret_ref
    if not connection.ready:
        connection.resolution_error = "not_ready"
        return
    if ref is None:
        connection.resolution_error = "secret_not_found"
        return
    try:
        secret = fetch_secret(ref.name, ref.namespace)
    except Exception:
        logger.warning("Could not read connection Secret %s/%s.", ref.namespace, ref.name)
        connection.resolution_error = "secret_unavailable"
        return
    if secret is None or not secret.data:
        connection.resolution_error = "secret_not_found"
        return
    try:
        connection.credentials = {key: base64.b64decode(value, validate=True).decode("utf-8") for key, value in secret.data.items()}
    except (ValueError, TypeError, UnicodeDecodeError):
        connection.resolution_error = "invalid_secret"


def _declared_stores(
    datalab_spec: dict[str, Any], available_store_types: Sequence[StoreType], dl_created_at: datetime | None
) -> list[Store]:
    return [
        Store(
            name=name,
            instance=name,
            type=STORE_TYPES[settings["type"]],
            storage=settings.get("storage"),
            names=settings.get("names", ["default"]),
            backups=settings.get("backups", False),
            creation_timestamp=dl_created_at,
        )
        for name, settings in (datalab_spec.get("stores") or {}).items()
        if settings.get("type") in STORE_TYPES and STORE_TYPES[settings["type"]] in available_store_types
    ]


def _combine_workspace(
    request: Request,
    workspace_name: str,
    *,
    resolve_connections: Sequence[str] = ("s3:primary",),
    resolve_oauth2: Sequence[str] = (),
    resolve_export_credentials: bool = True,
    management: bool = False,
) -> Workspace:
    storage_cr = _get_cr(API_STORAGE, KIND_STORAGE, workspace_name, required=False)
    datalab_cr = _get_cr(API_DATALAB, KIND_DATALAB, workspace_name, required=False)
    if storage_cr is None and datalab_cr is None:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Workspace not found")

    user_ctx = request.state.user
    workspace_perms = _workspace_permissions(request, workspace_name)
    profile_roles = _workspace_profile_roles(request, workspace_name)
    profile_only = not workspace_perms and bool(profile_roles)
    available_store_types = _available_store_types(datalab_cr is not None)

    storage_spec = _to_spec_dict(storage_cr) or {}
    datalab_spec = _to_spec_dict(datalab_cr) or {}
    allowed_private_exports: set[str] | None = None
    if UserPermission.VIEW_EXPORTS not in workspace_perms:
        claims = getattr(request.state, "token_claims", {})
        allowed_private_exports = (
            {role.removeprefix("s3_") for role in profile_roles if role.startswith("s3_")}
            if _payload_has_audience(claims, workspace_name)
            else set()
        )

    principal = storage_spec.get("principal") or workspace_name

    buckets = storage_spec.get("buckets") or []
    all_buckets: list[str] = []
    discoverable_buckets: list[str] = []
    bucket_lifecycle_rules: dict[str, list[BucketLifecycleRule]] = {}

    for it in buckets:
        bname = _bucketname_from(it or {}) or ""
        if not bname:
            continue
        all_buckets.append(bname)
        if isinstance(it, dict):
            bucket_lifecycle_rules[bname] = _bucket_lifecycle_rules_from_provider(it)
        if _as_bool((it or {}).get("discoverable")):
            discoverable_buckets.append(bname)

    relevant_bucket_access_requests = (
        _extract_relevant_bucket_access_requests(_dedup_preserve(discoverable_buckets), principal, workspace_name)
        if storage_cr is not None and UserPermission.VIEW_BUCKETS in workspace_perms
        else []
    )

    users = (datalab_spec or {}).get("users") or []
    user_overrides = (datalab_spec or {}).get("userOverrides") or {}

    dl_created_at = getattr(getattr(datalab_cr, "metadata", None), "creationTimestamp", None)
    if not dl_created_at:
        dl_created_at = getattr(getattr(storage_cr, "metadata", None), "creationTimestamp", None)

    memberships = []
    first_owner_assigned = False

    for u in users:
        if not isinstance(u, str):
            continue
        member = u.strip()
        if not member:
            continue

        if not first_owner_assigned:
            role = MembershipRole.OWNER
            first_owner_assigned = True
        else:
            role_str = str((user_overrides.get(member) or {}).get("role") or "").strip().lower()
            role = MembershipRole.ADMIN if role_str == "admin" else MembershipRole.USER

        ts = (user_overrides.get(member) or {}).get("grantedAt") or dl_created_at

        memberships.append(
            Membership(
                member=member,
                role=role,
                creation_timestamp=_to_datetime(ts),
            )
        )

    oauth2 = [] if profile_only else _oauth2_from_datalab(datalab_cr, workspace_name, resolve=resolve_oauth2)
    connections = _connections_from_datalab(
        datalab_cr, workspace_name, request=request, resolve=resolve_connections, resolve_export_credentials=resolve_export_credentials
    )
    credentials: Credentials | None = None
    primary = next((connection for connection in connections if connection.type == "s3" and connection.name == "primary"), None)
    if primary and primary.credentials and primary.endpoint and primary.region and all_buckets:
        access = _clean_str(primary.credentials.get("AWS_ACCESS_KEY_ID"))
        secret_key = _clean_str(primary.credentials.get("AWS_SECRET_ACCESS_KEY"))
        if access and secret_key:
            credentials = Credentials(
                bucketname=all_buckets[0],
                access=access,
                secret=secret_key,
                endpoint=primary.endpoint,
                region=primary.region,
                session_token=primary.credentials.get("AWS_SESSION_TOKEN"),
                expiration=primary.expiration,
            )

    metadata = getattr(storage_cr if storage_cr is not None else datalab_cr, "metadata", None)
    creation_timestamp = getattr(metadata, "creationTimestamp", None)
    version = getattr(metadata, "resourceVersion", None)
    resources = [resource for resource in (storage_cr, datalab_cr) if resource is not None]
    ready = (
        all(_resource_ready(resource) for resource in resources)
        and all(connection.ready for connection in connections)
        and all(client.ready for client in oauth2)
    )
    workspace_status = WorkspaceStatus.READY if ready else WorkspaceStatus.PROVISIONING

    storage = Storage(
        available=storage_cr is not None,
        buckets=[
            Bucket(
                name=b,
                discoverable=b in discoverable_buckets,
                lifecycle_rules=bucket_lifecycle_rules.get(b, []),
                creation_timestamp=None,
            )
            for b in all_buckets
        ],
        credentials=credentials if storage_cr is not None else None,
        bucket_access_requests=relevant_bucket_access_requests,
    )
    datalab = Datalab(
        memberships=memberships,
        available=datalab_cr is not None,
        available_store_types=[] if profile_only else available_store_types,
        stores=_declared_stores(datalab_spec, available_store_types, dl_created_at) if management else _published_stores(connections),
        vclusters=_vclusters_from_datalab(datalab_cr, management=management),
        volumes=_volumes_from_datalab(datalab_cr, management=management) if UserPermission.VIEW_VOLUMES in workspace_perms else [],
        endpoints=[] if profile_only else _endpoints_from_datalab(datalab_cr),
        data=None if profile_only else _data_browser(datalab_cr),
        exports=export_inventory(
            datalab_spec,
            _datalab_status(datalab_cr),
            workspace_name,
            management=management,
            allowed_private_exports=allowed_private_exports,
        ),
        resource_version=field(field(datalab_cr, "metadata"), "resourceVersion") if management else None,
        connections=connections,
        oauth2=oauth2,
    )

    if UserPermission.VIEW_CONNECTION_CREDENTIALS not in workspace_perms:
        storage.credentials = None
    if UserPermission.VIEW_BUCKETS not in workspace_perms:
        storage.buckets = []
        storage.bucket_access_requests = []
    if UserPermission.VIEW_MEMBERS not in workspace_perms:
        datalab.memberships = []
    if UserPermission.VIEW_STORES not in workspace_perms:
        datalab.stores = []
    if UserPermission.VIEW_VCLUSTERS not in workspace_perms:
        datalab.vclusters = []

    workspace = Workspace(
        name=workspace_name,
        creation_timestamp=creation_timestamp,
        version=version,
        status=workspace_status,
        storage=storage,
        datalab=datalab,
        user=UserContext(
            name=user_ctx["username"],
            permissions=sorted(workspace_perms),
        ),
    )

    logger.info("Returning workspace '%s' for user '%s'", workspace_name, user_ctx["username"])

    return workspace


@app.post(
    "/workspaces",
    status_code=HTTPStatus.CREATED,
    tags=["Workspaces"],
    summary="Create a new workspace",
    description=(
        "Workspace API administrators can create a workspace with the installed Storage and Datalab providers. "
        "Select a composition and an optional EnvironmentConfig override for each provider. "
        "Datalab uses the versioneer.at/v1 provider contract."
    ),
    responses={
        201: {"description": "Workspace created."},
        403: {"description": "Workspace API administrator role required."},
        422: {"description": "Workspace with this name already exists or invalid input."},
        502: {"description": "Backend error while creating cluster resources."},
        503: {"description": "Workspace providers or environment configuration are unavailable."},
    },
)
async def create_workspace(request: Request, data: WorkspaceCreate) -> dict[str, str]:
    _require_admin(request)
    workspace_name = _with_prefix(data.preferred_name or uuid.uuid4().hex[:12])
    try:
        validate_resource_name(workspace_name)
    except ValueError as e:
        raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail=str(e)) from e

    storage_api = _res_optional(API_STORAGE, KIND_STORAGE)
    datalab_api = _res_optional(API_DATALAB, KIND_DATALAB)
    if storage_api is None and datalab_api is None:
        raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail="No workspace provider is installed")

    for api in (storage_api, datalab_api):
        if api is None:
            continue
        try:
            api.get(name=workspace_name, namespace=current_namespace())
        except ApiException as e:
            if e.status == HTTPStatus.NOT_FOUND:
                continue
            raise
        raise HTTPException(
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            detail={"error": "Workspace with this name already exists"},
        )

    provider_apis: dict[WorkspaceProvider, Any] = {"storage": storage_api, "datalab": datalab_api}
    selections = {
        provider: _resolve_provider_selection(getattr(data, provider), provider)
        for provider, api in provider_apis.items()
        if api is not None
    }

    if storage_api is not None:
        selection, composition = selections["storage"]
        body = _provider_create_body(workspace_name, "storage", selection, composition)
        body["spec"].update({"principal": workspace_name, "buckets": [{"bucketName": workspace_name, "discoverable": True}]})
        try:
            # This client needs raw query parameters for strict field validation.
            storage_api.create(body, namespace=current_namespace(), query_params=[("fieldValidation", "Strict")])
        except ApiException as e:
            raise HTTPException(
                status_code=HTTPStatus.BAD_GATEWAY,
                detail={
                    "error": f"Failed to create Storage '{workspace_name}'",
                    "exception": str(e),
                },
            ) from e

    if datalab_api is not None:
        selection, composition = selections["datalab"]
        body = _provider_create_body(workspace_name, "datalab", selection, composition)
        datalab_spec = body["spec"]
        datalab_spec["users"] = [slugify(data.default_owner, max_length=32) or str(uuid.uuid4())]
        if _as_bool(config.USE_VCLUSTER):
            datalab_spec["vclusters"] = {"vc0": {}}

        try:
            datalab_api.create(body, namespace=current_namespace(), query_params=[("fieldValidation", "Strict")])
        except ApiException as e:
            raise HTTPException(
                status_code=HTTPStatus.BAD_GATEWAY,
                detail={
                    "error": f"Failed to create Datalab '{workspace_name}'",
                    "exception": str(e),
                },
            ) from e

    return {"name": workspace_name}


def make_external_url(request: Request, path: str) -> str:
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme

    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc

    prefix = (request.headers.get("x-forwarded-prefix") or "").rstrip("/")

    root_path = (request.scope.get("root_path") or "").rstrip("/")

    base = f"{scheme}://{host}{prefix or root_path}"
    if not path.startswith("/"):
        path = "/" + path
    return base + path


def _oauth_timeout_seconds() -> float:
    raw = config.OAUTH_TIMEOUT_SECONDS
    try:
        return max(1.0, float(str(raw).strip()))
    except (TypeError, ValueError):
        logger.warning("Invalid OAUTH_TIMEOUT_SECONDS=%r; using 10 seconds.", raw)
        return 10.0


def _payload_has_audience(payload: dict[str, Any], expected_audience: str) -> bool:
    aud = payload.get("aud")
    if isinstance(aud, str):
        return aud == expected_audience
    if isinstance(aud, list):
        return expected_audience in aud
    return False


def _workspace_oauth_client(workspace_name: str, datalab: Any) -> OAuth2Connection:
    if datalab is None:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Workspace not found")
    clients = []
    for entry in _datalab_status(datalab).get("oauth2") or []:
        if not isinstance(entry, dict) or entry.get("type") != "client" or entry.get("name") != workspace_name:
            continue
        try:
            clients.append(
                OAuth2Connection.model_validate(
                    {
                        "name": entry.get("name"),
                        "type": entry.get("type"),
                        "ready": entry.get("ready"),
                        "issuer_url": entry.get("issuerUrl"),
                    }
                )
            )
        except ValidationError as error:
            raise HTTPException(status_code=HTTPStatus.BAD_GATEWAY, detail={"error": "workspace_oauth_client_invalid"}) from error
    if not clients:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail={"error": "workspace_oauth_client_not_found"})
    if len(clients) != 1:
        raise HTTPException(status_code=HTTPStatus.BAD_GATEWAY, detail={"error": "workspace_oauth_client_ambiguous"})
    client = clients[0]
    if not client.ready:
        raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail={"error": "workspace_oauth_client_not_ready"})
    return client


def _discover_oauth_metadata(issuer: str) -> dict[str, Any]:
    issuer_url = _http_url(issuer)
    if not issuer_url or urlsplit(issuer_url).scheme != "https" or urlsplit(issuer_url).query or urlsplit(issuer_url).fragment:
        raise HTTPException(
            status_code=HTTPStatus.BAD_GATEWAY,
            detail={"error": "oauth_issuer_invalid"},
        )
    try:
        response = requests.get(
            f"{issuer_url.rstrip('/')}/.well-known/openid-configuration",
            headers={"Accept": "application/json"},
            timeout=_oauth_timeout_seconds(),
            allow_redirects=False,
        )
        response.raise_for_status()
        metadata = response.json() if response.status_code == HTTPStatus.OK else None
    except requests.RequestException as e:
        raise HTTPException(status_code=HTTPStatus.BAD_GATEWAY, detail={"error": "oauth_discovery_failed"}) from e
    except ValueError as e:
        raise HTTPException(status_code=HTTPStatus.BAD_GATEWAY, detail={"error": "oauth_discovery_invalid"}) from e
    if not isinstance(metadata, dict) or metadata.get("issuer") != issuer_url:
        raise HTTPException(status_code=HTTPStatus.BAD_GATEWAY, detail={"error": "oauth_discovery_invalid"})
    token_endpoint = _http_url(metadata.get("token_endpoint"))
    if not token_endpoint or urlsplit(token_endpoint).scheme != "https" or urlsplit(token_endpoint).fragment:
        raise HTTPException(status_code=HTTPStatus.BAD_GATEWAY, detail={"error": "oauth_discovery_invalid"})
    return metadata


def _workspace_signing_keys(metadata: Mapping[str, Any]) -> dict[str, Any]:
    uri = _http_url(metadata.get("jwks_uri"))
    if not uri or urlsplit(uri).scheme != "https" or urlsplit(uri).fragment:
        raise HTTPException(status_code=HTTPStatus.BAD_GATEWAY, detail={"error": "oauth_jwks_uri_invalid"})
    try:
        response = requests.get(uri, timeout=_oauth_timeout_seconds(), allow_redirects=False, headers={"Accept": "application/json"})
        response.raise_for_status()
        keys = response.json() if response.status_code == HTTPStatus.OK else None
    except (requests.RequestException, ValueError) as e:
        raise HTTPException(status_code=HTTPStatus.BAD_GATEWAY, detail={"error": "oauth_jwks_failed"}) from e
    if not isinstance(keys, dict) or not isinstance(keys.get("keys"), list) or not keys["keys"]:
        raise HTTPException(status_code=HTTPStatus.BAD_GATEWAY, detail={"error": "oauth_jwks_invalid"})
    return keys


def _verified_workspace_claims(token: str, client: OAuth2Connection, keys: dict[str, Any]) -> dict[str, Any]:
    verifier = JsonWebToken(["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"])
    now = int(datetime.now(UTC).timestamp())
    try:
        claims = verifier.decode(
            token,
            keys,
            claims_options={
                "iss": {"essential": True, "value": client.issuer_url},
                "sub": {"essential": True},
                "aud": {"essential": True},
                "exp": {"essential": True},
            },
        )
        # Allow a small issuer clock difference for iat; keep exp and nbf strict.
        claims.validate(now=now, leeway=5)
        claims.validate_exp(now, leeway=0)
        claims.validate_nbf(now, leeway=0)
    except (JoseError, ValueError, TypeError, KeyError) as error:
        logger.warning("Workspace token validation failed: %s", type(error).__name__)
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail={"error": "token_validation_failed"}) from error
    if (
        not isinstance(claims.get("sub"), str)
        or not claims["sub"].strip()
        or not isinstance(claims["exp"], int)
        or isinstance(claims["exp"], bool)
        or claims["exp"] <= now
    ):
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail={"error": "token_validation_failed"})
    return dict(claims)


@app.get("/", include_in_schema=False)
def landing_page(request: Request) -> Response:
    if templates is None:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND)

    return templates.TemplateResponse(
        request=request,
        name="landing.html",
        context={"version": package_version("workspace-r")},
        headers={"Cache-Control": "no-store"},
    )


@app.get(
    "/workspaces",
    status_code=HTTPStatus.OK,
    response_model=list[WorkspaceListItem],
    tags=["Workspaces"],
    summary="List workspaces",
    description="Returns actual workspace names visible to the authenticated caller.",
    responses={
        200: {"description": "Visible workspace names returned."},
        502: {"description": "Backend failure while listing workspaces."},
    },
)
async def list_workspaces(request: Request) -> Response:
    workspace_names: set[str] = set()
    for api_version, kind in ((API_STORAGE, KIND_STORAGE), (API_DATALAB, KIND_DATALAB)):
        api = _res_optional(api_version, kind)
        if api is None:
            continue
        try:
            resources = api.get(namespace=current_namespace())
        except ApiException as e:
            raise HTTPException(status_code=HTTPStatus.BAD_GATEWAY, detail="Listing workspaces failed") from e
        for item in getattr(resources, "items", []) or []:
            name = _resource_name(item)
            if not name or not re.fullmatch(WORKSPACE_NAME_PATTERN, name):
                continue
            if _workspace_permissions(request, name) or (
                _workspace_profile_roles(request, name) and _payload_has_audience(request.state.token_claims, name)
            ):
                workspace_names.add(name)

    workspaces = [
        WorkspaceListItem(
            name=name,
            url=make_external_url(request, f"/workspaces/{name}"),
        )
        for name in sorted(workspace_names)
    ]

    accept_header = request.headers.get("accept", "").lower()
    if "text/html" in accept_header and templates is not None and (config.UI_MODE == "ui" or request.query_params.get("devmode") == "true"):
        overview = {
            "is_admin": request.state.user.get("is_admin", False),
            "username": request.state.user.get("username", ""),
            "workspace_name_prefix": _with_prefix(""),
            "workspaces_url": urlsplit(make_external_url(request, "/workspaces")).path,
            "environments_url": urlsplit(make_external_url(request, "/environments")).path,
            "compositions_url": urlsplit(make_external_url(request, "/compositions")).path,
            "workspaces": [workspace.model_dump(mode="json") for workspace in workspaces],
        }
        return templates.TemplateResponse(
            request=request,
            name="ui.html",
            context={
                "base_path": request.url.path,
                "workspace_data": "",
                "endpoints_data": "",
                "overview_data": _to_b64_json(overview),
                "frontend_url": config.FRONTEND_URL,
                "logout_url": config.GATEWAY_LOGOUT_URL if config.AUTH_MODE == "gateway" else "",
                "aws_export_config_url": ""
                if _provider_disabled(KIND_DATALAB)
                else urlsplit(make_external_url(request, AWS_EXPORT_CONFIG_PATH)).path,
            },
            headers={"Cache-Control": "no-store"},
        )

    return JSONResponse(
        [workspace.model_dump(mode="json") for workspace in workspaces],
        status_code=HTTPStatus.OK,
        headers={"Cache-Control": "no-store"},
    )


@app.get(
    "/workspaces/{workspace_name}",
    status_code=HTTPStatus.OK,
    response_model=Workspace,
    response_model_exclude_none=True,
    tags=["Workspaces"],
    summary="Get a workspace",
    description=(
        "Returns workspace storage, memberships, "
        "status, and connection metadata. Repeat `resolve_connections=type:name` to select credentials. "
        "The default is `s3:primary`, plus `s3-export:*` for API-only callers; profile-only tokens select their profiles. "
        "`*` and `*:*` select all permitted connections. "
        "Unmatched values resolve nothing. "
        "Repeat `resolve_oauth2=type:name` to select OAuth2 client secrets; the target workspace ws_access or ws_admin role is required. "
        "OAuth2 credentials are excluded by default. Global API admin does not grant access to them. "
        "ws_access and ws_admin retain backend S3, PostgreSQL, and Valkey credentials. "
        "ws_api permits service credentials; without ws_access or ws_admin, S3 requires a ready export and its s3_<export> role. "
        "Export credentials use the caller token with explicit region and expiration, without fallback to backend S3 keys. "
        "Virtual cluster credentials, including cluster-admin, require the selected instance's profile role. "
        "Profile-only tokens can read their granted connections and published private exports and cannot access management data. "
        "Connection selectors never resolve OAuth2 entries. Only ready entries are resolved. "
        "If `Accept: text/html` and UI mode is enabled, "
        "returns an HTML page embedding the workspace data without S3 export credentials."
    ),
    responses={
        200: {"description": "Workspace details returned."},
        403: {"description": "Forbidden."},
        404: {"description": "Workspace not found."},
    },
)
async def get_workspace(
    request: Request,
    workspace_name: str = workspace_path_type,
    view: Annotated[
        Literal["status", "management"], Query(description="Published status, or declarations for management forms.")
    ] = "status",
    resolve_connections: Annotated[
        list[str] | None,
        Query(
            description=(
                "Repeat type:name selectors. Default: s3:primary, plus exports for API-only callers; "
                "selected profiles for profile-only tokens."
            )
        ),
    ] = None,
    resolve_oauth2: Annotated[
        list[str] | None, Query(description="OAuth2 type:name selectors. Default: none. Requires the workspace ws_access or ws_admin role.")
    ] = None,
) -> Response:
    permissions = _workspace_permissions(request, workspace_name)
    profile_only = not permissions and bool(_workspace_profile_roles(request, workspace_name))
    if not permissions and not profile_only:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail="Forbidden")
    if profile_only:
        if not _payload_has_audience(request.state.token_claims, workspace_name):
            raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail="Invalid workspace token audience")
        if view == "management":
            raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail="Forbidden")

    if resolve_connections is not None:
        selectors = resolve_connections
    elif profile_only:
        selectors = ["vcluster:*", "s3-export:*"]
    else:
        selectors = ["s3:primary", *(["s3-export:*"] if _proxy_only(request, workspace_name) else [])]
    if selectors and not profile_only:
        _require_workspace_permission(request, workspace_name, UserPermission.VIEW_CONNECTION_CREDENTIALS)
    oauth2_selectors = [selector for selector in resolve_oauth2 or [] if selector != "none"]
    if oauth2_selectors:
        _require_workspace_permission(request, workspace_name, UserPermission.VIEW_OAUTH2_CREDENTIALS)
    accept_header = request.headers.get("accept", "").lower()
    dashboard = (
        templates if "text/html" in accept_header and (config.UI_MODE == "ui" or request.query_params.get("devmode") == "true") else None
    )
    ws = _combine_workspace(
        request,
        workspace_name,
        resolve_connections=selectors,
        resolve_oauth2=oauth2_selectors,
        resolve_export_credentials=dashboard is None,
        management=view == "management",
    )

    if dashboard is not None:
        workspace_data = _to_b64_json(ws.model_dump(mode="json", exclude_none=True))

        endpoints = [
            {"id": "Data" if endpoint.name == "data" else endpoint.name, "url": endpoint.url}
            for endpoint in ws.datalab.endpoints
            if endpoint.ready and endpoint.url
        ]

        endpoints_data = _to_b64_json(endpoints)

        return dashboard.TemplateResponse(
            request=request,
            name="ui.html",
            context={
                "base_path": request.url.path,
                "workspace_data": workspace_data,
                "overview_data": "",
                "endpoints_data": endpoints_data,
                "frontend_url": config.FRONTEND_URL,
                "logout_url": config.GATEWAY_LOGOUT_URL if config.AUTH_MODE == "gateway" else "",
                "aws_export_config_url": ""
                if _provider_disabled(KIND_DATALAB)
                else urlsplit(make_external_url(request, AWS_EXPORT_CONFIG_PATH)).path,
            },
            headers={"Cache-Control": "no-store"},
        )
    return JSONResponse(
        ws.model_dump(mode="json", exclude_none=True),
        status_code=HTTPStatus.OK,
        headers={"Cache-Control": "no-store"},
    )


def _patch_workspace_storage(storage_api: Any, storage_obj: Any, workspace_name: str, update: WorkspaceEdit) -> None:
    storage_spec = _to_spec_dict(storage_obj) or {}

    buckets = storage_spec.get("buckets") or []
    if not isinstance(buckets, list):
        buckets = []
    existing_names = {(_bucketname_from(b) or ""): b for b in buckets if isinstance(b, dict)}

    for b in update.add_buckets or []:
        bname = (getattr(b, "name", None) or "").strip()
        if not bname:
            continue
        lifecycle_rules_was_set = "lifecycle_rules" in getattr(b, "model_fields_set", set())
        lifecycle_rules = _bucket_lifecycle_rules_to_provider(b.lifecycle_rules) if lifecycle_rules_was_set else None
        if bname not in existing_names:
            bucket_spec: dict[str, Any] = {
                "bucketName": bname,
                "discoverable": bool(getattr(b, "discoverable", False)),
            }
            if lifecycle_rules is not None:
                bucket_spec["lifecycleRules"] = lifecycle_rules

            buckets.append(bucket_spec)
            existing_names[bname] = buckets[-1]
        else:
            existing = existing_names[bname]
            if isinstance(existing, dict) and "discoverable" not in existing:
                existing["discoverable"] = bool(getattr(b, "discoverable", False))
            if isinstance(existing, dict) and lifecycle_rules is not None:
                existing["lifecycleRules"] = lifecycle_rules

    requests: list[dict] = storage_spec.get("bucketAccessRequests") or []
    grants: list[dict] = storage_spec.get("bucketAccessGrants") or []

    req_by_bucket: dict[str, dict] = {(r.get("bucketName") or "").strip(): r for r in requests if isinstance(r, dict)}
    gr_by_key: dict[tuple[str, str], dict] = {
        ((g.get("bucketName") or "").strip(), (g.get("grantee") or "").strip()): g for g in grants if isinstance(g, dict)
    }

    for p in update.patch_bucket_access_requests or []:
        bucket = (p.bucket or "").strip()
        if not bucket:
            continue

        if p.workspace == workspace_name:
            if bucket not in req_by_bucket:
                requests.append(
                    {
                        "bucketName": bucket,
                        "reason": "requesting access",
                        "requestedAt": _iso(p.request_timestamp),
                    }
                )
                req_by_bucket[bucket] = requests[-1]
            else:
                r = req_by_bucket[bucket]
                r.setdefault("requestedAt", _iso(p.request_timestamp))
        else:
            try:
                grantee_storage_obj = storage_api.get(name=p.workspace, namespace=current_namespace())
            except ApiException as e:
                logger.warning(
                    "patch_bucket_access_requests %s with invalid workspace (status=%s)",
                    p,
                    getattr(e, "status", None),
                )
                if e.status == HTTPStatus.NOT_FOUND:
                    raise HTTPException(
                        status_code=HTTPStatus.BAD_REQUEST,
                        detail={"error": "invalid_workspace", "workspace": p.workspace},
                    ) from e
                raise HTTPException(
                    status_code=HTTPStatus.BAD_GATEWAY,
                    detail={
                        "error": "backend_error",
                        "status": e.status,
                        "reason": getattr(e, "reason", None),
                    },
                ) from e

            grantee_storage_spec = _to_spec_dict(grantee_storage_obj) or {}
            grantee_principal = (grantee_storage_spec.get("principal") or "").strip()
            if not grantee_principal:
                logger.warning("patch_bucket_access_requests %s with no principal", p)
                raise HTTPException(
                    status_code=HTTPStatus.BAD_REQUEST,
                    detail={"error": "missing_principal", "workspace": p.workspace},
                )

            key = (bucket, grantee_principal)
            g = gr_by_key.get(key)

            if p.denied_timestamp:
                perm = BucketPermission.NONE
                granted_at = _iso(p.denied_timestamp)
            elif p.grant_timestamp:
                perm = _perm_from_str(p.permission)
                granted_at = _iso(p.grant_timestamp)
            else:
                continue

            if g is None:
                g = {
                    "bucketName": bucket,
                    "grantee": grantee_principal,
                    "permission": perm,
                    "grantedAt": granted_at,
                }
                grants.append(g)
                gr_by_key[key] = g
            else:
                g["permission"] = perm
                g["grantedAt"] = granted_at

    storage_patch: dict[str, Any] = {
        "spec": {
            "buckets": buckets,
            "bucketAccessRequests": requests,
            "bucketAccessGrants": grants,
        }
    }

    try:
        storage_api.patch(
            name=workspace_name,
            namespace=current_namespace(),
            body=storage_patch,
            content_type="application/merge-patch+json",
        )
    except ApiException as e:
        logger.warning("Patching Storage '%s' failed: %s", workspace_name, e)
        raise
    except Exception as e:
        logger.warning("Patching Storage '%s' failed: %s", workspace_name, e)
        raise


@app.put(
    "/workspaces/{workspace_name}",
    status_code=HTTPStatus.ACCEPTED,
    tags=["Workspaces"],
    summary="Update a workspace",
    description=(
        "Updates buckets and access requests on Storage, or members and stores on Datalab. Each change needs only its target resource."
    ),
    responses={
        202: {"description": "Update accepted and applied."},
        403: {"description": "Forbidden."},
        404: {"description": "Workspace not found."},
        502: {"description": "Backend error while patching cluster resources."},
    },
)
async def update_workspace(request: Request, workspace_name: str, update: WorkspaceEdit) -> dict[str, str]:
    workspace_perms = _workspace_permissions(request, workspace_name)
    if not workspace_perms:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail="Forbidden")

    required_perms: set[UserPermission] = set()

    if update.add_buckets or update.patch_bucket_access_requests:
        required_perms.add(UserPermission.MANAGE_BUCKETS)

    if update.add_memberships:
        required_perms.add(UserPermission.MANAGE_MEMBERS)

    if update.add_stores:
        required_perms.add(UserPermission.MANAGE_STORES)

    missing = required_perms - workspace_perms
    if missing:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail="Forbidden")

    storage_api = None
    storage_obj = None
    if update.add_buckets or update.patch_bucket_access_requests:
        storage_api = _res_required(API_STORAGE, KIND_STORAGE)

        try:
            storage_obj = storage_api.get(name=workspace_name, namespace=current_namespace())
        except ApiException as e:
            if e.status == HTTPStatus.NOT_FOUND:
                raise HTTPException(status_code=HTTPStatus.NOT_FOUND) from e
            raise

    datalab_api = _res_optional(API_DATALAB, KIND_DATALAB) if update.add_memberships or update.add_stores else None
    available_store_types = _available_store_types(datalab_api is not None) if update.add_stores else []

    add_memberships = update.add_memberships or []
    add_stores = list(update.add_stores or [])

    if (add_memberships or add_stores) and datalab_api is None:
        raise HTTPException(
            status_code=HTTPStatus.SERVICE_UNAVAILABLE,
            detail={
                "error": "provider_datalab_not_installed",
                "message": "Datalab CRD not present; cannot update memberships or stores.",
            },
        )

    disabled_store_types = sorted({store.type.value for store in add_stores if store.type not in available_store_types})
    if disabled_store_types:
        raise HTTPException(
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            detail={
                "error": "store_type_unavailable",
                "store_types": disabled_store_types,
            },
        )

    if datalab_api is not None and (add_memberships or add_stores):
        try:
            datalab_obj = datalab_api.get(name=workspace_name, namespace=current_namespace())
        except ApiException as e:
            if e.status == HTTPStatus.NOT_FOUND:
                raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Datalab resource not found") from e
            raise

        datalab_spec = _to_spec_dict(datalab_obj) or {}

        datalab_patch_spec: dict[str, Any] = {}

        if add_memberships:
            seen: set[str] = set()
            users: list[str] = []
            for m in datalab_spec.get("users") or []:
                if isinstance(m, str):
                    ms = m.strip()
                    if ms and ms not in seen:
                        seen.add(ms)
                        users.append(ms)

            user_overrides = datalab_spec.get("userOverrides") or {}
            if not isinstance(user_overrides, dict):
                user_overrides = {}

            for mem in add_memberships:
                member = (mem.member or "").strip()
                if not member:
                    continue

                if member not in seen:
                    seen.add(member)
                    users.append(member)

                if users and member == users[0]:
                    continue

                role = getattr(mem.role, "value", mem.role)
                role = (role or "").strip().lower()

                if role in ("admin", "user"):
                    ov = user_overrides.get(member) or {}
                    if not isinstance(ov, dict):
                        ov = {}

                    ov["role"] = role

                    if mem.creation_timestamp is not None:
                        ov["grantedAt"] = _iso(mem.creation_timestamp)

                    user_overrides[member] = ov

            datalab_patch_spec["users"] = users
            datalab_patch_spec["userOverrides"] = user_overrides

        if add_stores:
            stores = dict(datalab_spec.get("stores") or {})
            for store in add_stores:
                provider_type = STORE_PROVIDER_TYPES[store.type]
                existing = stores.get(store.name) or {}
                if existing and existing.get("type") != provider_type:
                    raise HTTPException(status_code=HTTPStatus.CONFLICT, detail="Store type cannot change")
                stores[store.name] = {
                    **existing,
                    "type": provider_type,
                    "names": store.names,
                    "storage": store.storage or "1Gi",
                    "backups": store.backups,
                }
            datalab_patch_spec["stores"] = stores

        if datalab_patch_spec:
            try:
                datalab_api.patch(
                    name=workspace_name,
                    namespace=current_namespace(),
                    body={"spec": datalab_patch_spec},
                    content_type="application/merge-patch+json",
                )
            except ApiException as e:
                logger.warning("Patching Datalab '%s' failed: %s", workspace_name, e)
                raise
            except Exception as e:
                logger.warning("Patching Datalab '%s' failed: %s", workspace_name, e)
                raise

    if storage_api is not None:
        _patch_workspace_storage(storage_api, storage_obj, workspace_name, update)

    return {"name": workspace_name}


@app.delete(
    "/workspaces/{workspace_name}",
    status_code=HTTPStatus.NO_CONTENT,
    tags=["Workspaces"],
    summary="Delete a workspace",
    description="Workspace API administrators can delete the workspace Storage and Datalab resources that exist.",
    responses={
        204: {"description": "Workspace deleted."},
        403: {"description": "Workspace API administrator role required."},
        404: {"description": "Workspace not found."},
    },
)
async def delete_workspace(request: Request, workspace_name: str = workspace_path_type) -> Response:
    _require_admin(request)
    found = False
    for api_version, kind in ((API_STORAGE, KIND_STORAGE), (API_DATALAB, KIND_DATALAB)):
        api = _res_optional(api_version, kind)
        if api is None:
            continue
        try:
            api.delete(name=workspace_name, namespace=current_namespace())
            found = True
        except ApiException as e:
            if e.status != HTTPStatus.NOT_FOUND:
                raise
    if not found:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Workspace not found")

    return Response(status_code=HTTPStatus.NO_CONTENT)


def _resource_ready(resource: Any) -> bool:
    conditions = _datalab_status(resource).get("conditions") or []
    return any(item.get("type") == "Ready" and item.get("status") == "True" for item in conditions) and not any(
        item.get("type") == "Synced" and item.get("status") == "False" for item in conditions
    )


def _published_stores(connections: Sequence[Connection]) -> list[Store]:
    return [
        Store(
            name=connection.name,
            instance=connection.name,
            type=STORE_TYPES[connection.type],
            names=connection.names or ["default"],
            storage=None,
            creation_timestamp=None,
        )
        for connection in connections
        if connection.type in STORE_TYPES
    ]


def _vclusters_from_datalab(datalab: Any, *, management: bool = False) -> list[VCluster]:
    if not management:
        published_clusters: dict[str, VCluster] = {}
        for entry in _datalab_status(datalab).get("connections") or []:
            if not isinstance(entry, dict) or entry.get("type") != "vcluster" or not entry.get("instance"):
                continue
            try:
                group = VClusterGroup.model_validate(
                    {
                        "name": entry.get("group"),
                        "namespace": entry.get("targetNamespace"),
                        "role": entry.get("role"),
                        "ready": entry.get("ready", False),
                    }
                )
            except ValidationError:
                continue
            cluster = published_clusters.setdefault(entry["instance"], VCluster(name=entry["instance"]))
            if group.name != "cluster-admin":
                cluster.groups.append(group)
        return [published_clusters[name] for name in sorted(published_clusters)]
    instances = (_to_spec_dict(datalab) or {}).get("vclusters") or {}
    return [
        VCluster(
            name=name,
            groups=[VClusterGroup.model_validate(group) for group in settings.get("groups") or [] if group.get("name") != "cluster-admin"],
            volume_bindings=[VolumeBinding.model_validate(binding) for binding in settings.get("volumeBindings") or []],
        )
        for name, settings in sorted(instances.items())
    ]


def _export_resource(workspace: str) -> tuple[Any, Any]:
    api = _res_optional(API_DATALAB, KIND_DATALAB)
    if api is None:
        raise HTTPException(status_code=503, detail="Provider Datalab is not installed")
    try:
        resource = api.get(name=workspace, namespace=current_namespace())
    except ApiException as error:
        if error.status == 404:
            raise HTTPException(status_code=404, detail="Workspace not found") from error
        raise HTTPException(status_code=502, detail="Could not read workspace exports") from error
    if field(field(resource, "metadata"), "deletionTimestamp"):
        raise HTTPException(status_code=409, detail="Workspace is being deleted")
    return api, resource


def _patch_exports(api: Any, resource: Any, workspace: str, exports: dict[str, Any]) -> None:
    version = field(field(resource, "metadata"), "resourceVersion")
    if not isinstance(version, str) or not version:
        raise HTTPException(status_code=503, detail="Datalab resource version is missing")
    settings = dict((_to_spec_dict(resource) or {}).get("s3") or {})
    settings["exports"] = exports
    try:
        api.patch(
            name=workspace,
            namespace=current_namespace(),
            body=[
                {"op": "test", "path": "/metadata/resourceVersion", "value": version},
                {"op": "add", "path": "/spec/s3", "value": settings},
            ],
            content_type="application/json-patch+json",
        )
    except ApiException as error:
        if error.status in (409, 422):
            raise HTTPException(status_code=409, detail="Workspace changed; reload and try again") from error
        raise HTTPException(status_code=502, detail="Could not update workspace exports") from error


@app.post(
    "/workspaces/{workspace_name}/exports",
    status_code=201,
    response_model=S3Export,
    response_model_exclude_none=True,
    tags=["Exports"],
    summary="Add a read-only bucket or prefix export",
)
async def create_export(request: Request, data: ExportCreate, workspace_name: str = workspace_path_type) -> S3Export:
    _require_workspace_permission(request, workspace_name, UserPermission.MANAGE_EXPORTS)
    api, resource = _export_resource(workspace_name)
    exports = dict(((_to_spec_dict(resource) or {}).get("s3") or {}).get("exports") or {})
    published = _datalab_status(resource).get("exports") or []
    if data.name in exports or any(isinstance(entry, dict) and entry.get("name") == data.name for entry in published):
        raise HTTPException(status_code=409, detail="Export name already exists or is still being removed")
    if len(exports) >= 20:
        raise HTTPException(status_code=422, detail="A workspace permits at most 20 exports")
    exports[data.name] = {**data.model_dump(exclude={"name", "catalog_name"}), "catalogName": data.catalog_name}
    _patch_exports(api, resource, workspace_name, exports)
    return S3Export(name=data.name, public=data.public, source=data.source, catalog_name=data.catalog_name)


@app.delete(
    "/workspaces/{workspace_name}/exports/{name}",
    status_code=204,
    tags=["Exports"],
    summary="Remove an export after confirming its name and Datalab version; source data is retained",
)
async def remove_export(
    request: Request,
    data: ExportRemoval,
    workspace_name: str = workspace_path_type,
    name: str = Path(pattern=EXPORT_NAME_PATTERN, min_length=3, max_length=40),
) -> Response:
    _require_workspace_permission(request, workspace_name, UserPermission.MANAGE_EXPORTS)
    if data.confirmation_name != name:
        raise HTTPException(status_code=422, detail="Enter the exact export name to confirm removal")
    api, resource = _export_resource(workspace_name)
    if field(field(resource, "metadata"), "resourceVersion") != data.resource_version:
        raise HTTPException(status_code=409, detail="Workspace changed; reload and try again")
    exports = dict(((_to_spec_dict(resource) or {}).get("s3") or {}).get("exports") or {})
    if name not in exports:
        raise HTTPException(status_code=404, detail="Export not found")
    del exports[name]
    _patch_exports(api, resource, workspace_name, exports)
    return Response(status_code=204)


def _vcluster_settings(workspace_name: str, instance: str) -> tuple[Any, Any, dict[str, Any]]:
    api = _res_optional(API_DATALAB, KIND_DATALAB)
    if api is None:
        raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail={"error": "provider_datalab_not_installed"})
    try:
        datalab = api.get(name=workspace_name, namespace=current_namespace())
    except ApiException as e:
        if e.status == HTTPStatus.NOT_FOUND:
            raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Workspace not found") from e
        raise HTTPException(status_code=HTTPStatus.BAD_GATEWAY, detail="Could not read virtual clusters") from e
    settings = ((_to_spec_dict(datalab) or {}).get("vclusters") or {}).get(instance)
    if settings is None:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Virtual cluster not found")
    return api, datalab, settings


def _patch_vcluster_groups(api: Any, workspace_name: str, instance: str, settings: dict[str, Any], groups: list[dict[str, Any]]) -> None:
    path = f"/spec/vclusters/{instance}"
    try:
        api.patch(
            name=workspace_name,
            namespace=current_namespace(),
            body=[
                {"op": "test", "path": path, "value": settings},
                {"op": "add", "path": f"{path}/groups", "value": groups},
            ],
            content_type="application/json-patch+json",
        )
    except ApiException as e:
        if e.status in (HTTPStatus.CONFLICT, HTTPStatus.UNPROCESSABLE_ENTITY):
            raise HTTPException(
                status_code=HTTPStatus.CONFLICT, detail="Virtual cluster configuration changed; reload and try again"
            ) from e
        raise HTTPException(status_code=HTTPStatus.BAD_GATEWAY, detail="Could not update virtual cluster access profiles") from e


@app.post(
    "/workspaces/{workspace_name}/vclusters/{instance}/groups",
    status_code=HTTPStatus.CREATED,
    response_model=VClusterGroup,
    response_model_exclude_none=True,
    tags=["Virtual clusters"],
    summary="Add a namespace access group to a virtual cluster",
)
async def create_vcluster_group(
    request: Request,
    data: VClusterGroupCreate,
    workspace_name: str = workspace_path_type,
    instance: str = Path(pattern=RESOURCE_NAME_PATTERN, max_length=30),
) -> VClusterGroup:
    _require_workspace_permission(request, workspace_name, UserPermission.MANAGE_VCLUSTERS)
    api, datalab, settings = _vcluster_settings(workspace_name, instance)
    groups = settings.get("groups") or []
    name = data.name or f"{data.namespace}-{data.role}"
    if len(name) > 30:
        name = f"{name[:21].rstrip('-')}-{hashlib.sha256(name.encode()).hexdigest()[:8]}"
    if name == "cluster-admin" or any(group.get("name") == name for group in groups):
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail="Group name already exists or is reserved")
    if any(
        isinstance(entry, dict) and entry.get("type") == "vcluster" and entry.get("instance") == instance and entry.get("group") == name
        for entry in _datalab_status(datalab).get("connections") or []
    ):
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail="Access profile is still being removed")
    if len(groups) >= 20:
        raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail="A virtual cluster permits at most 20 declared groups")
    group = VClusterGroup(name=name, namespace=data.namespace, role=data.role)
    _patch_vcluster_groups(api, workspace_name, instance, settings, [*groups, group.model_dump(exclude_none=True)])
    return group


@app.delete(
    "/workspaces/{workspace_name}/vclusters/{instance}/groups/{name}",
    status_code=HTTPStatus.NO_CONTENT,
    tags=["Virtual clusters"],
    summary="Remove an additional virtual cluster access profile",
)
async def remove_vcluster_group(
    request: Request,
    workspace_name: str = workspace_path_type,
    instance: str = Path(pattern=RESOURCE_NAME_PATTERN, max_length=63),
    name: str = Path(pattern=RESOURCE_NAME_PATTERN, max_length=40),
) -> Response:
    _require_workspace_permission(request, workspace_name, UserPermission.MANAGE_VCLUSTERS)
    if name == "cluster-admin":
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Additional access profile not found")
    api, _, settings = _vcluster_settings(workspace_name, instance)
    groups = settings.get("groups") or []
    remaining = [group for group in groups if group.get("name") != name]
    if len(remaining) == len(groups):
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Additional access profile not found")
    _patch_vcluster_groups(api, workspace_name, instance, settings, remaining)
    return Response(status_code=HTTPStatus.NO_CONTENT)


def _volume_inventory(datalab: Any) -> VolumeInventory:
    return VolumeInventory(datalab, current_namespace(), lambda: _res_required(OBJECT_API, "Object"))


def _volumes_from_datalab(datalab: Any, *, management: bool) -> list[Volume]:
    if datalab is None:
        return []
    return _volume_inventory(datalab).volumes(management=management)


def _volume_resource(workspace_name: str) -> tuple[Any, Any]:
    api = _res_required(API_DATALAB, KIND_DATALAB)
    try:
        resource = api.get(name=workspace_name, namespace=current_namespace())
    except ApiException as error:
        if error.status == 404:
            raise HTTPException(status_code=404, detail="Workspace not found") from error
        raise HTTPException(status_code=502, detail="Could not read workspace volumes") from error
    if field(field(resource, "metadata"), "deletionTimestamp"):
        raise HTTPException(status_code=409, detail="Workspace is being deleted")
    return api, resource


def _patch_volume_resource(api: Any, datalab: Any, workspace: str, changes: list[dict[str, Any]]) -> None:
    version = field(field(datalab, "metadata"), "resourceVersion")
    if not isinstance(version, str) or not version:
        raise HTTPException(status_code=503, detail="Datalab resource version is missing")
    try:
        api.patch(
            name=workspace,
            namespace=current_namespace(),
            body=[{"op": "test", "path": "/metadata/resourceVersion", "value": version}, *changes],
            content_type="application/json-patch+json",
        )
    except ApiException as error:
        if error.status in (409, 422):
            raise HTTPException(status_code=409, detail="Workspace changed; reload and try again") from error
        raise HTTPException(status_code=502, detail="Could not update workspace volumes") from error


def _removal_annotation(datalab: Any, records: dict[str, VolumeRemoval]) -> dict[str, Any]:
    annotations = dict(field(field(datalab, "metadata"), "annotations", {}) or {})
    if records:
        annotations[REMOVALS_ANNOTATION] = json.dumps({name: entry.model_dump() for name, entry in records.items()}, sort_keys=True)
    else:
        annotations.pop(REMOVALS_ANNOTATION, None)
    return {"op": "add", "path": "/metadata/annotations", "value": annotations}


@app.post(
    "/workspaces/{workspace_name}/volumes", status_code=201, response_model=Volume, response_model_exclude_none=True, tags=["Volumes"]
)
async def create_volume(request: Request, data: VolumeCreate, workspace_name: str = workspace_path_type) -> Volume:
    _require_workspace_permission(request, workspace_name, UserPermission.MANAGE_VOLUMES)
    api, datalab = _volume_resource(workspace_name)
    declarations = (_to_spec_dict(datalab) or {}).get("volumes") or {}
    if data.name in declarations:
        raise HTTPException(status_code=409, detail="Volume already exists")
    if len(declarations) >= 50:
        raise HTTPException(status_code=422, detail="A Datalab permits at most 50 volumes")
    _patch_volume_resource(
        api,
        datalab,
        workspace_name,
        [
            {
                "op": "add",
                "path": "/spec/volumes",
                "value": {**declarations, data.name: data.model_dump(exclude={"name"})},
            }
        ],
    )
    return Volume(
        name=data.name, storage=data.storage, backups=data.backups, binding_message="Waiting for the provider to publish the host PVC"
    )


@app.post(
    "/workspaces/{workspace_name}/vclusters/{instance}/volume-bindings",
    status_code=201,
    response_model=VolumeBinding,
    tags=["Volumes"],
)
async def create_volume_binding(
    request: Request,
    data: VolumeBinding,
    workspace_name: str = workspace_path_type,
    instance: str = Path(pattern=r"^[a-z]([a-z0-9-]*[a-z0-9])?$", max_length=63),
) -> VolumeBinding:
    _require_workspace_permission(request, workspace_name, UserPermission.MANAGE_VCLUSTERS)
    api, datalab = _volume_resource(workspace_name)
    inventory = _volume_inventory(datalab)
    settings = (inventory.spec.get("vclusters") or {}).get(instance)
    if settings is None:
        raise HTTPException(status_code=404, detail="Virtual cluster not found")
    if data.name not in (inventory.spec.get("volumes") or {}):
        raise HTTPException(status_code=404, detail="Volume not found")
    bindings = settings.get("volumeBindings") or []
    if any(binding.get("target") == data.target.model_dump() for binding in bindings):
        raise HTTPException(status_code=409, detail="Target PVC already has a binding")
    inventory.require_available(data.name)
    cleared = {data.name}
    for name, removal in inventory.removing.items():
        if name != data.name and removal.instance == instance and removal.target == data.target:
            inventory.require_available(name)
            cleared.add(name)
    changes = [{"op": "add", "path": f"/spec/vclusters/{instance}/volumeBindings", "value": [*bindings, data.model_dump()]}]
    if cleared.intersection(inventory.removing):
        changes.append(_removal_annotation(datalab, {name: entry for name, entry in inventory.removing.items() if name not in cleared}))
    _patch_volume_resource(api, datalab, workspace_name, changes)
    return data


@app.delete("/workspaces/{workspace_name}/vclusters/{instance}/volume-bindings/{name}", status_code=202, tags=["Volumes"])
async def remove_volume_binding(
    request: Request,
    workspace_name: str = workspace_path_type,
    instance: str = Path(pattern=r"^[a-z]([a-z0-9-]*[a-z0-9])?$", max_length=63),
    name: str = Path(pattern=r"^[a-z]([a-z0-9-]*[a-z0-9])?$", max_length=40),
) -> dict[str, str]:
    _require_workspace_permission(request, workspace_name, UserPermission.MANAGE_VCLUSTERS)
    api, datalab = _volume_resource(workspace_name)
    settings = ((_to_spec_dict(datalab) or {}).get("vclusters") or {}).get(instance)
    if settings is None:
        raise HTTPException(status_code=404, detail="Virtual cluster not found")
    bindings = settings.get("volumeBindings") or []
    binding = next((entry for entry in bindings if entry.get("name") == name), None)
    if binding is None:
        raise HTTPException(status_code=404, detail="Volume binding not found")
    records = removals(datalab)
    if name in records:
        raise HTTPException(status_code=409, detail="Volume already has a pending binding removal")
    generation = field(field(datalab, "metadata"), "generation")
    if not isinstance(generation, int):
        raise HTTPException(status_code=503, detail="Datalab generation is missing")
    records[name] = VolumeRemoval(instance=instance, target=binding["target"], generation=generation + 1)
    _patch_volume_resource(
        api,
        datalab,
        workspace_name,
        [
            {
                "op": "add",
                "path": f"/spec/vclusters/{instance}/volumeBindings",
                "value": [entry for entry in bindings if entry.get("name") != name],
            },
            _removal_annotation(datalab, records),
        ],
    )
    return {"name": name, "state": "removing"}
