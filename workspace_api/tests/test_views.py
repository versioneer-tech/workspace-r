# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import base64
import json
from http import HTTPStatus
from importlib.metadata import version
from types import SimpleNamespace
from unittest import mock

import pytest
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


def test_public_landing_page_links_to_protected_workspaces(client, ui_templates):
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert version("workspace-r") in response.text
    assert 'href="workspaces"' in response.text
    assert client.get("/workspaces", headers={"Accept": "text/html"}).status_code == 401


def test_authenticated_root_shows_landing_page(client, ui_templates):
    response = client.get("/", headers={"Authorization": f"Bearer {_dev_token()}"}, follow_redirects=False)
    assert response.status_code == 200
    assert 'href="workspaces"' in response.text
    assert response.headers["cache-control"] == "no-store"


def test_api_only_root_still_requires_authentication(client, monkeypatch):
    monkeypatch.setattr(views.config, "UI_MODE", "no")
    assert client.get("/").status_code == 401


def test_get_workspace_rejects_invalid_names(client: TestClient) -> None:
    response = client.get("/workspaces/not_a_prefix", headers={"Authorization": f"Bearer {_dev_token()}"})
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


@pytest.mark.parametrize("audience", [None, ["account"]])
def test_get_workspace_rejects_missing_or_wrong_audience(client: TestClient, audience):
    response = client.get(
        "/workspaces/ws-alice",
        headers={"Authorization": f"Bearer {_dev_token(audience=audience)}"},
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


@pytest.mark.parametrize("accept", ["application/json", "text/html"])
@pytest.mark.parametrize(
    "pattern, expected_names",
    [
        (r"^s-[a-z0-9]([-a-z0-9]*[a-z0-9])?$", ["s-alice", "s-bob"]),
        (r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$", ["example", "s-alice", "s-bob", "storage-example"]),
    ],
)
def test_list_workspaces_omits_names_rejected_by_workspace_routes(client, monkeypatch, ui_templates, accept, pattern, expected_names):
    monkeypatch.setattr(views, "WORKSPACE_NAME_PATTERN", pattern)
    storage = mock.Mock(get=mock.Mock(return_value=_storage_list("s-alice", "storage-example")))
    datalab = mock.Mock(get=mock.Mock(return_value=_storage_list("s-bob", "example", "s-invalid.")))
    monkeypatch.setattr(views, "_res_optional", lambda _api, kind: storage if kind == views.KIND_STORAGE else datalab)

    response = client.get("/workspaces", headers={"Authorization": f"Bearer {_dev_token()}", "Accept": accept})

    assert response.status_code == HTTPStatus.OK
    workspaces = _overview_data(response.text)["workspaces"] if accept == "text/html" else response.json()
    assert [workspace["name"] for workspace in workspaces] == expected_names


def test_list_workspaces_html_uses_current_provider_metadata(client, monkeypatch, ui_templates):
    resource = mock.Mock(get=mock.Mock(return_value=_storage_list("ws-alice")))
    monkeypatch.setattr(views, "_res_optional", lambda *_args: resource)
    response = client.get("/workspaces", headers={"Authorization": f"Bearer {_dev_token()}", "Accept": "text/html"})
    assert response.status_code == 200
    assert _overview_data(response.text)["workspaces"] == [{"name": "ws-alice", "url": "http://testserver/workspaces/ws-alice"}]
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("auth_mode, expected_url", [("gateway", "/oauth2/sign_out?rd=%2F"), ("no", "")])
def test_workspace_menu_uses_gateway_logout_only_in_gateway_mode(client, monkeypatch, ui_templates, auth_mode, expected_url):
    monkeypatch.setattr(views.config, "AUTH_MODE", auth_mode)
    monkeypatch.setattr(views.config, "GATEWAY_LOGOUT_URL", "/oauth2/sign_out?rd=%2F")
    monkeypatch.setattr(views, "_res_optional", lambda *_args: None)

    response = client.get("/workspaces", headers={"Authorization": f"Bearer {_dev_token()}", "Accept": "text/html"})

    assert response.status_code == 200
    assert f'const logoutUrl = "{expected_url}";' in response.text


@pytest.mark.parametrize(
    "method, path",
    [
        ("GET", "/workspaces/ws-alice/token"),
        ("POST", "/workspaces/ws-alice/sessions"),
        ("POST", "/workspaces/ws-alice/sessions/" + "0" * 32 + "/token"),
        ("DELETE", "/workspaces/ws-alice/sessions/" + "0" * 32),
    ],
)
def test_removed_token_and_session_routes_require_gateway_auth_and_are_unavailable(client, method, path):
    assert client.request(method, path).status_code == 401
    response = client.request(method, path, headers={"Authorization": f"Bearer {_dev_token()}"})
    assert response.status_code == 404
    paths = client.get("/openapi.json").json()["paths"]
    assert not any("/sessions" in entry or entry.endswith("/token") for entry in paths)


def test_list_workspaces_accepts_profile_tokens_without_general_permissions(client, monkeypatch):
    resource = mock.Mock(get=mock.Mock(return_value=_storage_list("ws-alice", "ws-bob")))
    monkeypatch.setattr(views, "_res_optional", lambda *_args: resource)
    token = _dev_token({"ws-alice": {"roles": ["vclusters_vc0_demo"]}}, audience=["workspace-api", "ws-alice"])
    response = client.get("/workspaces", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert [entry["name"] for entry in response.json()] == ["ws-alice"]
