# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

# ruff: noqa: INP001, S101, S105, S603

"""Exercise the downloaded AWS config with synthetic credentials."""

import base64
import configparser
import io
import json
import os
import re
import shlex
import subprocess
import sys
import time
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import patch


def token_for(roles: list[str], expires: float) -> str:
    claims = {
        "resource_access": {"ws-alice": {"roles": roles}},
        "aud": "ws-alice",
        "iss": "https://iam.example.org/realms/workspaces",
        "exp": expires,
    }
    return "test." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".test"


def run_config(command: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    path = os.pathsep.join((str(Path(sys.executable).parent), os.defpath))
    return subprocess.run(command, env={"PATH": path, **env}, capture_output=True, text=True, check=False, start_new_session=True)


def test_token_profile(folder: Path, command: list[str]) -> None:
    env = {
        "DATALAB_S3_AUTH_MODE": "token",
        "DATALAB_ACCESS_TOKEN_FILE": str(folder / "token"),
        "DATALAB_S3_CACHE_DIR": str(folder / "unused-cache"),
    }
    token = token_for(["s3_imagery"], time.time() + 300)
    (folder / "token").write_text(token)
    result = run_config(command, env)
    assert result.returncode == 0, result.stderr
    credentials = json.loads(result.stdout)
    assert credentials["Version"] == 1
    assert credentials["AccessKeyId"] == credentials["SecretAccessKey"] == "ws-alice.s3.imagery"
    assert credentials["SessionToken"] == token and credentials["Expiration"]
    assert not (folder / "unused-cache").exists()
    (folder / "token").write_text(token_for(["s3_imagery", "ws_admin"], time.time() + 300))
    rejected = run_config(command, env)
    assert rejected.returncode == 1 and not rejected.stdout
    assert "only the selected" in rejected.stderr


def test_device_and_service(folder: Path, module: dict[str, Any]) -> None:
    get_token = module["get_token"]
    env = {"XDG_CACHE_HOME": str(folder / "cache")}
    grants: list[str] = []
    current_time = [1_900_000_000.0]
    terminal = io.StringIO()

    def response(url: str, form: dict[str, str] | None = None) -> dict[str, object]:
        if form is None:
            return {"issuer": module["settings"]["issuer"], "token_endpoint": "mock/token", "device_authorization_endpoint": "mock/device"}
        assert form["client_secret"] == "test-client-secret"
        if url == "mock/device":
            assert form["scope"] == "openid ws-alice:s3_imagery"
            return {
                "device_code": "test-device",
                "user_code": "TEST-CODE",
                "verification_uri": "https://iam.example.org/verify",
                "expires_in": 20,
                "interval": 1,
            }
        grant = form["grant_type"]
        grants.append(grant)
        if grant == "refresh_token":
            assert form["refresh_token"] == "test-refresh"
        if grant == "client_credentials":
            assert form["scope"] == "openid ws-alice:s3_imagery"
        return {"access_token": token_for(["s3_imagery"], current_time[0] + 300), "expires_in": 120, "refresh_token": "test-refresh"}

    with (
        patch.object(os, "environ", env),
        patch.dict(module, {"request_json": response, "login_terminal": lambda: nullcontext(terminal)}),
        patch.object(time, "time", side_effect=lambda: current_time[0]),
        patch.object(time, "sleep"),
        patch.object(module["getpass"], "getpass", return_value="test-client-secret"),
    ):
        initial = get_token("device")
        assert "TEST-CODE" in terminal.getvalue()
        cache = folder / "cache/datalab/s3"
        assert not list(cache.glob("client-*"))
        assert initial == get_token("device")
        env["DATALAB_S3_STORE_CLIENT_SECRET"] = "1"
        current_time[0] += 100
        assert get_token("device")[1] > initial[1]
        secret_file = folder / "client-secret"
        secret_file.write_text("test-client-secret")
        env["DATALAB_CLIENT_SECRET_FILE"] = str(secret_file)
        get_token("client-credentials")
        assert grants == [
            "urn:ietf:params:oauth:grant-type:device_code",
            "refresh_token",
            "client_credentials",
        ]
        assert cache.stat().st_mode & 0o777 == 0o700
        token_files = list(cache.glob("*.json"))
        assert len(token_files) == 3
        assert all(file.stat().st_mode & 0o777 == 0o600 for file in token_files)
        cached_tokens = [json.loads(file.read_text()) for file in token_files if not file.name.startswith("client-")]
        assert sum("refresh_token" in cached for cached in cached_tokens) == 1

    with patch.object(os, "environ", {"DATALAB_TOKEN_CACHE_DIR": str(folder / "oidc")}):
        assert module["cache_path"]() == folder / "oidc/s3"
    with patch.object(os, "environ", {"DATALAB_S3_CACHE_DIR": str(folder / "custom")}):
        assert module["cache_path"]() == folder / "custom"


if __name__ == "__main__":
    config = Path(sys.argv[1])
    parser = configparser.RawConfigParser()
    parser.read(config)
    assert parser["default"]["region"] == "test-region"
    assert parser["services datalab-s3"]["s3"].endswith("endpoint_url = https://data.example.org")
    credential_command = shlex.split(parser["default"]["credential_process"])
    assert credential_command[:3] == ["python3", "-I", "-c"]
    encoded = re.search(r"b64decode\('([A-Za-z0-9+/=]+)'\)", credential_command[3])
    assert encoded is not None
    script = base64.b64decode(encoded[1])
    assert b"test-excluded-secret" not in script
    module: dict[str, Any] = {"__name__": "test_download"}
    exec(compile(script, "aws-config", "exec"), module)  # noqa: S102
    test_token_profile(config.parent, credential_command)
    test_device_and_service(config.parent, module)
    failure = run_config(credential_command, {"DATALAB_S3_CACHE_DIR": str(config.parent / "noninteractive")})
    assert failure.returncode == 1 and not failure.stdout
    assert "Device login needs a terminal" in failure.stderr
