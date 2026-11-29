# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from workspace_api import app, config, views


@pytest.mark.parametrize("mode", ["gateway", "no"])
def test_startup_accepts_supported_auth_modes(monkeypatch, mode):
    monkeypatch.setattr(config, "AUTH_MODE", mode)
    monkeypatch.setattr(config, "STORES", "")
    load_config = Mock()
    monkeypatch.setattr(views.k8s_config, "load_kube_config", load_config)
    monkeypatch.setattr(views.k8s_config, "load_incluster_config", Mock(side_effect=AssertionError("Unexpected fallback")))

    with TestClient(app) as client:
        assert client.get("/probe").status_code == 200

    load_config.assert_called_once_with()


@pytest.mark.parametrize("mode", ["proxy", "", "GATEWAY", " gateway ", "unknown"])
def test_startup_rejects_unsupported_auth_modes_before_cluster_access(monkeypatch, mode):
    monkeypatch.setattr(config, "AUTH_MODE", mode)
    load_config = Mock(side_effect=AssertionError("Unexpected cluster access"))
    load_incluster_config = Mock(side_effect=AssertionError("Unexpected cluster access"))
    monkeypatch.setattr(views.k8s_config, "load_kube_config", load_config)
    monkeypatch.setattr(views.k8s_config, "load_incluster_config", load_incluster_config)

    with pytest.raises(ValueError, match="AUTH_MODE must be 'gateway' or 'no'"), TestClient(app):
        pass

    load_config.assert_not_called()
    load_incluster_config.assert_not_called()
