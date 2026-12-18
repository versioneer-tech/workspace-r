# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import base64
import configparser
import hashlib
import io
import json
import os
import shlex
import subprocess
import sys
import time
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from workspace_api import export_credentials, views
from workspace_api.exports import AWS_EXPORT_CONFIG_PATH, aws_export_config
from workspace_api.tests.test_views import _dev_token

ISSUER = "https://iam.example.org/realms/workspaces"
SIGNING_ID = "ws-alice.s3.imagery"


def token_for(**overrides: Any) -> str:
    claims = {
        "resource_access": {"ws-alice": {"roles": ["s3_imagery"]}},
        "aud": "ws-alice",
        "iss": ISSUER,
        "exp": int(time.time()) + 300,
        **overrides,
    }
    return "test." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".test"


def run_profile(profile: str, **environment: str) -> subprocess.CompletedProcess[str]:
    config = configparser.RawConfigParser()
    config.read_string(profile)
    command = shlex.split(config["profile datalab-exports"]["credential_process"])
    path = os.pathsep.join((str(Path(sys.executable).parent), os.defpath))
    return subprocess.run(  # noqa: S603
        command, env={"PATH": path, **environment}, capture_output=True, text=True, check=False, start_new_session=True, timeout=10
    )


def test_profile_menu_download_is_available_without_workspace_membership(client: TestClient, ui_templates, monkeypatch, tmp_path) -> None:
    data = {
        "iam": {
            "issuerURL": ISSUER,
            "exportLoginClientId": "eoapi",
            "s3ExportsScopeRef": {"name": "test-s3-exports"},
            "internalURL": "https://internal.example.org",
        },
    }
    environment = mock.Mock()
    environment.get.return_value = SimpleNamespace(items=[{"data": data}, {"data": data}])
    workspaces = mock.Mock()
    workspaces.get.return_value = SimpleNamespace(items=[])
    monkeypatch.setattr(views, "_res_optional", lambda _api, kind: environment if kind == views.KIND_ENVIRONMENT else workspaces)
    headers = {"Authorization": f"Bearer {_dev_token({})}"}

    page = client.get("/workspaces", headers={**headers, "Accept": "text/html"})
    assert page.status_code == 200
    assert f'const awsExportConfigUrl = "{AWS_EXPORT_CONFIG_PATH}";' in page.text
    assert client.get(AWS_EXPORT_CONFIG_PATH).status_code == 401
    download = client.get(AWS_EXPORT_CONFIG_PATH, headers=headers)
    assert download.status_code == 200
    assert download.headers["content-disposition"] == 'attachment; filename="test.exports.awsconfig"'
    assert download.headers["cache-control"] == "no-store"
    environment.get.assert_called_once_with(label_selector=views.DATALAB_ENVIRONMENT_LABEL)
    assert "eoapi" in download.text and "internal.example.org" not in download.text
    config = configparser.RawConfigParser()
    config.read_string(download.text)
    assert config["profile datalab-exports"]["region"] == "not.set"
    assert config["profile datalab-exports"]["endpoint_url"].endswith(".invalid")

    path = tmp_path / "access token"
    expiry = int(time.time()) + 300
    token = token_for(exp=expiry, aud=["workspace-api", "ws-alice"])
    path.write_text(token)
    result = run_profile(download.text, DATALAB_ACCESS_TOKEN_FILE=str(path), DATALAB_S3_AUTH_MODE="token", DATALAB_S3_SIGNING_ID=SIGNING_ID)
    assert result.returncode == 0, result.stderr
    credentials = json.loads(result.stdout)
    assert credentials["Version"] == 1
    assert credentials["AccessKeyId"] == credentials["SecretAccessKey"] == SIGNING_ID
    assert credentials["SessionToken"] == token
    assert datetime.fromisoformat(credentials["Expiration"]).timestamp() == expiry


@pytest.mark.parametrize(
    "claims",
    [
        {"exp": 1},
        {"iss": "https://other.example.org"},
        {"aud": "workspace-api"},
        {"resource_access": {"ws-alice": {"roles": ["s3_other"]}}},
        {"resource_access": {"ws-alice": {"roles": ["s3_imagery", "s3_other"]}}},
        {"resource_access": {"ws-alice": {"roles": ["s3_imagery", "ws_admin"]}}},
    ],
)
def test_delegated_token_requires_the_exact_export(tmp_path, claims) -> None:
    path = tmp_path / "access token"
    token = token_for(**claims)
    path.write_text(token)
    unused_cache = tmp_path / "cache"
    result = run_profile(
        aws_export_config(ISSUER, "eoapi"),
        DATALAB_ACCESS_TOKEN_FILE=str(path),
        DATALAB_S3_AUTH_MODE="token",
        DATALAB_S3_SIGNING_ID=SIGNING_ID,
        DATALAB_S3_CACHE_DIR=str(unused_cache),
    )
    assert result.returncode == 1 and not result.stdout
    assert token not in result.stderr
    assert not unused_cache.exists()


def test_public_client_reuses_and_refreshes_login_across_exports(monkeypatch, tmp_path) -> None:
    cache = tmp_path / "cache"
    terminal = io.StringIO()
    monkeypatch.setattr(export_credentials, "settings", {"issuer": ISSUER, "clientId": "eoapi"})
    monkeypatch.setattr(export_credentials, "cache_path", lambda: cache)
    monkeypatch.setattr(export_credentials, "login_terminal", lambda: nullcontext(terminal))
    clock = mock.Mock(return_value=int(time.time()))
    monkeypatch.setattr(export_credentials, "time", SimpleNamespace(time=clock, monotonic=time.monotonic, sleep=lambda _: None))
    challenge = ""
    grants: list[str] = []
    refresh = "test-refresh"

    def request(url: str, form: dict[str, str] | None = None) -> dict[str, Any]:
        nonlocal challenge
        if form is None:
            return {"issuer": ISSUER, "token_endpoint": "mock/token", "device_authorization_endpoint": "mock/device"}
        assert form["client_id"] == "eoapi"
        assert "client_secret" not in form
        if url == "mock/device":
            assert form["scope"] == "openid s3_exports"
            assert form["code_challenge_method"] == "S256"
            challenge = form["code_challenge"]
            return {"device_code": "test-device", "user_code": "TEST-CODE", "verification_uri": ISSUER, "expires_in": 20}
        grants.append(form["grant_type"])
        if form["grant_type"] == "refresh_token":
            assert form["refresh_token"] == refresh
        else:
            assert form["device_code"] == "test-device"
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == challenge
        token = token_for(
            exp=clock() + 300,
            aud=["ws-alice", "ws-bob"],
            resource_access={"ws-alice": {"roles": ["s3_imagery", "s3_maps"]}, "ws-bob": {"roles": ["s3_imagery"]}},
        )
        return {"access_token": token, "expires_in": 120, "refresh_token": refresh}

    monkeypatch.setattr(export_credentials, "request_json", request)
    initial = export_credentials.get_token("device", "ws-alice", "imagery")
    assert "TEST-CODE" in terminal.getvalue()
    saved_file = next(cache.glob("*.json"))
    notice = f"Saved S3 token cache to {str(saved_file)!r}."
    assert terminal.getvalue().count(notice) == 1
    assert export_credentials.get_token("device", "ws-alice", "maps") == initial
    assert export_credentials.get_token("device", "ws-bob", "imagery") == initial
    assert terminal.getvalue().count(notice) == 1
    assert grants == ["urn:ietf:params:oauth:grant-type:device_code"]
    clock.return_value += 100
    renewed = export_credentials.get_token("device", "ws-bob", "imagery")
    assert renewed[1] > initial[1]
    assert grants[-1] == "refresh_token"
    assert terminal.getvalue().count(notice) == 2
    assert initial[0] not in terminal.getvalue()
    assert renewed[0] not in terminal.getvalue()
    assert refresh not in terminal.getvalue()
    assert cache.stat().st_mode & 0o777 == 0o700
    assert len(list(cache.glob("*.json"))) == 1
    for path in cache.iterdir():
        assert path.stat().st_mode & 0o777 == 0o600


def test_service_account_uses_the_export_workspace_as_client(monkeypatch, tmp_path, capsys) -> None:
    secret_file = tmp_path / "client-secret"
    secret_file.write_text("test-client-secret")
    monkeypatch.setenv("DATALAB_CLIENT_SECRET_FILE", str(secret_file))
    monkeypatch.setattr(export_credentials, "settings", {"issuer": ISSUER, "clientId": "eoapi"})
    monkeypatch.setattr(export_credentials, "cache_path", lambda: tmp_path / "cache")
    monkeypatch.setattr(export_credentials, "login_terminal", mock.Mock(side_effect=export_credentials.CommandError("No terminal")))
    monkeypatch.setattr(export_credentials, "discover", lambda: {"token_endpoint": "mock/token"})
    request = mock.Mock(return_value={"access_token": token_for(), "expires_in": 120})
    monkeypatch.setattr(export_credentials, "request_json", request)

    initial = export_credentials.get_token("client-credentials", "ws-alice", "imagery")
    saved_file = next((tmp_path / "cache").glob("*.json"))
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == f"Saved S3 token cache to {str(saved_file)!r}.\n"
    assert export_credentials.get_token("client-credentials", "ws-alice", "imagery") == initial
    assert capsys.readouterr().err == ""
    request.assert_called_once_with(
        "mock/token",
        {
            "client_id": "ws-alice",
            "client_secret": "test-client-secret",
            "grant_type": "client_credentials",
            "scope": "openid ws-alice:s3_imagery",
        },
    )


def test_device_login_stops_without_a_terminal_or_with_an_unprotected_cache(tmp_path) -> None:
    profile = aws_export_config(ISSUER, "eoapi")
    cache = tmp_path / "shared"
    result = run_profile(profile, DATALAB_S3_SIGNING_ID=SIGNING_ID, DATALAB_TOKEN_CACHE_DIR=str(cache))
    assert result.returncode == 1 and not result.stdout
    assert "Device login needs a terminal" in result.stderr
    assert (cache / "s3").is_dir()

    (cache / "s3").chmod(0o755)
    result = run_profile(profile, DATALAB_S3_SIGNING_ID=SIGNING_ID, DATALAB_TOKEN_CACHE_DIR=str(cache))
    assert result.returncode == 1 and not result.stdout
    assert "0700" in result.stderr
