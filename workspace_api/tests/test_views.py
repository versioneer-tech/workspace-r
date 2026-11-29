# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import base64
import json
from datetime import UTC, datetime
from http import HTTPStatus
from types import SimpleNamespace
from unittest import mock
from urllib.parse import parse_qs

import pytest
from authlib.jose import JsonWebKey, JsonWebToken
from fastapi.testclient import TestClient

from workspace_api import views


def _dev_token(
    resource_access: dict[str, dict[str, list[str]]] | None = None,
    audience: str | list[str] | None = "workspace-api",
) -> str:
    def enc(obj: object) -> str:
        raw = json.dumps(obj, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    if resource_access is None:
        resource_access = {"workspace-api": {"roles": ["admin"]}}

    header = enc({"alg": "none", "typ": "JWT"})
    claims: dict[str, object] = {
        "preferred_username": "test",
        "resource_access": resource_access,
    }
    if audience is not None:
        claims["aud"] = audience

    payload = enc(claims)
    return f"{header}.{payload}."


def test_get_workspace_rejects_invalid_names(client: TestClient) -> None:
    response = client.get("/workspaces/not_a_prefix", headers={"Authorization": f"Bearer {_dev_token()}"})
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


def test_get_workspace_rejects_missing_audience(client: TestClient) -> None:
    response = client.get(
        "/workspaces/ws-alice",
        headers={"Authorization": f"Bearer {_dev_token(audience=None)}"},
    )

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json() == {"detail": "Invalid token audience"}


def test_get_workspace_rejects_wrong_audience(client: TestClient) -> None:
    response = client.get(
        "/workspaces/ws-alice",
        headers={"Authorization": f"Bearer {_dev_token(audience=['account'])}"},
    )

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json() == {"detail": "Invalid token audience"}


def test_get_workspace_rejects_ungranted_workspace(client: TestClient) -> None:
    token = _dev_token({"resource-catalogue": {"roles": ["records_editor"]}})

    response = client.get("/workspaces/ws-alice", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == HTTPStatus.FORBIDDEN


def _storage_list(*names: str) -> SimpleNamespace:
    return SimpleNamespace(items=[SimpleNamespace(metadata=SimpleNamespace(name=name)) for name in names])


def _overview_data(document: str) -> dict:
    encoded = document.split("const overviewData = '", 1)[1].split("';", 1)[0]
    return json.loads(base64.b64decode(encoded))


@pytest.mark.parametrize("admin", [False, True])
def test_list_workspaces_reads_both_providers_and_actual_role_grants(client, monkeypatch, admin):
    storage = mock.Mock(get=mock.Mock(return_value=_storage_list("ws-bob", "ws-alice")))
    datalab = mock.Mock(get=mock.Mock(return_value=_storage_list("ws-alice", "ws-jane")))
    monkeypatch.setattr(views, "_res_optional", lambda _api, kind: storage if kind == views.KIND_STORAGE else datalab)
    token = _dev_token() if admin else _dev_token({"ws-alice": {"roles": ["ws_api"]}, "ws-stale": {"roles": ["ws_admin"]}})
    response = client.get("/workspaces", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    names = ["ws-alice", "ws-bob", "ws-jane"] if admin else ["ws-alice"]
    assert response.json() == [{"name": name, "url": f"http://testserver/workspaces/{name}"} for name in names]


def test_list_workspaces_html_uses_current_provider_metadata(client, monkeypatch, ui_templates):
    resource = mock.Mock(get=mock.Mock(return_value=_storage_list("ws-alice")))
    monkeypatch.setattr(views, "_res_optional", lambda *_args: resource)
    response = client.get("/workspaces", headers={"Authorization": f"Bearer {_dev_token()}", "Accept": "text/html"})
    assert response.status_code == 200
    assert _overview_data(response.text)["workspaces"] == [{"name": "ws-alice", "url": "http://testserver/workspaces/ws-alice"}]
    assert response.headers["cache-control"] == "no-store"


def _encoded_secret_value(raw: str) -> str:
    return base64.b64encode(raw.encode()).decode()


def test_workspace_token_allows_requested_workspace_admin_role(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(views, "_get_cr", lambda *_args, **_kwargs: None)
    token = _dev_token({"ws-bob": {"roles": ["ws_admin"]}})

    response = client.get("/workspaces/ws-bob/token", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["detail"] == "Workspace not found"


def test_workspace_token_rejects_admin_of_different_workspace(client: TestClient) -> None:
    token = _dev_token({"ws-alice": {"roles": ["ws_admin"]}})

    response = client.get("/workspaces/ws-bob/token", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == HTTPStatus.FORBIDDEN


@pytest.fixture
def workspace_oauth(monkeypatch: pytest.MonkeyPatch, requests_mock, token_signing_key) -> SimpleNamespace:
    entry = {
        "name": "ws-bob",
        "type": "client",
        "ready": True,
        "issuerUrl": "https://iam.example.org/realms/workspaces",
        "secretRef": {"name": "published-workspace-client", "namespace": "identity"},
    }
    datalab = SimpleNamespace(status={"oauth2": [entry]})
    monkeypatch.setattr(views, "_get_cr", lambda *_args, **_kwargs: datalab)
    discovery = requests_mock.get(
        "https://iam.example.org/realms/workspaces/.well-known/openid-configuration",
        json={
            "issuer": entry["issuerUrl"],
            "token_endpoint": "https://tokens.example.org/workspaces",
            "jwks_uri": f"{entry['issuerUrl']}/certs",
        },
    )
    requests_mock.get(f"{entry['issuerUrl']}/certs", json={"keys": [token_signing_key.as_dict()]})
    return SimpleNamespace(entry=entry, datalab=datalab, discovery=discovery, key=token_signing_key)


def test_workspace_token_exchanges_workspace_oauth_client_secret(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    requests_mock,
    workspace_oauth: SimpleNamespace,
) -> None:
    monkeypatch.setattr(views.config, "AUTH_AUDIENCE", "workspace-api")

    oauth_secret = SimpleNamespace(
        data={
            "clientSecret": _encoded_secret_value("bob-secret"),
            "attribute.client_secret": _encoded_secret_value("unused-copy"),
            "clientID": _encoded_secret_value("unused-client-id"),
            "certificate": base64.b64encode(b"\xff").decode(),
        },
    )
    read_secret = mock.Mock(return_value=oauth_secret)
    monkeypatch.setattr(views, "fetch_secret", read_secret)

    issued_token = (
        JsonWebToken(["RS256"])
        .encode(
            {"alg": "RS256", "kid": "workspace"},
            {
                "iss": workspace_oauth.entry["issuerUrl"],
                "sub": "service-account-id",
                "aud": ["workspace-api", "ws-bob"],
                "exp": int(datetime.now(UTC).timestamp()) + 300,
                "resource_access": {"ws-bob": {"roles": ["ws_api"]}},
            },
            workspace_oauth.key,
        )
        .decode()
    )
    token_request = requests_mock.post(
        "https://tokens.example.org/workspaces",
        json={
            "access_token": issued_token,
            "token_type": "Bearer",
            "expires_in": 300,
            "refresh_token": "should-not-be-forwarded",
        },
    )
    broker_token = _dev_token({"ws-bob": {"roles": ["ws_admin"]}})

    response = client.get("/workspaces/ws-bob/token", headers={"Authorization": f"Bearer {broker_token}"})

    assert response.status_code == HTTPStatus.OK
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"
    assert response.json() == {
        "access_token": issued_token,
        "token_type": "Bearer",
        "expires_in": 300,
        "scope": None,
    }
    assert token_request.called
    assert workspace_oauth.discovery.called
    read_secret.assert_called_once_with("published-workspace-client", "identity")
    assert token_request.last_request is not None
    basic = token_request.last_request.headers["Authorization"].removeprefix("Basic ")
    assert base64.b64decode(basic).decode() == "ws-bob:bob-secret"
    assert token_request.last_request.text == "grant_type=client_credentials&audience=workspace-api"


def test_workspace_token_rejects_authorization_server_token_without_ws_api_role(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    requests_mock,
    workspace_oauth: SimpleNamespace,
) -> None:
    monkeypatch.setattr(views.config, "AUTH_AUDIENCE", "workspace-api")

    oauth_secret = SimpleNamespace(
        metadata=SimpleNamespace(name="ws-bob-oauth-client"),
        data={
            "clientID": _encoded_secret_value("ws-bob"),
            "clientSecret": _encoded_secret_value("bob-secret"),
        },
    )
    monkeypatch.setattr(views, "fetch_secret", lambda *_args: oauth_secret)
    issued_token = _dev_token({"ws-bob": {"roles": ["ws_access"]}}, audience="workspace-api")
    requests_mock.post("https://tokens.example.org/workspaces", json={"access_token": issued_token, "token_type": "Bearer"})
    broker_token = _dev_token({"ws-bob": {"roles": ["ws_admin"]}})

    response = client.get("/workspaces/ws-bob/token", headers={"Authorization": f"Bearer {broker_token}"})

    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert response.json()["detail"]["error"] == "token_validation_failed"


@pytest.mark.parametrize("state, expected", [("missing", 404), ("not_ready", 503), ("ambiguous", 502)])
def test_workspace_token_requires_one_ready_published_client(
    client: TestClient, workspace_oauth: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, requests_mock, state: str, expected: int
) -> None:
    if state == "missing":
        workspace_oauth.entry["name"] = "catalog-integration"
    elif state == "not_ready":
        workspace_oauth.entry["ready"] = False
    else:
        workspace_oauth.datalab.status["oauth2"].append(dict(workspace_oauth.entry))
    read_secret = mock.Mock()
    monkeypatch.setattr(views, "fetch_secret", read_secret)

    response = client.get(
        "/workspaces/ws-bob/token", headers={"Authorization": f"Bearer {_dev_token({'ws-bob': {'roles': ['ws_admin']}})}"}
    )

    assert response.status_code == expected
    read_secret.assert_not_called()
    assert not requests_mock.called


@pytest.mark.parametrize(
    "metadata",
    [
        {"issuer": "https://other.example.org", "token_endpoint": "https://tokens.example.org/workspaces"},
        {"issuer": "https://iam.example.org/realms/workspaces"},
        {"issuer": "https://iam.example.org/realms/workspaces", "token_endpoint": "http://tokens.example.org/workspaces"},
    ],
)
def test_workspace_token_rejects_invalid_issuer_metadata_before_secret_access(
    client: TestClient, workspace_oauth: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, requests_mock, metadata
) -> None:
    requests_mock.get("https://iam.example.org/realms/workspaces/.well-known/openid-configuration", json=metadata)
    read_secret = mock.Mock()
    monkeypatch.setattr(views, "fetch_secret", read_secret)

    response = client.get(
        "/workspaces/ws-bob/token", headers={"Authorization": f"Bearer {_dev_token({'ws-bob': {'roles': ['ws_admin']}})}"}
    )

    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert response.json()["detail"]["error"] == "oauth_discovery_invalid"
    read_secret.assert_not_called()


def test_workspace_token_does_not_follow_discovery_redirects(
    client: TestClient, workspace_oauth: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, requests_mock
) -> None:
    requests_mock.get(
        "https://iam.example.org/realms/workspaces/.well-known/openid-configuration",
        status_code=302,
        headers={"Location": "https://other.example.org/discovery"},
    )
    read_secret = mock.Mock()
    monkeypatch.setattr(views, "fetch_secret", read_secret)

    response = client.get(
        "/workspaces/ws-bob/token", headers={"Authorization": f"Bearer {_dev_token({'ws-bob': {'roles': ['ws_admin']}})}"}
    )

    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert len(requests_mock.request_history) == 1
    read_secret.assert_not_called()


@pytest.mark.parametrize(
    "data",
    [
        {"attribute.client_secret": _encoded_secret_value("test-value"), "client_secret": _encoded_secret_value("other-value")},
        {"oauth-client.json": _encoded_secret_value(json.dumps({"clientSecret": "test-value"}))},
        {"clientSecret": "invalid base64"},
        {"clientSecret": _encoded_secret_value(" ")},
    ],
)
def test_workspace_token_requires_client_secret_field(
    client: TestClient, workspace_oauth: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, requests_mock, data: dict[str, str]
) -> None:
    monkeypatch.setattr(
        views,
        "fetch_secret",
        lambda *_args: SimpleNamespace(data=data),
    )

    response = client.get(
        "/workspaces/ws-bob/token", headers={"Authorization": f"Bearer {_dev_token({'ws-bob': {'roles': ['ws_admin']}})}"}
    )

    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert response.json()["detail"]["error"] == "oauth_client_secret_invalid"
    assert all(request.method == "GET" for request in requests_mock.request_history)


def test_workspace_token_requires_a_reported_token_type(
    client: TestClient, workspace_oauth: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, requests_mock
) -> None:
    monkeypatch.setattr(views, "fetch_secret", lambda *_args: SimpleNamespace(data={"clientSecret": _encoded_secret_value("test-value")}))
    requests_mock.post(
        "https://tokens.example.org/workspaces",
        json={"access_token": _dev_token({"ws-bob": {"roles": ["ws_api"]}})},
    )

    response = client.get(
        "/workspaces/ws-bob/token", headers={"Authorization": f"Bearer {_dev_token({'ws-bob': {'roles': ['ws_admin']}})}"}
    )

    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert response.json()["detail"]["error"] == "token_validation_failed"


def _signed_exchange_token(exchange: SimpleNamespace, claims: dict | None = None) -> str:
    return JsonWebToken(["RS256"]).encode({"alg": "RS256", "kid": "workspace"}, claims or exchange.claims, exchange.key).decode()


@pytest.fixture
def workspace_exchange(
    workspace_oauth: SimpleNamespace, token_signing_key, monkeypatch: pytest.MonkeyPatch, requests_mock
) -> SimpleNamespace:
    scope = "ws-bob:vclusters_vc0_namespace-demo"
    role = "vclusters_vc0_namespace-demo"
    workspace_oauth.datalab.spec = {
        "vclusters": {
            "vc0": {
                "groups": [
                    {"name": "namespace-demo", "namespace": "demo", "role": "edit"},
                    {"name": "cluster-admin", "namespace": "*", "role": "cluster-admin"},
                ]
            },
            "vc1": {"groups": [{"name": "analysis", "namespace": "analysis", "role": "view"}]},
        }
    }
    workspace_oauth.datalab.status["connections"] = [
        {"type": "vcluster", "instance": "vc0", "group": "namespace-demo", "targetNamespace": "demo", "role": "edit", "ready": True},
        {"type": "vcluster", "instance": "vc1", "group": "analysis", "targetNamespace": "analysis", "role": "view", "ready": True},
    ]
    issuer = workspace_oauth.entry["issuerUrl"]
    requests_mock.get(
        f"{issuer}/.well-known/openid-configuration",
        json={"issuer": issuer, "token_endpoint": "https://tokens.example.org/workspaces", "jwks_uri": f"{issuer}/certs"},
    )
    requests_mock.get(f"{issuer}/certs", json={"keys": [token_signing_key.as_dict()]})
    read_secret = mock.Mock(return_value=SimpleNamespace(data={"clientSecret": _encoded_secret_value("bob-secret")}))
    monkeypatch.setattr(views, "fetch_secret", read_secret)
    claims = {
        "iss": issuer,
        "sub": "workspace-user",
        "aud": ["workspace-api", "ws-bob"],
        "exp": int(datetime.now(UTC).timestamp()) + 300,
        "scope": f"profile email {scope}",
        "resource_access": {"ws-bob": {"roles": ["ws_api", role]}},
    }
    caller = {**claims, "resource_access": {"ws-bob": {"roles": ["ws_admin", "ws_api", role, "vclusters_vc1_analysis"]}}}
    exchange = SimpleNamespace(key=token_signing_key, claims=claims, caller=caller, scope=scope, role=role, read_secret=read_secret)
    exchange.subject_token = _signed_exchange_token(exchange, caller)
    exchange.access_token = _signed_exchange_token(exchange)
    exchange.response = {
        "access_token": exchange.access_token,
        "token_type": "Bearer",
        "expires_in": 300,
        "scope": claims["scope"],
        "refresh_token": "must-not-be-forwarded",
    }
    exchange.endpoint = requests_mock.post("https://tokens.example.org/workspaces", json=exchange.response)
    return exchange


def test_workspace_token_exchanges_original_user_token_for_selected_profiles(
    client: TestClient, workspace_exchange: SimpleNamespace
) -> None:
    exchange = workspace_exchange
    response = client.get(
        "/workspaces/ws-bob/token", params={"scope": exchange.scope}, headers={"Authorization": f"Bearer {exchange.subject_token}"}
    )

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {name: exchange.response[name] for name in ("access_token", "token_type", "expires_in", "scope")}
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"
    exchange.read_secret.assert_called_once_with("published-workspace-client", "identity")
    sent = exchange.endpoint.last_request
    assert sent is not None
    assert sent.qs == {}
    assert base64.b64decode(sent.headers["Authorization"].removeprefix("Basic ")).decode() == "ws-bob:bob-secret"
    assert parse_qs(sent.text) == {
        "grant_type": ["urn:ietf:params:oauth:grant-type:token-exchange"],
        "subject_token": [exchange.subject_token],
        "subject_token_type": ["urn:ietf:params:oauth:token-type:access_token"],
        "requested_token_type": ["urn:ietf:params:oauth:token-type:access_token"],
        "scope": [exchange.scope],
        "audience": ["workspace-api", "ws-bob"],
    }


@pytest.mark.parametrize(
    "scope",
    [
        "",
        "  ",
        "ws-bob:interactive",
        "ws-bob:vclusters_vc0_cluster-admin",
        "ws-other:vclusters_vc0_namespace-demo",
        "vclusters_vc0_namespace-demo",
    ],
)
def test_workspace_exchange_rejects_unconfigured_scopes_before_credentials(
    client: TestClient, workspace_exchange: SimpleNamespace, requests_mock, scope: str
) -> None:
    exchange = workspace_exchange
    response = client.get(
        "/workspaces/ws-bob/token", params={"scope": scope}, headers={"Authorization": f"Bearer {exchange.subject_token}"}
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["detail"]["error"] == "invalid_scope"
    exchange.read_secret.assert_not_called()
    assert not requests_mock.called


def test_workspace_exchange_rejects_removed_profile(
    client: TestClient, workspace_exchange: SimpleNamespace, workspace_oauth: SimpleNamespace, requests_mock
) -> None:
    workspace_oauth.datalab.spec["vclusters"]["vc0"]["groups"] = []
    exchange = workspace_exchange
    response = client.get(
        "/workspaces/ws-bob/token", params={"scope": exchange.scope}, headers={"Authorization": f"Bearer {exchange.subject_token}"}
    )
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    exchange.read_secret.assert_not_called()
    assert not requests_mock.called


@pytest.mark.parametrize(
    "claims",
    [
        {"resource_access": {"workspace-api": {"roles": ["admin"]}}},
        {"resource_access": {"ws-bob": {"roles": ["ws_admin", "vclusters_vc0_namespace-demo"]}}},
        {"resource_access": {"ws-bob": {"roles": ["ws_admin", "ws_api"]}}},
        {"resource_access": {"ws-bob": {"roles": ["ws_access", "ws_api", "vclusters_vc0_namespace-demo"]}}},
        {"iss": "https://other.example.org/realms/workspaces"},
        {"sub": ""},
        {"aud": ["workspace-api"]},
    ],
)
def test_workspace_exchange_requires_issuance_permission_and_caller_grants(
    client: TestClient, workspace_exchange: SimpleNamespace, requests_mock, claims: dict
) -> None:
    exchange = workspace_exchange
    subject_token = _signed_exchange_token(exchange, {**exchange.caller, **claims})
    response = client.get(
        "/workspaces/ws-bob/token", params={"scope": exchange.scope}, headers={"Authorization": f"Bearer {subject_token}"}
    )

    assert response.status_code == HTTPStatus.FORBIDDEN
    exchange.read_secret.assert_not_called()
    assert not requests_mock.called


def test_workspace_exchange_accepts_own_client_subject_and_multiple_profiles(
    client: TestClient, workspace_exchange: SimpleNamespace, requests_mock
) -> None:
    exchange = workspace_exchange
    scopes = f"{exchange.scope} ws-bob:vclusters_vc1_analysis"
    claims = {
        **exchange.claims,
        "scope": scopes,
        "resource_access": {"ws-bob": {"roles": ["ws_api", exchange.role, "vclusters_vc1_analysis"]}},
    }
    issued = _signed_exchange_token(exchange, claims)
    requests_mock.post("https://tokens.example.org/workspaces", json={**exchange.response, "access_token": issued, "scope": scopes})
    caller = _signed_exchange_token(exchange, {**exchange.caller, "aud": ["workspace-api"], "azp": "ws-bob"})

    response = client.get(
        "/workspaces/ws-bob/token", params={"scope": f"{scopes} {exchange.scope}"}, headers={"Authorization": f"Bearer {caller}"}
    )

    assert response.status_code == HTTPStatus.OK
    assert response.json()["access_token"] == issued


@pytest.mark.parametrize(
    "claims",
    [
        {"iss": "https://other.example.org/realms/workspaces"},
        {"sub": "another-user"},
        {"sub": "service-account-ws-bob"},
        {"exp": 1},
        {"exp": None},
        {"typ": "ID"},
        {"typ": "Refresh"},
        {"aud": ["workspace-api"]},
        {"nbf": 4102444800},
        {"aud": ["workspace-api"]},
        {"aud": ["workspace-api", "ws-bob", "ws-other"]},
        {"scope": "ws-bob:interactive"},
        {"scope": "ws-bob:vclusters_vc0_namespace-demo offline_access"},
        {"resource_access": {"ws-bob": {"roles": ["ws_api"]}}},
        {"resource_access": {"ws-bob": {"roles": ["ws_api", "vclusters_vc0_namespace-demo", "ws_admin"]}}},
        {"resource_access": {"ws-bob": {"roles": ["ws_api", "vclusters_vc0_namespace-demo", "vclusters_vc0_cluster-admin"]}}},
        {"resource_access": {"ws-bob": {"roles": ["ws_api", "vclusters_vc0_namespace-demo", "vclusters_vc1_analysis"]}}},
        {"resource_access": {"ws-bob": {"roles": ["ws_api", "vclusters_vc0_namespace-demo"]}, "workspace-api": {"roles": ["admin"]}}},
        {"realm_access": {"roles": ["realm-admin"]}},
        {"authorization": {"permissions": [{"rsname": "another-service"}]}},
    ],
)
def test_workspace_exchange_rejects_invalid_or_excessive_token_claims(
    client: TestClient, workspace_exchange: SimpleNamespace, requests_mock, claims: dict
) -> None:
    exchange = workspace_exchange
    issued = _signed_exchange_token(exchange, {**exchange.claims, **claims})
    requests_mock.post("https://tokens.example.org/workspaces", json={**exchange.response, "access_token": issued})

    response = client.get(
        "/workspaces/ws-bob/token", params={"scope": exchange.scope}, headers={"Authorization": f"Bearer {exchange.subject_token}"}
    )

    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert response.json()["detail"]["error"] == "token_validation_failed"
    assert issued not in response.text


@pytest.mark.parametrize("signed", [False, True])
def test_workspace_exchange_requires_issuer_signature(
    client: TestClient, workspace_exchange: SimpleNamespace, requests_mock, signed: bool
) -> None:
    exchange = workspace_exchange
    if signed:
        other_key = JsonWebKey.generate_key("RSA", 2048, options={"kid": "workspace"}, is_private=True)
        issued = JsonWebToken(["RS256"]).encode({"alg": "RS256", "kid": "workspace"}, exchange.claims, other_key).decode()
    else:
        issued = _dev_token({"ws-bob": {"roles": ["ws_api", exchange.role]}}, audience=["workspace-api", "ws-bob"])
    requests_mock.post("https://tokens.example.org/workspaces", json={**exchange.response, "access_token": issued})

    response = client.get(
        "/workspaces/ws-bob/token", params={"scope": exchange.scope}, headers={"Authorization": f"Bearer {exchange.subject_token}"}
    )
    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert response.json()["detail"]["error"] == "token_validation_failed"


def test_workspace_exchange_requires_requested_scope_in_response(
    client: TestClient, workspace_exchange: SimpleNamespace, requests_mock
) -> None:
    exchange = workspace_exchange
    requests_mock.post("https://tokens.example.org/workspaces", json={**exchange.response, "scope": "profile email"})
    response = client.get(
        "/workspaces/ws-bob/token", params={"scope": exchange.scope}, headers={"Authorization": f"Bearer {exchange.subject_token}"}
    )
    assert response.status_code == HTTPStatus.BAD_GATEWAY


@pytest.mark.parametrize("uri", [None, "http://iam.example.org/certs"])
def test_workspace_exchange_requires_https_signing_keys_before_credentials(
    client: TestClient, workspace_exchange: SimpleNamespace, requests_mock, uri: str | None
) -> None:
    exchange = workspace_exchange
    issuer = exchange.claims["iss"]
    requests_mock.get(
        f"{issuer}/.well-known/openid-configuration",
        json={"issuer": issuer, "token_endpoint": "https://tokens.example.org/workspaces", "jwks_uri": uri},
    )
    response = client.get(
        "/workspaces/ws-bob/token", params={"scope": exchange.scope}, headers={"Authorization": f"Bearer {exchange.subject_token}"}
    )
    assert response.status_code == HTTPStatus.BAD_GATEWAY
    exchange.read_secret.assert_not_called()
    assert not exchange.endpoint.called


def test_workspace_broker_rejects_service_account_token_with_additional_roles(
    client: TestClient, workspace_exchange: SimpleNamespace, requests_mock
) -> None:
    exchange = workspace_exchange
    response = client.get("/workspaces/ws-bob/token", headers={"Authorization": f"Bearer {exchange.subject_token}"})
    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert response.json()["detail"]["error"] == "token_validation_failed"


@pytest.mark.parametrize("failure", ["redirect", "unavailable", "invalid_json", "empty_keys"])
def test_workspace_exchange_stops_when_signing_keys_are_unavailable(
    client: TestClient, workspace_exchange: SimpleNamespace, requests_mock, failure: str
) -> None:
    exchange = workspace_exchange
    responses: dict[str, dict[str, object]] = {
        "redirect": {"status_code": 302, "headers": {"Location": "https://other.example.org/certs"}},
        "unavailable": {"status_code": 503},
        "invalid_json": {"text": "not JSON"},
        "empty_keys": {"json": {"keys": []}},
    }
    requests_mock.get(f"{exchange.claims['iss']}/certs", **responses[failure])

    response = client.get(
        "/workspaces/ws-bob/token", params={"scope": exchange.scope}, headers={"Authorization": f"Bearer {exchange.subject_token}"}
    )

    assert response.status_code == HTTPStatus.BAD_GATEWAY
    exchange.read_secret.assert_not_called()
    assert not exchange.endpoint.called
    assert len(requests_mock.request_history) == 2


@pytest.mark.parametrize("change", ["missing", "preparing", "namespace", "role"])
def test_exchange_requires_current_published_ready_profile(
    client: TestClient, workspace_exchange: SimpleNamespace, workspace_oauth: SimpleNamespace, change: str
) -> None:
    entries = workspace_oauth.datalab.status["connections"]
    if change == "missing":
        entries.clear()
    elif change == "preparing":
        entries[0]["ready"] = False
    elif change == "namespace":
        entries[0]["targetNamespace"] = "old-demo"
    else:
        entries[0]["role"] = "admin"
    response = client.get(
        "/workspaces/ws-bob/token",
        params={"scope": workspace_exchange.scope},
        headers={"Authorization": f"Bearer {workspace_exchange.subject_token}"},
    )
    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "vcluster_profile_not_ready"
    workspace_exchange.read_secret.assert_not_called()
    assert not workspace_exchange.endpoint.called


@pytest.mark.parametrize("roles", [[], ["ws_access"], ["ws_api"], ["ws_access", "ws_api"], ["vclusters_vc0_namespace-demo"]])
@pytest.mark.parametrize("scope", [None, "ws_api", "ws-bob:vclusters_vc0_namespace-demo"])
def test_global_admin_cannot_issue_tokens_without_actual_workspace_admin(client, monkeypatch, roles, scope):
    read = mock.Mock()
    monkeypatch.setattr(views, "_get_cr", read)
    token = _dev_token({"workspace-api": {"roles": ["admin"]}, "ws-bob": {"roles": roles}})
    response = client.get(
        "/workspaces/ws-bob/token", params={"scope": scope} if scope is not None else {}, headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 403
    read.assert_not_called()


def test_ws_api_option_exchanges_subject_without_requesting_an_oauth_ws_api_scope(client, workspace_exchange, requests_mock):
    exchange = workspace_exchange
    claims = {**exchange.claims, "scope": "basic profile email", "resource_access": {"ws-bob": {"roles": ["ws_api"]}}}
    issued = _signed_exchange_token(exchange, claims)
    requests_mock.post(
        "https://tokens.example.org/workspaces", json={**exchange.response, "access_token": issued, "scope": claims["scope"]}
    )
    response = client.get("/workspaces/ws-bob/token?scope=ws_api", headers={"Authorization": f"Bearer {exchange.subject_token}"})
    assert response.status_code == 200
    assert response.json()["access_token"] == issued
    assert "refresh_token" not in response.json()
    sent = requests_mock.last_request
    form = parse_qs(sent.text)
    assert form["grant_type"] == ["urn:ietf:params:oauth:grant-type:token-exchange"]
    assert form["subject_token"] == [exchange.subject_token]
    assert form["scope"] == ["basic profile email"]
    assert "ws_api" not in form["scope"][0].split()


@pytest.fixture
def s3_exchange(workspace_exchange, workspace_oauth, requests_mock):
    exchange = workspace_exchange
    workspace_oauth.datalab.spec["s3"] = {"exports": {"project-a": {"source": {"bucket": "test-data"}}}}
    workspace_oauth.datalab.status["s3"] = {
        "endpoint": "https://s3.example.org",
        "ready": True,
        "profiles": [
            {
                "name": "project-a",
                "role": "s3_project-a",
                "scope": "ws-bob:s3_project-a",
                "accessKeyId": "ws-bob.s3.project-a",
                "bucket": "project-a",
                "ready": True,
            }
        ],
    }
    exchange.caller["resource_access"]["ws-bob"]["roles"].append("s3_project-a")
    exchange.subject_token = _signed_exchange_token(exchange, exchange.caller)
    return exchange


@pytest.mark.parametrize("with_vcluster", [False, True])
def test_exchange_selects_s3_exports_and_preserves_exact_caller_privileges(client, s3_exchange, requests_mock, with_vcluster):
    exchange = s3_exchange
    scopes = ["ws-bob:s3_project-a", *([exchange.scope] if with_vcluster else [])]
    roles = ["ws_api", "s3_project-a", *([exchange.role] if with_vcluster else [])]
    claims = {**exchange.claims, "scope": " ".join(scopes), "resource_access": {"ws-bob": {"roles": roles}}}
    issued = _signed_exchange_token(exchange, claims)
    requests_mock.post(
        "https://tokens.example.org/workspaces", json={**exchange.response, "access_token": issued, "scope": claims["scope"]}
    )
    response = client.get(
        "/workspaces/ws-bob/token", params={"scope": " ".join(scopes)}, headers={"Authorization": f"Bearer {exchange.subject_token}"}
    )
    assert response.status_code == 200
    assert response.json()["access_token"] == issued
    assert "refresh_token" not in response.json()
    assert set(parse_qs(requests_mock.last_request.text)["scope"][0].split()) == set(scopes)
    assert response.headers["cache-control"] == "no-store"


def test_s3_exchange_requires_the_callers_export_grant_before_secret_reads(client, s3_exchange):
    exchange = s3_exchange
    exchange.caller["resource_access"]["ws-bob"]["roles"].remove("s3_project-a")
    token = _signed_exchange_token(exchange, exchange.caller)
    response = client.get("/workspaces/ws-bob/token?scope=ws-bob:s3_project-a", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403
    exchange.read_secret.assert_not_called()
    assert not exchange.endpoint.called


@pytest.mark.parametrize("change, status", [("removed", 422), ("ready", 503), ("scope", 503), ("accessKeyId", 503)])
def test_s3_exchange_requires_a_current_ready_export(client, s3_exchange, workspace_oauth, change, status):
    if change == "removed":
        workspace_oauth.datalab.spec["s3"]["exports"].clear()
    else:
        workspace_oauth.datalab.status["s3"]["profiles"][0][change] = False if change == "ready" else "other"
    response = client.get(
        "/workspaces/ws-bob/token?scope=ws-bob:s3_project-a", headers={"Authorization": f"Bearer {s3_exchange.subject_token}"}
    )
    assert response.status_code == status
    s3_exchange.read_secret.assert_not_called()
    assert not s3_exchange.endpoint.called


def test_pure_api_exchange_rejects_unrequested_s3_privileges(client, s3_exchange, requests_mock):
    exchange = s3_exchange
    claims = {**exchange.claims, "scope": "basic", "resource_access": {"ws-bob": {"roles": ["ws_api", "s3_project-a"]}}}
    requests_mock.post(
        "https://tokens.example.org/workspaces",
        json={**exchange.response, "access_token": _signed_exchange_token(exchange, claims), "scope": "basic"},
    )
    response = client.get("/workspaces/ws-bob/token?scope=ws_api", headers={"Authorization": f"Bearer {exchange.subject_token}"})
    assert response.status_code == 502
    assert response.json()["detail"]["error"] == "token_validation_failed"


@pytest.mark.parametrize(
    "claims",
    [
        {"resource_access": {"ws-bob": {"roles": ["ws_admin"]}}},
        {"resource_access": {"workspace-api": {"roles": ["admin"]}, "ws-bob": {"roles": ["ws_api"]}}},
    ],
)
def test_pure_ws_api_exchange_requires_both_workspace_roles(client, workspace_exchange, requests_mock, claims):
    exchange = workspace_exchange
    caller = _signed_exchange_token(exchange, {**exchange.caller, **claims})
    response = client.get("/workspaces/ws-bob/token?scope=ws_api", headers={"Authorization": f"Bearer {caller}"})
    assert response.status_code == 403
    exchange.read_secret.assert_not_called()
    assert not requests_mock.called


@pytest.mark.parametrize("scope", [None, "ws_api"])
@pytest.mark.parametrize(
    "change",
    [
        {"iss": "https://wrong.example.org"},
        {"exp": 1},
        {"exp": None},
        {"typ": "ID"},
        {"typ": "Refresh"},
        {"aud": ["workspace-api"]},
        {"aud": ["ws-bob"]},
        {"resource_access": {"ws-bob": {"roles": ["ws_api", "ws_admin"]}}},
        {"resource_access": {"ws-bob": {"roles": ["ws_api", "ws_access"]}}},
        {"resource_access": {"ws-bob": {"roles": ["ws_api", "vclusters_vc0_cluster-admin"]}}},
        {"resource_access": {"ws-bob": {"roles": ["ws_api", "vclusters_vc0_namespace-demo"]}}},
        {"resource_access": {"ws-bob": {"roles": ["ws_api"]}, "workspace-api": {"roles": ["admin"]}}},
        {"scope": "ws-bob:interactive"},
        {"scope": "offline_access"},
        {"realm_access": {"roles": ["admin"]}},
        {"groups": ["/admins"]},
        {"roles": ["admin"]},
        {"permissions": ["admin"]},
    ],
)
def test_all_issuance_flows_validate_signed_output_and_exact_privileges(client, workspace_exchange, requests_mock, scope, change):
    exchange = workspace_exchange
    claims = {**exchange.claims, "scope": "basic profile email", "resource_access": {"ws-bob": {"roles": ["ws_api"]}}, **change}
    issued = _signed_exchange_token(exchange, claims)
    requests_mock.post(
        "https://tokens.example.org/workspaces", json={**exchange.response, "access_token": issued, "scope": claims["scope"]}
    )
    response = client.get(
        "/workspaces/ws-bob/token",
        params={"scope": scope} if scope is not None else {},
        headers={"Authorization": f"Bearer {exchange.subject_token}"},
    )
    assert response.status_code == 502
    assert response.json()["detail"]["error"] == "token_validation_failed"


@pytest.mark.parametrize("scope", [None, "ws_api"])
def test_all_issuance_flows_reject_unsigned_tokens(client, workspace_exchange, requests_mock, scope):
    exchange = workspace_exchange
    unsigned = _dev_token({"ws-bob": {"roles": ["ws_api"]}}, audience=["workspace-api", "ws-bob"])
    requests_mock.post("https://tokens.example.org/workspaces", json={**exchange.response, "access_token": unsigned, "scope": "basic"})
    response = client.get(
        "/workspaces/ws-bob/token",
        params={"scope": scope} if scope is not None else {},
        headers={"Authorization": f"Bearer {exchange.subject_token}"},
    )
    assert response.status_code == 502


@pytest.mark.parametrize("scope", [None, "ws_api"])
@pytest.mark.parametrize(
    "change, expected_status",
    [
        ({"iat": 1}, 200),
        ({"iat": 5}, 200),
        ({"iat": 6}, 502),
        ({"exp": -1}, 502),
        ({"exp": 0}, 502),
        ({"nbf": 1}, 502),
    ],
)
def test_issued_at_clock_tolerance_keeps_expiry_and_not_before_strict(
    client, workspace_exchange, requests_mock, monkeypatch, scope, change, expected_status
):
    now = 2_000_000_000
    monkeypatch.setattr(views, "datetime", SimpleNamespace(now=lambda _tz: datetime.fromtimestamp(now, UTC)))
    exchange = workspace_exchange
    claims = {
        **exchange.claims,
        "exp": now + 60,
        "scope": "basic profile email",
        "resource_access": {"ws-bob": {"roles": ["ws_api"]}},
        **{name: now + offset for name, offset in change.items()},
    }
    requests_mock.post(
        "https://tokens.example.org/workspaces",
        json={**exchange.response, "access_token": _signed_exchange_token(exchange, claims), "scope": claims["scope"]},
    )
    response = client.get(
        "/workspaces/ws-bob/token",
        params={"scope": scope} if scope is not None else {},
        headers={"Authorization": f"Bearer {exchange.subject_token}"},
    )
    assert response.status_code == expected_status
