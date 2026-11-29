# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest
from kubernetes import client as k8s
from kubernetes.client.rest import ApiException

from workspace_api import views
from workspace_api.tests.test_views import _dev_token
from workspace_api.volumes import REMOVALS_ANNOTATION, VolumeRemoval, removal_resources

BINDING = {"name": "data", "target": {"namespace": "applications", "name": "files"}}


def headers(role="ws_admin"):
    return {"Authorization": f"Bearer {_dev_token({'ws-alice': {'roles': [role]}})}"}


def apply_changes(resource, changes):
    assert changes[0]["op"] == "test"
    assert changes[0]["path"] == "/metadata/resourceVersion"
    if changes[0]["value"] != resource.metadata.resourceVersion:
        raise ApiException(status=409)
    for change in changes[1:]:
        if change["path"] == "/metadata/annotations":
            resource.metadata.annotations = change["value"]
            continue
        target = resource.spec
        parts = change["path"].split("/")[2:]
        for part in parts[:-1]:
            target = target[part]
        target[parts[-1]] = deepcopy(change["value"])
    resource.metadata.resourceVersion = str(int(resource.metadata.resourceVersion) + 1)
    resource.metadata.generation += 1


@pytest.fixture
def volume_api(monkeypatch):
    resource = SimpleNamespace(
        metadata=SimpleNamespace(
            name="ws-alice", uid="test-datalab", resourceVersion="1", generation=1, annotations={"example.org/note": "keep"}
        ),
        spec={
            "users": ["alice"],
            "volumes": {"data": {"storage": "2Gi", "backups": True}, "other": {"storage": "1Gi"}},
            "vclusters": {"vc0": {"groups": [], "secretBindings": [{"type": "postgres", "name": "pg0"}], "storage": "5Gi"}, "vc1": {}},
        },
        status={
            "volumes": [
                {"name": name, "pvcRef": {"namespace": "ws-alice", "name": "volume-" + name}, "phase": "Pending"}
                for name in ("data", "other")
            ],
            "conditions": [{"type": "Synced", "status": "True", "observedGeneration": 1}],
        },
    )
    lock = threading.Lock()
    barrier = None
    api = mock.Mock()
    api.get.side_effect = lambda **_kwargs: deepcopy(resource)

    def patch(**kwargs: Any) -> None:
        if barrier:
            barrier.wait(timeout=10)
        with lock:
            apply_changes(resource, kwargs["body"])

    api.patch.side_effect = patch
    pending_objects = set()
    orphan_objects = []
    objects = mock.Mock()

    def objects_get(*, namespace, name=None, label_selector=None) -> Any:
        assert namespace == "workspace"
        if name:
            if name in pending_objects:
                return {"metadata": {"name": name, "deletionTimestamp": "2026-11-29T10:00:00Z"}}
            raise ApiException(status=404)
        assert label_selector.startswith("datalabs.versioneer.at/volume-binding=")
        return SimpleNamespace(items=orphan_objects)

    objects.get.side_effect = objects_get
    core = mock.Mock()
    core.list_namespaced_pod.return_value = k8s.V1PodList(items=[])
    admission = mock.Mock()
    admission.read_mutating_admission_policy.side_effect = ApiException(status=404)
    admission.read_mutating_admission_policy_binding.side_effect = ApiException(status=404)
    monkeypatch.setattr(views, "_res_optional", lambda _api, kind: api if kind == "Datalab" else objects if kind == "Object" else None)
    monkeypatch.setattr(views, "_available_store_types", lambda _available: [])
    monkeypatch.setattr(views, "current_namespace", lambda: "workspace")
    monkeypatch.setattr(k8s, "CoreV1Api", lambda: core)
    monkeypatch.setattr(k8s, "AdmissionregistrationV1Api", lambda: admission)

    def race() -> None:
        nonlocal barrier
        barrier = threading.Barrier(2)

    return SimpleNamespace(
        api=api,
        resource=resource,
        objects=objects,
        pending=pending_objects,
        orphans=orphan_objects,
        core=core,
        admission=admission,
        race=race,
    )


def bind(client, instance="vc0", binding=None):
    return client.post(f"/workspaces/ws-alice/vclusters/{instance}/volume-bindings", json=binding or BINDING, headers=headers())


def management(client):
    response = client.get("/workspaces/ws-alice?view=management&resolve_connections=none", headers=headers())
    assert response.status_code == 200, response.text
    return response.json()["datalab"]


def test_pending_host_pvc_can_be_bound_and_other_settings_are_kept(client, volume_api):
    original = deepcopy(volume_api.resource.spec)
    response = bind(client)
    assert response.status_code == 201, response.text
    assert response.json() == BINDING
    assert volume_api.resource.spec["vclusters"]["vc0"] == {**original["vclusters"]["vc0"], "volumeBindings": [BINDING]}
    assert volume_api.resource.spec["volumes"] == original["volumes"]
    assert volume_api.resource.metadata.annotations == {"example.org/note": "keep"}
    row = management(client)["volumes"][0]
    assert row["binding_state"] == "bound"
    assert row["binding"] == {"instance": "vc0", "target": BINDING["target"]}


def test_volume_cannot_bind_twice_even_to_another_cluster(client, volume_api):
    assert bind(client).status_code == 201
    volume_api.api.patch.reset_mock()
    assert bind(client, "vc1").status_code == 409
    assert bind(client).status_code == 409
    volume_api.api.patch.assert_not_called()


def test_parallel_binding_requests_have_one_winner(client, volume_api):
    volume_api.race()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(bind, client, instance) for instance in ("vc0", "vc1")]
        assert sorted(future.result().status_code for future in futures) == [201, 409]
    assert sum(len(settings.get("volumeBindings", [])) for settings in volume_api.resource.spec["vclusters"].values()) == 1


def test_target_pvc_cannot_be_reused_by_another_volume(client, volume_api):
    assert bind(client).status_code == 201
    assert bind(client, binding={**BINDING, "name": "other"}).status_code == 409


def test_removal_stays_reserved_until_reconciliation_objects_policies_and_consumers_clear(client, volume_api):
    assert bind(client).status_code == 201
    result = client.delete("/workspaces/ws-alice/vclusters/vc0/volume-bindings/data", headers=headers())
    assert result.status_code == 202
    saved = json.loads(volume_api.resource.metadata.annotations[REMOVALS_ANNOTATION])["data"]
    assert saved == {"instance": "vc0", "target": BINDING["target"], "generation": volume_api.resource.metadata.generation}
    assert volume_api.resource.spec["vclusters"]["vc0"]["volumeBindings"] == []
    assert management(client)["volumes"][0]["binding_state"] == "removing"
    assert bind(client, "vc1").status_code == 409
    objects, _policy = removal_resources("ws-alice", "data", VolumeRemoval.model_validate(saved))
    volume_api.resource.status["conditions"][0]["observedGeneration"] = volume_api.resource.metadata.generation
    volume_api.pending.add(objects[0])
    assert bind(client, "vc1").status_code == 409
    volume_api.pending.clear()
    volume_api.admission.read_mutating_admission_policy_binding.side_effect = None
    volume_api.admission.read_mutating_admission_policy_binding.return_value = object()
    assert bind(client, "vc1").status_code == 409
    volume_api.admission.read_mutating_admission_policy_binding.side_effect = ApiException(status=404)
    volume_api.core.list_namespaced_pod.return_value = k8s.V1PodList(
        items=[
            k8s.V1Pod(
                spec=k8s.V1PodSpec(
                    containers=[],
                    volumes=[
                        k8s.V1Volume(name="data", persistent_volume_claim=k8s.V1PersistentVolumeClaimVolumeSource(claim_name="volume-data"))
                    ],
                )
            )
        ]
    )
    assert bind(client, "vc1").status_code == 409
    volume_api.core.list_namespaced_pod.return_value = k8s.V1PodList(items=[])
    assert management(client)["volumes"][0]["binding_state"] == "available"
    assert bind(client, "vc1").status_code == 201
    assert REMOVALS_ANNOTATION not in volume_api.resource.metadata.annotations
    assert volume_api.resource.metadata.annotations["example.org/note"] == "keep"


@pytest.mark.parametrize("failure", ["objects", "pods", "policy", "generation", "annotations"])
def test_cleanup_fails_closed_when_evidence_is_unavailable(client, volume_api, failure):
    assert bind(client).status_code == 201
    assert client.delete("/workspaces/ws-alice/vclusters/vc0/volume-bindings/data", headers=headers()).status_code == 202
    volume_api.resource.status["conditions"][0]["observedGeneration"] = volume_api.resource.metadata.generation
    if failure == "objects":
        volume_api.objects.get.side_effect = ApiException(status=403)
    elif failure == "pods":
        volume_api.core.list_namespaced_pod.side_effect = ApiException(status=500)
    elif failure == "policy":
        volume_api.admission.read_mutating_admission_policy.side_effect = ApiException(status=403)
    elif failure == "generation":
        volume_api.resource.status["conditions"][0].pop("observedGeneration")
    else:
        volume_api.resource.metadata.annotations[REMOVALS_ANNOTATION] = "invalid"
    assert bind(client, "vc1").status_code in (409, 503)
    assert REMOVALS_ANNOTATION in volume_api.resource.metadata.annotations


def test_lingering_objects_from_this_datalab_block_binding(client, volume_api):
    volume_api.orphans.append({"metadata": {"ownerReferences": [{"uid": "another-datalab"}]}})
    assert management(client)["volumes"][0]["binding_state"] == "available"
    volume_api.orphans.append({"metadata": {"ownerReferences": [{"uid": "test-datalab"}]}})
    assert bind(client).status_code == 409


@pytest.mark.parametrize("role", ["ws_access", "ws_api"])
def test_binding_and_volume_mutations_require_management_permission(client, volume_api, role):
    for method, path, payload in (
        ("POST", "/workspaces/ws-alice/volumes", {"name": "new", "storage": "1Gi"}),
        ("POST", "/workspaces/ws-alice/vclusters/vc0/volume-bindings", BINDING),
        ("DELETE", "/workspaces/ws-alice/vclusters/vc0/volume-bindings/data", None),
    ):
        assert client.request(method, path, json=payload, headers=headers(role)).status_code == 403
    volume_api.api.get.assert_not_called()


def test_volume_creation_preserves_existing_declarations_and_waits_for_status(client, volume_api):
    response = client.post("/workspaces/ws-alice/volumes", json={"name": "new", "storage": "500Mi", "backups": False}, headers=headers())
    assert response.status_code == 201
    assert set(volume_api.resource.spec["volumes"]) == {"data", "other", "new"}
    assert next(row for row in management(client)["volumes"] if row["name"] == "new")["binding_state"] == "pending"
    assert bind(client, binding={**BINDING, "name": "new"}).status_code == 409
    assert client.post("/workspaces/ws-alice/volumes", json={"name": "new", "storage": "1Gi"}, headers=headers()).status_code == 409


def test_normal_reads_use_published_volume_status_without_cluster_inventory(client, volume_api):
    volume_api.resource.spec["volumes"]["unpublished"] = {"storage": "5Gi"}
    response = client.get("/workspaces/ws-alice?resolve_connections=none", headers=headers("ws_access"))
    assert response.status_code == 200
    assert [row["name"] for row in response.json()["datalab"]["volumes"]] == ["data", "other"]
    assert all("storage" not in row for row in response.json()["datalab"]["volumes"])
    volume_api.objects.get.assert_not_called()
    volume_api.core.list_namespaced_pod.assert_not_called()
    response = client.get("/workspaces/ws-alice?view=management&resolve_connections=none", headers=headers("ws_api"))
    assert response.json()["datalab"]["volumes"] == []


@pytest.mark.parametrize(
    "binding",
    [
        {**BINDING, "target": {"namespace": "kube-system", "name": "files"}},
        {**BINDING, "target": {"namespace": "apps", "name": "bad_name"}},
        {**BINDING, "name": "1data"},
    ],
)
def test_invalid_bindings_are_rejected_before_cluster_reads(client, volume_api, binding):
    assert bind(client, binding=binding).status_code == 422
    volume_api.api.get.assert_not_called()


def test_a_different_volume_cannot_reuse_a_target_during_removal(client, volume_api):
    assert bind(client).status_code == 201
    assert client.delete("/workspaces/ws-alice/vclusters/vc0/volume-bindings/data", headers=headers()).status_code == 202
    replacement = {**BINDING, "name": "other"}
    assert bind(client, binding=replacement).status_code == 409
    assert "data" in json.loads(volume_api.resource.metadata.annotations[REMOVALS_ANNOTATION])
    volume_api.resource.status["conditions"][0]["observedGeneration"] = volume_api.resource.metadata.generation
    assert bind(client, binding=replacement).status_code == 201
    assert REMOVALS_ANNOTATION not in volume_api.resource.metadata.annotations
    assert volume_api.resource.spec["vclusters"]["vc0"]["volumeBindings"] == [replacement]
