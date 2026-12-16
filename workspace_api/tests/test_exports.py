# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

from copy import deepcopy
from types import SimpleNamespace
from unittest import mock

import pytest
from kubernetes.client.rest import ApiException

from workspace_api import views
from workspace_api.tests.test_vclusters import _headers


@pytest.fixture
def export_api(monkeypatch):
    api = mock.Mock()
    api.get.return_value = SimpleNamespace(
        metadata=SimpleNamespace(resourceVersion="12"),
        spec={
            "users": ["alice"],
            "s3": {
                "exports": {
                    "imagery": {
                        "source": {"bucket": "source-data", "prefix": "scenes/"},
                        "public": False,
                    }
                }
            },
        },
        status={
            "exports": [
                {
                    "name": "imagery",
                    "public": False,
                    "ready": True,
                    "http": {"ready": True, "shareUrl": "https://data.example.org/share/imagery/"},
                    "s3": {
                        "ready": True,
                        "endpointUrl": "https://data.example.org",
                        "bucket": "imagery",
                        "signingId": "ws-alice.s3.imagery",
                        "region": "storage-region",
                    },
                }
            ]
        },
    )
    monkeypatch.setattr(views, "_res_optional", lambda _version, kind: api if kind == views.KIND_DATALAB else None)
    monkeypatch.setattr(views, "current_namespace", lambda: "workspace")
    monkeypatch.setattr(views, "fetch_secret", mock.Mock(side_effect=AssertionError("Export metadata needs no Secret reads")))
    return api


def test_export_reads_use_status_and_management_adds_declared_sources(client, export_api):
    resource = export_api.get.return_value
    resource.spec["s3"]["exports"]["imagery"]["catalogName"] = "catalogs/imagery.parquet"
    resource.spec["s3"]["exports"]["pending"] = {"source": {"bucket": "another-bucket"}, "public": True}
    for management in (False, True):
        response = client.get(
            f"/workspaces/ws-alice?resolve_connections=none&view={'management' if management else 'status'}", headers=_headers()
        )
        assert response.status_code == 200
        data = response.json()["datalab"]
        assert data["exports"][0]["s3"]["region"] == "storage-region"
        assert ("source" in data["exports"][0]) is management
        assert ("catalog_name" in data["exports"][0]) is management
        assert "catalog_url" not in data["exports"][0]["http"]
        assert len(data["exports"]) == (2 if management else 1)
        if management:
            assert data["exports"][0]["catalog_name"] == "catalogs/imagery.parquet"
            assert data["exports"][1]["catalog_name"] == ""
            assert data["exports"][1]["state"] == "preparing"
            assert data["resource_version"] == "12"


@pytest.mark.parametrize("public", [False, True])
def test_create_export_keeps_other_exports_and_waits_for_status(client, export_api, public):
    resource = export_api.get.return_value
    original = deepcopy(resource.spec)
    body = {"name": "new-export", "public": public, "source": {"bucket": "new-source", "prefix": "selected/"}}
    response = client.post("/workspaces/ws-alice/exports", headers=_headers(), json=body)
    assert response.status_code == 201
    assert response.json()["state"] == "preparing"
    assert response.json()["ready"] is False
    assert response.json()["catalog_name"] == ""
    patch = export_api.patch.call_args.kwargs
    assert patch["body"][0] == {"op": "test", "path": "/metadata/resourceVersion", "value": "12"}
    assert patch["body"][1] == {
        "op": "add",
        "path": "/spec/s3",
        "value": {
            "exports": {**original["s3"]["exports"], "new-export": {"source": body["source"], "public": public, "catalogName": ""}},
        },
    }
    assert resource.spec == original


@pytest.mark.parametrize("catalog_name", ["", "catalogs/imagery.parquet"])
def test_create_export_writes_the_catalog_name_to_the_provider_field(client, export_api, catalog_name):
    response = client.post(
        "/workspaces/ws-alice/exports",
        headers=_headers(),
        json={"name": "new-export", "source": {"bucket": "source-data"}, "catalog_name": catalog_name},
    )
    assert response.status_code == 201
    assert response.json()["catalog_name"] == catalog_name
    assert "http" not in response.json()
    declaration = export_api.patch.call_args.kwargs["body"][1]["value"]["exports"]["new-export"]
    assert declaration["catalogName"] == catalog_name
    assert "catalog_name" not in declaration


@pytest.mark.parametrize("role", ["ws_access", "ws_api", "s3_imagery"])
def test_export_creation_requires_management_permission(client, export_api, role):
    headers = _headers(role)
    assert (
        client.post(
            "/workspaces/ws-alice/exports", headers=headers, json={"name": "new-export", "source": {"bucket": "source-data"}}
        ).status_code
        == 403
    )
    export_api.get.assert_not_called()
    export_api.patch.assert_not_called()


@pytest.mark.parametrize("role", ["ws_access", "ws_api", "s3_imagery"])
def test_export_removal_requires_management_permission(client, export_api, role):
    headers = _headers(role)
    response = client.request(
        "DELETE", "/workspaces/ws-alice/exports/imagery", headers=headers, json={"confirmation_name": "imagery", "resource_version": "12"}
    )
    assert response.status_code == 403
    export_api.get.assert_not_called()
    export_api.patch.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"name": "api"},
        {"name": "a"},
        {"name": "Uppercase"},
        {"name": "x" * 41},
        {"source": {"bucket": "127.0.0.1"}},
        {"source": {"bucket": "source-data", "prefix": "../private/"}},
        {"source": {"bucket": "source-data", "prefix": "/private/"}},
        {"source": {"bucket": "source-data", "prefix": "missing-slash"}},
        {"source": {"bucket": "source-data", "prefix": "two//parts/"}},
        {"source": {"bucket": "source-data", "prefix": "é" * 512 + "/"}},
        {"public": "true"},
        {"catalog_name": None},
        {"catalog_name": True},
        {"catalog_name": 1},
        {"catalog_name": ["catalog.parquet"]},
    ],
)
def test_invalid_export_declarations_are_rejected(client, export_api, change):
    response = client.post(
        "/workspaces/ws-alice/exports", headers=_headers(), json={"name": "new-export", "source": {"bucket": "source-data"}, **change}
    )
    assert response.status_code == 422
    export_api.patch.assert_not_called()


def test_create_handles_missing_settings_duplicates_limits_and_conflicts(client, export_api):
    resource = export_api.get.return_value
    body = {"name": "new-export", "source": {"bucket": "source-data"}}
    resource.spec.pop("s3")
    assert client.post("/workspaces/ws-alice/exports", headers=_headers(), json=body).status_code == 201
    resource.spec["s3"] = {"exports": {body["name"]: {"source": body["source"]}}}
    assert client.post("/workspaces/ws-alice/exports", headers=_headers(), json=body).status_code == 409
    resource.spec["s3"]["exports"] = {f"export-{index}": {"source": body["source"]} for index in range(20)}
    assert client.post("/workspaces/ws-alice/exports", headers=_headers(), json=body).status_code == 422
    resource.spec["s3"]["exports"] = {}
    export_api.patch.side_effect = ApiException(status=422)
    assert client.post("/workspaces/ws-alice/exports", headers=_headers(), json=body).status_code == 409


@pytest.mark.parametrize(
    "confirmation, version, expected", [("", "12", 422), ("other", "12", 422), ("imagery", "11", 409), ("imagery", "12", 204)]
)
def test_remove_requires_exact_name_and_current_version(client, export_api, confirmation, version, expected):
    original = deepcopy(export_api.get.return_value.spec)
    response = client.request(
        "DELETE",
        "/workspaces/ws-alice/exports/imagery",
        headers=_headers(),
        json={"confirmation_name": confirmation, "resource_version": version},
    )
    assert response.status_code == expected
    if expected == 204:
        assert export_api.patch.call_args.kwargs["body"][1] == {"op": "add", "path": "/spec/s3", "value": {"exports": {}}}
        assert export_api.get.return_value.spec == original
    else:
        export_api.patch.assert_not_called()


def test_removing_export_disables_stale_access_and_name_reuse(client, export_api):
    export_api.get.return_value.spec["s3"]["exports"].clear()
    response = client.get("/workspaces/ws-alice?resolve_connections=none&view=management", headers=_headers())
    entry = response.json()["datalab"]["exports"][0]
    assert entry["state"] == "removing"
    assert entry["ready"] is False
    assert "s3" not in entry and "http" not in entry
    response = client.post(
        "/workspaces/ws-alice/exports", headers=_headers(), json={"name": "imagery", "source": {"bucket": "another-source"}}
    )
    assert response.status_code == 409
    export_api.patch.assert_not_called()


def test_public_export_is_usable_without_export_role_or_credentials(client, export_api):
    resource = export_api.get.return_value
    resource.spec["s3"]["exports"]["imagery"]["public"] = True
    resource.status["exports"][0]["public"] = True
    resource.status["exports"][0]["s3"].pop("signingId")
    response = client.get("/workspaces/ws-alice?resolve_connections=s3-export:imagery", headers=_headers("ws_access"))
    assert response.status_code == 200
    entry = response.json()["datalab"]["connections"][0]
    assert entry["public"] is True and entry["ready"] is True
    assert "credentials" not in entry and "signing_id" not in entry
    views.fetch_secret.assert_not_called()
