# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

"""Check the saved image with synthetic cluster data and no network access."""

import base64
import json
import subprocess
import time
import urllib.request
from types import SimpleNamespace

from fastapi.testclient import TestClient

from workspace_api import app, views


def main() -> None:
    server = subprocess.Popen(["gunicorn", "--config", "/etc/gunicorn.conf.py", "--workers", "1", "--bind", "127.0.0.1:8181"])
    try:
        for attempt in range(120):
            try:
                with urllib.request.urlopen("http://127.0.0.1:8181/probe", timeout=1) as response:
                    if response.status == 200:
                        break
            except OSError:
                if attempt == 119 or server.poll() is not None:
                    raise
                time.sleep(0.5)
    finally:
        server.terminate()
        server.wait(timeout=10)
    with TestClient(app) as client:
        assert client.get("/probe").status_code == 200
        assert client.get("/").status_code == 200
        assert client.get("/status").status_code == 401
        assert client.get("/workspaces").status_code == 401
        assert client.get("/ui/management/").status_code == 200
        claims = {"aud": "workspace-api", "resource_access": {"workspace-api": {"roles": ["admin"]}}}
        payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        # Synthetic claims stand in for the gateway inside this network-isolated check.
        headers = {"Authorization": "Bearer e30." + payload + "."}
        original = views._res_optional
        try:
            views._res_optional = lambda *_args: SimpleNamespace(
                get=lambda **_kwargs: SimpleNamespace(items=[SimpleNamespace(metadata=SimpleNamespace(name="test-workspace"))])
            )
            response = client.get("/workspaces", headers=headers)
            assert response.status_code == 200
            assert [item["name"] for item in response.json()] == ["test-workspace"]
        finally:
            views._res_optional = original


if __name__ == "__main__":
    main()
