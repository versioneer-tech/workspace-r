# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import base64
import json
import re
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest
from authlib.jose import JsonWebToken
from kubernetes.client.rest import ApiException

from workspace_api import config, views
from workspace_api.tests.test_views import _dev_token

S3_VALUE = "test-s3-key"
ISSUER = "https://iam.example.org/realms/workspaces"


def headers(*roles: str, global_admin: bool = False) -> dict[str, str]:
    access = {"ws-alice": {"roles": list(roles)}}
    if global_admin:
        access["workspace-api"] = {"roles": ["admin"]}
    return {"Authorization": f"Bearer {_dev_token(access, audience=['workspace-api', 'ws-alice'])}", "Accept": "application/json"}


@pytest.mark.parametrize("roles", [["ws_access", "vclusters_vc0_demo"], ["ws_admin", "vclusters_vc0_demo"], ["vclusters_vc0_demo"]])
def test_downloaded_vcluster_profile_preserves_provider_token_file_helper(client, connection_workspace, roles):
    document = {
        "apiVersion": "v1",
        "kind": "Config",
        "clusters": [{"name": "vc0", "cluster": {"server": "https://vc.example.org", "certificate-authority-data": "test-ca"}}],
        "users": [
            {
                "name": "demo",
                "user": {
                    "exec": {
                        "command": "python3",
                        "interactiveMode": "Never",
                        "args": ["provider-helper.py", "--token-only", "/private/task-token"],
                    }
                },
            }
        ],
        "contexts": [{"name": "demo", "context": {"namespace": "demo"}}],
        "current-context": "demo",
    }
    published = json.dumps(document)
    connection_workspace.secrets["ws-alice.vclusters.vc0.demo.connection"].data = {
        "kubeconfig": base64.b64encode(published.encode()).decode()
    }
    response = client.get("/workspaces/ws-alice?resolve_connections=vcluster:vclusters.vc0.demo", headers=headers(*roles))
    assert response.status_code == 200
    entry = next(item for item in response.json()["datalab"]["connections"] if item["name"] == "vclusters.vc0.demo")
    assert entry["credentials"]["kubeconfig"] == published
    connection_workspace.read_secret.assert_called_once_with("ws-alice.vclusters.vc0.demo.connection", "workspace")


@pytest.fixture
def connection_workspace(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    def secret(values: dict[str, str]) -> SimpleNamespace:
        return SimpleNamespace(data={key: base64.b64encode(value.encode()).decode() for key, value in values.items()})

    connections: list[dict[str, Any]] = [
        {"name": name, "type": kind, "ready": True, "secretRef": {"name": f"ws-alice-{name}", "namespace": "workspace"}}
        for name, kind in (("pg0", "postgres"), ("cache", "valkey"), ("registry", "registry"), ("catalog", "custom"))
    ]
    connections += [
        {
            "name": f"vclusters.{instance}.{group}",
            "type": "vcluster",
            "ready": True,
            "instance": instance,
            "group": group,
            "role": role,
            "targetNamespace": namespace,
            "secretRef": {"name": f"ws-alice.vclusters.{instance}.{group}.connection", "namespace": "workspace"},
        }
        for instance, group, namespace, role in (
            ("vc0", "cluster-admin", "*", "cluster-admin"),
            ("vc0", "demo", "demo", "edit"),
            ("vc1", "cluster-admin", "*", "cluster-admin"),
        )
    ]
    connections.append(
        {
            "name": "primary",
            "type": "s3",
            "ready": True,
            "endpoint": "https://backend.example.org",
            "region": "backend-region",
            "secretRef": {"name": "ws-alice-s3", "namespace": "workspace"},
        }
    )
    oauth2 = [
        {
            "name": "ws-alice",
            "type": "client",
            "ready": True,
            "issuerUrl": ISSUER,
            "secretRef": {"name": "ws-alice-oauth-client", "namespace": "identity"},
        }
    ]
    datalab = SimpleNamespace(
        metadata=SimpleNamespace(creationTimestamp=None),
        spec={
            "users": ["alice"],
            "stores": {"pg0": {"type": "postgres", "storage": "1Gi", "names": ["catalog"]}},
            "vclusters": {"vc0": {"groups": [{"name": "demo", "namespace": "demo", "role": "edit"}]}, "vc1": {}},
        },
        status={"connections": connections, "oauth2": oauth2},
    )
    storage = SimpleNamespace(
        metadata=SimpleNamespace(creationTimestamp=None, resourceVersion="1"),
        spec={"principal": "different-principal", "buckets": [{"bucketName": "data-bucket"}]},
    )
    secrets = {item["secretRef"]["name"]: secret({"password": "test-value"}) for item in connections}
    secrets["ws-alice-s3"] = secret({"AWS_ACCESS_KEY_ID": "backend-access", "AWS_SECRET_ACCESS_KEY": S3_VALUE})
    secrets["ws-alice-oauth-client"] = secret({"clientID": "ws-alice", "clientSecret": "private-client-value"})
    read_secret = mock.Mock(side_effect=lambda name, _namespace: secrets.get(name))
    mint = mock.Mock(side_effect=AssertionError("Workspace reads must not mint tokens"))
    monkeypatch.setattr(views, "fetch_secret", read_secret)
    monkeypatch.setattr(views.requests, "post", mint)
    monkeypatch.setattr(views, "_get_cr", lambda _api, kind, *_args, **_kwargs: storage if kind == views.KIND_STORAGE else datalab)
    monkeypatch.setattr(views, "_extract_relevant_bucket_access_requests", lambda *_args: [])
    return SimpleNamespace(datalab=datalab, connections=connections, oauth2=oauth2, secrets=secrets, read_secret=read_secret, mint=mint)


@pytest.fixture
def proxy_workspace(connection_workspace, token_signing_key, requests_mock):
    workspace = connection_workspace
    workspace.datalab.spec["s3"] = {"exports": {"project-a": {"source": {"bucket": "test-data", "prefix": "projects/a/"}}}}
    workspace.datalab.status["exports"] = [
        {
            "name": "project-a",
            "public": False,
            "ready": True,
            "s3": {
                "endpointUrl": "https://proxy.example.org/s3",
                "bucket": "project-a",
                "ready": True,
                "signingId": "ws-alice.s3.project-a",
                "region": "test-region",
            },
        }
    ]
    requests_mock.get(
        f"{ISSUER}/.well-known/openid-configuration",
        json={"issuer": ISSUER, "token_endpoint": f"{ISSUER}/token", "jwks_uri": f"{ISSUER}/certs"},
    )
    requests_mock.get(f"{ISSUER}/certs", json={"keys": [token_signing_key.as_dict()]})
    workspace.claims = {
        "iss": ISSUER,
        "sub": "alice-id",
        "preferred_username": "alice",
        "aud": ["workspace-api", "ws-alice"],
        "exp": int(datetime.now(UTC).timestamp()) + 300,
        "resource_access": {"ws-alice": {"roles": ["ws_api", "s3_project-a"]}},
    }

    def signed(claims=None) -> dict[str, str]:
        token = JsonWebToken(["RS256"]).encode({"alg": "RS256", "kid": "workspace"}, claims or workspace.claims, token_signing_key).decode()
        return {"Authorization": f"Bearer {token}"}

    workspace.headers = signed
    return workspace


@pytest.mark.parametrize("roles, global_admin", [(("ws_access",), False), (("ws_admin",), False), ((), True), (("ws_api",), False)])
def test_metadata_reads_never_return_or_fetch_credentials(client, connection_workspace, roles, global_admin):
    connection_workspace.oauth2[0]["credentials"] = {"clientSecret": "status-injected-value"}
    connection_workspace.connections[0]["credentials"] = {"password": "status-injected-value"}
    response = client.get("/workspaces/ws-alice?resolve_connections=none", headers=headers(*roles, global_admin=global_admin))
    assert response.status_code == 200
    assert response.json()["datalab"]["oauth2"] == [{"name": "ws-alice", "type": "client", "ready": True, "issuer_url": ISSUER}]
    assert all("credentials" not in entry for entry in response.json()["datalab"]["connections"])
    assert "credentials" not in response.json()["storage"]
    connection_workspace.read_secret.assert_not_called()


@pytest.mark.parametrize("role", ["ws_access", "ws_admin"])
def test_workspace_members_can_resolve_oauth2_separately(client, connection_workspace, role):
    response = client.get("/workspaces/ws-alice?resolve_connections=none&resolve_oauth2=client:ws-alice", headers=headers(role))
    assert response.status_code == 200
    data = response.json()
    assert data["datalab"]["oauth2"] == [
        {"name": "ws-alice", "type": "client", "ready": True, "issuer_url": ISSUER, "credentials": {"clientSecret": "private-client-value"}}
    ]
    assert all("credentials" not in entry for entry in data["datalab"]["connections"])
    assert "credentials" not in data["storage"]
    assert "VIEW_OAUTH2_CREDENTIALS" in data["user"]["permissions"]
    assert response.headers["cache-control"] == "no-store"
    connection_workspace.read_secret.assert_called_once_with("ws-alice-oauth-client", "identity")
    connection_workspace.mint.assert_not_called()


@pytest.mark.parametrize(
    "roles, global_admin",
    [(("ws_api",), False), (("vclusters_vc0_cluster-admin",), False), (("s3_project-a",), False), ((), True), (("ws_api",), True)],
)
def test_oauth2_secret_requires_target_workspace_human_role(client, connection_workspace, roles, global_admin):
    response = client.get(
        "/workspaces/ws-alice?resolve_connections=none&resolve_oauth2=*", headers=headers(*roles, global_admin=global_admin)
    )
    assert response.status_code == 403
    connection_workspace.read_secret.assert_not_called()
    metadata = client.get("/workspaces/ws-alice?resolve_connections=none", headers=headers(*roles, global_admin=global_admin))
    assert metadata.status_code == 200
    assert "VIEW_OAUTH2_CREDENTIALS" not in metadata.json()["user"]["permissions"]


@pytest.mark.parametrize("selector", ["*", "*:*", "client:*", "*:ws-alice", "none", "client:other"])
def test_oauth2_selectors_and_readiness(client, connection_workspace, selector):
    connection_workspace.oauth2[0]["ready"] = False
    response = client.get(
        "/workspaces/ws-alice", params={"resolve_connections": "none", "resolve_oauth2": selector}, headers=headers("ws_admin")
    )
    assert response.status_code == 200
    entry = response.json()["datalab"]["oauth2"][0]
    assert "credentials" not in entry
    assert entry.get("resolution_error") == (None if selector in {"none", "client:other"} else "not_ready")
    connection_workspace.read_secret.assert_not_called()


@pytest.mark.parametrize("failure", ["reference", "missing", "unavailable", "encoding", "key"])
def test_oauth2_resolution_errors_do_not_expose_secret_data(client, connection_workspace, failure):
    workspace = connection_workspace
    if failure == "reference":
        workspace.oauth2[0]["secretRef"] = {"name": "incomplete"}
    elif failure == "missing":
        del workspace.secrets["ws-alice-oauth-client"]
    elif failure == "unavailable":
        workspace.read_secret.side_effect = ApiException(status=403)
    elif failure == "encoding":
        workspace.secrets["ws-alice-oauth-client"].data["clientSecret"] = "invalid-base64"
    else:
        del workspace.secrets["ws-alice-oauth-client"].data["clientSecret"]
    response = client.get("/workspaces/ws-alice?resolve_connections=none&resolve_oauth2=*", headers=headers("ws_admin"))
    assert response.status_code == 200
    entry = response.json()["datalab"]["oauth2"][0]
    assert "credentials" not in entry
    assert "secret_ref" not in entry
    assert (
        entry["resolution_error"]
        == {
            "reference": "secret_not_found",
            "missing": "secret_not_found",
            "unavailable": "secret_unavailable",
            "encoding": "invalid_secret",
            "key": "invalid_secret",
        }[failure]
    )


@pytest.mark.parametrize(
    "roles, permitted",
    [
        (["ws_access"], set()),
        (["ws_admin"], set()),
        (["ws_access", "vclusters_vc0_demo"], {"vclusters.vc0.demo"}),
        (["ws_admin", "vclusters_vc0_demo", "vclusters_vc0_cluster-admin"], {"vclusters.vc0.demo", "vclusters.vc0.cluster-admin"}),
        (["ws_access", "vclusters_vc0_cluster-admin"], {"vclusters.vc0.cluster-admin"}),
    ],
)
@pytest.mark.parametrize("global_admin", [False, True])
def test_profile_credentials_require_actual_grants(client, connection_workspace, roles, permitted, global_admin):
    response = client.get("/workspaces/ws-alice?resolve_connections=*", headers=headers(*roles, global_admin=global_admin))
    assert response.status_code == 200
    data = response.json()
    profiles = [entry for entry in data["datalab"]["connections"] if entry["type"] == "vcluster"]
    assert {entry["name"] for entry in profiles if "credentials" in entry} == permitted
    assert all(entry.get("resolution_error") == "profile_not_permitted" for entry in profiles if entry["name"] not in permitted)
    assert data["storage"]["credentials"]["secret"] == S3_VALUE
    assert connection_workspace.read_secret.call_count == 5 + len(permitted)
    assert "private-client-value" not in response.text


@pytest.mark.parametrize("protected", ["oauth2", "invalid-oauth2", "vcluster"])
@pytest.mark.parametrize("selector", ["*", "*:*", "custom:*", "*:alias", "custom:alias"])
def test_aliases_cannot_bypass_protected_secret_policy(client, connection_workspace, protected, selector):
    workspace = connection_workspace
    ref = workspace.oauth2[0]["secretRef"] if protected != "vcluster" else workspace.connections[4]["secretRef"]
    if protected == "invalid-oauth2":
        del workspace.oauth2[0]["issuerUrl"]
    workspace.connections[:] = [*workspace.connections[4:5], {"name": "alias", "type": "custom", "ready": True, "secretRef": ref}]
    response = client.get("/workspaces/ws-alice", params={"resolve_connections": selector}, headers=headers("ws_access"))
    assert response.status_code == 200
    assert all("credentials" not in entry for entry in response.json()["datalab"]["connections"])
    workspace.read_secret.assert_not_called()


@pytest.mark.parametrize("roles", [["ws_access"], ["ws_admin"], ["ws_api", "ws_access"], ["ws_api", "ws_admin"]])
def test_backend_s3_remains_available_to_human_workspace_roles(client, connection_workspace, roles):
    response = client.get("/workspaces/ws-alice", headers=headers(*roles))
    assert response.status_code == 200
    assert response.json()["storage"]["credentials"]["secret"] == S3_VALUE
    connection_workspace.read_secret.assert_called_once_with("ws-alice-s3", "workspace")


def test_proxy_credentials_use_actual_workspace_and_original_bearer(client, proxy_workspace):
    request_headers = proxy_workspace.headers()
    response = client.get("/workspaces/ws-alice?resolve_connections=*", headers=request_headers)
    assert response.status_code == 200
    data = response.json()
    primary = data["datalab"]["connections"][-1]
    assert primary["endpoint"] == "https://proxy.example.org/s3"
    assert primary["type"] == "s3-export"
    assert primary["bucket"] == "project-a"
    assert primary["scope"] == "ws-alice:s3_project-a"
    assert primary["region"] == "test-region"
    assert primary["expiration"] == datetime.fromtimestamp(proxy_workspace.claims["exp"], UTC).isoformat().replace("+00:00", "Z")
    assert primary["credentials"]["AWS_ACCESS_KEY_ID"] == primary["credentials"]["AWS_SECRET_ACCESS_KEY"] == "ws-alice.s3.project-a"
    assert primary["credentials"]["AWS_SESSION_TOKEN"] == request_headers["Authorization"].removeprefix("Bearer ")
    assert "credentials" not in data["storage"]
    assert "secret_ref" not in primary
    assert response.headers["cache-control"] == "no-store"
    assert all(call.args[0] != "ws-alice-s3" for call in proxy_workspace.read_secret.call_args_list)
    assert proxy_workspace.read_secret.call_count == 4
    assert S3_VALUE not in response.text
    proxy_workspace.mint.assert_not_called()


def test_s3_alias_cannot_expose_backend_credentials(client, proxy_workspace):
    proxy_workspace.connections.append({**proxy_workspace.connections[-1], "type": "custom", "name": "alias"})
    response = client.get("/workspaces/ws-alice?resolve_connections=custom:alias", headers=proxy_workspace.headers())
    assert response.status_code == 200
    alias = next(entry for entry in response.json()["datalab"]["connections"] if entry["name"] == "alias")
    assert "credentials" not in alias
    assert alias["resolution_error"] == "s3_export_required"
    proxy_workspace.read_secret.assert_not_called()


@pytest.mark.parametrize(
    "proxy",
    [
        None,
        {},
        {"ready": False},
        {"ready": True, "endpoint": "https://proxy.example.org"},
        {"ready": True, "region": "k", "endpoint": "javascript:bad"},
    ],
)
def test_unavailable_proxy_never_falls_back_to_backend(client, connection_workspace, proxy):
    connection_workspace.datalab.status["exports"] = proxy
    response = client.get("/workspaces/ws-alice", headers=headers("ws_api"))
    assert response.status_code == 200
    assert "credentials" not in response.json()["storage"]
    primary = response.json()["datalab"]["connections"][-1]
    assert "credentials" not in primary
    assert primary["resolution_error"] == "s3_proxy_unavailable"
    assert "endpoint" not in primary
    assert S3_VALUE not in response.text
    connection_workspace.read_secret.assert_not_called()
    connection_workspace.mint.assert_not_called()


@pytest.mark.parametrize("roles", [["ws_api"], ["ws_access"], ["ws_admin"], ["ws_admin", "ws_api"], ["ws_api", "s3_other"]])
@pytest.mark.parametrize("global_admin", [False, True])
def test_s3_export_needs_selected_export_role(client, proxy_workspace, roles, global_admin):
    response = client.get(
        "/workspaces/ws-alice?resolve_connections=s3-export:project-a", headers=headers(*roles, global_admin=global_admin)
    )
    assert response.status_code == 200
    export = response.json()["datalab"]["connections"][-1]
    assert export["resolution_error"] == "s3_export_not_permitted"
    assert "credentials" not in export
    proxy_workspace.read_secret.assert_not_called()
    proxy_workspace.mint.assert_not_called()


@pytest.mark.parametrize("change", ["removed", "visibility", "signingId", "bucket", "ready", "endpointUrl"])
def test_s3_export_stale_or_invalid_status_does_not_return_credentials(client, proxy_workspace, change):
    published = proxy_workspace.datalab.status["exports"][0]
    if change == "removed":
        proxy_workspace.datalab.spec["s3"]["exports"].clear()
    elif change == "visibility":
        proxy_workspace.datalab.spec["s3"]["exports"]["project-a"]["public"] = True
    elif change == "endpointUrl":
        published["s3"][change] = "javascript:bad"
    else:
        published["s3"][change] = False if change == "ready" else "other"
    response = client.get("/workspaces/ws-alice?resolve_connections=s3-export:project-a", headers=proxy_workspace.headers())
    assert response.status_code == 200
    entries = [entry for entry in response.json()["datalab"]["connections"] if entry["type"] == "s3-export"]
    assert all("credentials" not in entry for entry in entries)
    if change in {"removed", "visibility"}:
        assert response.json()["datalab"]["exports"] == []
    if entries:
        assert entries[-1]["resolution_error"] == "s3_proxy_unavailable"
    proxy_workspace.read_secret.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"exp": 1},
        {"exp": 4102444800.5},
        {"iss": "https://wrong.example.org"},
        {"aud": ["workspace-api"]},
        {"sub": ""},
        {"sub": " "},
        {"sub": 42},
    ],
)
def test_proxy_requires_valid_workspace_keycloak_token(client, proxy_workspace, change):
    response = client.get("/workspaces/ws-alice", headers=proxy_workspace.headers({**proxy_workspace.claims, **change}))
    assert response.status_code == 401
    proxy_workspace.read_secret.assert_not_called()
    proxy_workspace.mint.assert_not_called()


def test_invalid_export_signature_reports_authentication_failure_without_logging_token(client, proxy_workspace, caplog):
    proxy_workspace.claims["resource_access"]["ws-alice"]["roles"].append("ws_access")
    token = proxy_workspace.headers()["Authorization"].removeprefix("Bearer ")
    header, payload, _signature = token.split(".")
    invalid_token = f"{header}.{payload}." + base64.urlsafe_b64encode(bytes(256)).decode().rstrip("=")
    request_headers = {"Authorization": f"Bearer {invalid_token}"}

    metadata = client.get("/workspaces/ws-alice?resolve_connections=none", headers=request_headers)
    assert metadata.status_code == 200
    response = client.get("/workspaces/ws-alice?resolve_connections=*&resolve_oauth2=*", headers=request_headers)
    assert response.status_code == 401
    assert response.json() == {"detail": {"error": "token_validation_failed"}}
    assert "BadSignatureError" in caplog.text
    assert invalid_token not in caplog.text
    assert "private-client-value" not in caplog.text
    proxy_workspace.mint.assert_not_called()


@pytest.mark.parametrize(
    "selectors, expected",
    [
        (["s3:*"], {"ws-alice-s3"}),
        (["postgres:pg0", "*:cache"], {"ws-alice-pg0", "ws-alice-cache"}),
        (["none"], set()),
        (["s3:missing"], set()),
    ],
)
def test_only_selected_service_secrets_are_read(client, connection_workspace, selectors, expected):
    response = client.get(
        "/workspaces/ws-alice", params=[("resolve_connections", value) for value in selectors], headers=headers("ws_access")
    )
    assert response.status_code == 200
    assert {call.args[0] for call in connection_workspace.read_secret.call_args_list} == expected


@pytest.mark.parametrize(
    "failure, expected",
    [("not_ready", "not_ready"), ("missing", "secret_not_found"), ("forbidden", "secret_unavailable"), ("invalid", "invalid_secret")],
)
def test_service_resolution_failures_preserve_other_connections(client, connection_workspace, failure, expected):
    workspace = connection_workspace
    if failure == "not_ready":
        workspace.connections[0]["ready"] = False
    elif failure == "missing":
        del workspace.secrets["ws-alice-pg0"]
    elif failure == "invalid":
        workspace.secrets["ws-alice-pg0"].data = {"password": "!invalid!"}
    else:

        def secret(name, namespace) -> SimpleNamespace | None:
            if name == "ws-alice-pg0":
                raise ApiException(status=403)
            return workspace.secrets.get(name)

        workspace.read_secret.side_effect = secret
    response = client.get("/workspaces/ws-alice?resolve_connections=*", headers=headers("ws_access"))
    assert response.status_code == 200
    assert response.json()["datalab"]["connections"][0]["resolution_error"] == expected
    assert response.json()["datalab"]["connections"][1]["credentials"] == {"password": "test-value"}


@pytest.mark.parametrize("enabled", [False, True])
def test_html_and_debug_logs_do_not_export_oauth_or_log_bearers(client, proxy_workspace, ui_templates, monkeypatch, caplog, enabled):
    monkeypatch.setattr(config, "AUTH_DEBUG", enabled)
    caplog.set_level("DEBUG", logger="workspace_api")
    request_headers = {**proxy_workspace.headers(), "Accept": "text/html"}
    response = client.get("/workspaces/ws-alice?resolve_connections=*", headers=request_headers)
    assert response.status_code == 200
    encoded = re.search(r"const workspaceData = '([^']+)'", response.text)
    data = json.loads(base64.b64decode(encoded[1]))
    assert "credentials" not in data["datalab"]["oauth2"][0]
    token = request_headers["Authorization"].removeprefix("Bearer ")
    assert token not in json.dumps(data)
    assert ("Authenticated user=" in caplog.text) is enabled
    assert token not in caplog.text
    assert token not in client.get("/debug", headers=request_headers).text


@pytest.mark.parametrize("selector", [None, "s3:primary"])
def test_storage_s3_field_cannot_export_oauth_secret_alias(client, connection_workspace, selector):
    connection_workspace.connections[-1]["secretRef"] = connection_workspace.oauth2[0]["secretRef"]
    response = client.get(
        "/workspaces/ws-alice",
        params={"resolve_connections": selector} if selector is not None else {},
        headers=headers("ws_admin", global_admin=True),
    )
    assert response.status_code == 200
    assert "credentials" not in response.json()["storage"]
    primary = response.json()["datalab"]["connections"][-1]
    assert primary["resolution_error"] == "oauth2_server_only"
    assert "credentials" not in primary
    assert all(call.args[0] != "ws-alice-oauth-client" for call in connection_workspace.read_secret.call_args_list)


def test_removing_profile_blocks_new_credentials_before_status_catches_up(client, connection_workspace, monkeypatch):
    datalab = connection_workspace.datalab
    settings = datalab.spec["vclusters"]["vc0"]
    remaining = {"name": "other", "namespace": "other", "role": "view"}
    settings["groups"].append(remaining)
    api = mock.Mock()
    api.get.return_value = datalab
    monkeypatch.setattr(views, "_res_optional", lambda _api, kind: api if kind == views.KIND_DATALAB else None)

    response = client.delete("/workspaces/ws-alice/vclusters/vc0/groups/demo", headers=headers("ws_admin"))
    assert response.status_code == 204
    patch = api.patch.call_args.kwargs
    assert patch["content_type"] == "application/json-patch+json"
    assert patch["body"] == [
        {"op": "test", "path": "/spec/vclusters/vc0", "value": settings},
        {"op": "add", "path": "/spec/vclusters/vc0/groups", "value": [remaining]},
    ]
    datalab.spec["vclusters"]["vc0"] = {**settings, "groups": patch["body"][1]["value"]}

    response = client.get(
        "/workspaces/ws-alice?resolve_connections=vcluster:vclusters.vc0.demo", headers=headers("ws_access", "vclusters_vc0_demo")
    )
    assert response.status_code == 200
    profile = next(entry for entry in response.json()["datalab"]["connections"] if entry["name"] == "vclusters.vc0.demo")
    assert profile["resolution_error"] == "profile_not_permitted"
    assert "credentials" not in profile
    connection_workspace.read_secret.assert_not_called()


@pytest.mark.parametrize("change", ["namespace", "role", "hibernated"])
def test_stale_profile_status_does_not_resolve_credentials(client, connection_workspace, change):
    settings = connection_workspace.datalab.spec["vclusters"]["vc0"]
    if change == "hibernated":
        settings["hibernated"] = True
    else:
        settings["groups"][0][change] = "different"
    response = client.get(
        "/workspaces/ws-alice?resolve_connections=vcluster:vclusters.vc0.demo", headers=headers("ws_access", "vclusters_vc0_demo")
    )
    assert response.status_code == 200
    assert response.json()["datalab"]["connections"][5]["resolution_error"] == "profile_not_permitted"
    connection_workspace.read_secret.assert_not_called()


@pytest.mark.parametrize("profile", ["demo", "cluster-admin"])
def test_profile_only_token_resolves_only_selected_vcluster_without_api_permissions(client, connection_workspace, profile):
    workspace = connection_workspace
    workspace.connections.append({**workspace.connections[0], "name": "alias", "secretRef": workspace.connections[5]["secretRef"]})
    response = client.get("/workspaces/ws-alice?resolve_connections=*", headers=headers(f"vclusters_vc0_{profile}"))
    assert response.status_code == 200
    data = response.json()
    assert data["user"]["permissions"] == []
    assert [entry["name"] for entry in data["datalab"]["connections"]] == [f"vclusters.vc0.{profile}"]
    assert data["datalab"]["connections"][0]["credentials"] == {"password": "test-value"}
    assert all(not data["datalab"][name] for name in ("oauth2", "memberships", "stores", "vclusters", "volumes", "endpoints"))
    assert "credentials" not in data["storage"]
    workspace.read_secret.assert_called_once_with(f"ws-alice.vclusters.vc0.{profile}.connection", "workspace")


@pytest.mark.parametrize("selector", ["postgres:*", "valkey:*", "registry:*", "custom:*", "s3:*", "vcluster:vclusters.vc1.cluster-admin"])
def test_profile_only_token_cannot_resolve_other_credentials(client, connection_workspace, selector):
    response = client.get("/workspaces/ws-alice", params={"resolve_connections": selector}, headers=headers("vclusters_vc0_demo"))
    assert response.status_code == 200
    assert all("credentials" not in entry for entry in response.json()["datalab"]["connections"])
    connection_workspace.read_secret.assert_not_called()


@pytest.mark.parametrize("path", ["/workspaces/ws-alice?view=management", "/workspaces/ws-bob"])
def test_profile_only_token_cannot_read_management_or_another_workspace(client, connection_workspace, path):
    assert client.get(path, headers=headers("vclusters_vc0_demo")).status_code == 403
    connection_workspace.read_secret.assert_not_called()


def test_profile_only_token_needs_workspace_audience(client, connection_workspace):
    token = _dev_token({"ws-alice": {"roles": ["vclusters_vc0_demo"]}})
    assert client.get("/workspaces/ws-alice", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    connection_workspace.read_secret.assert_not_called()


def test_export_only_token_resolves_export_without_api_role_or_secret_reads(client, proxy_workspace):
    proxy_workspace.claims["resource_access"]["ws-alice"]["roles"] = ["s3_project-a"]
    response = client.get("/workspaces/ws-alice?resolve_connections=*", headers=proxy_workspace.headers())
    assert response.status_code == 200
    data = response.json()
    assert data["user"]["permissions"] == []
    assert [entry["name"] for entry in data["datalab"]["exports"]] == ["project-a"]
    assert [entry["name"] for entry in data["datalab"]["connections"]] == ["project-a"]
    assert data["datalab"]["connections"][0]["credentials"]["AWS_SESSION_TOKEN"]
    assert "credentials" not in data["storage"]
    proxy_workspace.read_secret.assert_not_called()
    proxy_workspace.mint.assert_not_called()


def test_export_only_token_cannot_read_another_export(client, proxy_workspace):
    proxy_workspace.claims["resource_access"]["ws-alice"]["roles"] = ["s3_other"]
    response = client.get("/workspaces/ws-alice?resolve_connections=s3-export:project-a", headers=proxy_workspace.headers())
    assert response.status_code == 200
    assert response.json()["datalab"]["connections"] == []
    assert response.json()["datalab"]["exports"] == []
    proxy_workspace.read_secret.assert_not_called()


def test_export_only_dashboard_shows_granted_export_without_resolving_credentials(client, proxy_workspace, ui_templates, requests_mock):
    workspace = proxy_workspace
    workspace.claims["preferred_username"] = "bob"
    workspace.claims["resource_access"]["ws-alice"]["roles"] = ["s3_project-a"]
    workspace.datalab.spec["s3"]["exports"]["project-b"] = {"source": {"bucket": "another-bucket"}}
    workspace.datalab.status["exports"][0]["http"] = {
        "ready": True,
        "shareUrl": "https://proxy.example.org/share/project-a/",
        "catalogUrl": "https://proxy.example.org/api/public/catalog/project-a",
    }
    workspace.datalab.status["exports"].append({"name": "project-b", "public": False, "ready": True})
    request_headers = {**workspace.headers(), "Accept": "text/html"}

    for query in ("", "?resolve_connections=*"):
        response = client.get(f"/workspaces/ws-alice{query}", headers=request_headers)
        assert response.status_code == 200
        encoded = re.search(r"const workspaceData = '([^']+)'", response.text)
        assert encoded is not None
        data = json.loads(base64.b64decode(encoded[1]))
        assert data["user"] == {"name": "bob", "permissions": []}
        (export,) = data["datalab"]["exports"]
        assert export["name"] == "project-a" and export["ready"] is True
        assert export["http"]["share_url"] == "https://proxy.example.org/share/project-a/"
        assert export["http"]["catalog_url"] == "https://proxy.example.org/api/public/catalog/project-a"
        assert export["s3"]["signing_id"] == "ws-alice.s3.project-a"
        assert "source" not in export
        assert not data["datalab"]["memberships"] and not data["datalab"]["oauth2"]
        assert all("credentials" not in entry for entry in data["datalab"]["connections"])
    workspace.read_secret.assert_not_called()
    assert not requests_mock.called


def test_combined_profile_token_resolves_only_selected_vcluster_and_export(client, proxy_workspace):
    proxy_workspace.claims["resource_access"]["ws-alice"]["roles"] = ["vclusters_vc0_demo", "s3_project-a"]
    response = client.get("/workspaces/ws-alice?resolve_connections=*", headers=proxy_workspace.headers())
    assert response.status_code == 200
    entries = response.json()["datalab"]["connections"]
    assert {entry["name"] for entry in entries if entry.get("credentials")} == {"vclusters.vc0.demo", "project-a"}
    proxy_workspace.read_secret.assert_called_once_with("ws-alice.vclusters.vc0.demo.connection", "workspace")


@pytest.mark.parametrize("claim, offset, status", [("iat", 2, 200), ("iat", 15, 401), ("nbf", 2, 401), ("exp", -1, 401)])
def test_export_token_clock_tolerance_keeps_expiry_and_not_before_strict(client, proxy_workspace, claim, offset, status):
    proxy_workspace.claims[claim] = int(datetime.now(UTC).timestamp()) + offset
    response = client.get("/workspaces/ws-alice?resolve_connections=s3-export:project-a", headers=proxy_workspace.headers())
    assert response.status_code == status
    proxy_workspace.read_secret.assert_not_called()
