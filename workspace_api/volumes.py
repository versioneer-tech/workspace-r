# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import hashlib
import json
from collections.abc import Callable, Mapping
from functools import cached_property, partial
from typing import Any

from fastapi import HTTPException
from kubernetes import client
from kubernetes.client.rest import ApiException
from pydantic import Field, TypeAdapter, ValidationError

from .models import Volume, VolumeBackup, VolumeBindingLocation

REMOVALS_ANNOTATION = "workspace-api.versioneer.at/volume-binding-removals"
OBJECT_API = "kubernetes.m.crossplane.io/v1alpha1"


class VolumeRemoval(VolumeBindingLocation):
    generation: int = Field(gt=0)


def field(value: Any, name: str, default: Any = None) -> Any:
    return value.get(name, default) if isinstance(value, Mapping) else getattr(value, name, default)


def mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return value.to_dict() if hasattr(value, "to_dict") else {}


def removals(datalab: Any) -> dict[str, VolumeRemoval]:
    raw = field(field(datalab, "metadata"), "annotations", {}) or {}
    try:
        return TypeAdapter(dict[str, VolumeRemoval]).validate_json(raw.get(REMOVALS_ANNOTATION, "{}"))
    except (ValueError, TypeError, ValidationError) as error:
        raise HTTPException(status_code=503, detail="Volume binding removal records are invalid") from error


def resource_name(*parts: str) -> str:
    # Match provider-datalab's names, including boundaries between components.
    name = "-".join(parts)
    if len(name) <= 63 and all("-" not in part for part in parts):
        return name
    digest = hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:10]
    return name[:52].rstrip("-") + "-" + digest


def removal_resources(workspace: str, name: str, removal: VolumeRemoval) -> tuple[list[str], str]:
    target_id = hashlib.sha256(json.dumps(removal.target.model_dump(), sort_keys=True).encode()).hexdigest()[:10]
    suffix = "volume-binding-" + name + "-" + target_id
    objects = [
        resource_name("vcluster", workspace, removal.instance, "access", suffix + ending)
        for ending in ("-pv", "-pvc", "-claim-policy", "-claim-policy-binding")
    ]
    objects.extend(
        resource_name("vcluster", workspace, removal.instance, suffix + ending) for ending in ("-mount-policy", "-mount-policy-binding")
    )
    policy = resource_name("datalab-volume", workspace, removal.instance, name, target_id, "mount")
    return objects, policy


def _absent(read: Callable[[], Any]) -> bool:
    try:
        read()
    except ApiException as error:
        if error.status == 404:
            return True
        raise
    return False


class VolumeInventory:
    def __init__(self, datalab: Any, namespace: str, objects: Callable[[], Any]) -> None:
        self.datalab = datalab
        self.namespace = namespace
        self.objects = objects
        self.spec = mapping(field(datalab, "spec"))
        self.status = mapping(field(datalab, "status"))
        self.pods: dict[str, Any] = {}

    @cached_property
    def removing(self) -> dict[str, VolumeRemoval]:
        return removals(self.datalab)

    def locations(self, name: str) -> list[VolumeBindingLocation]:
        return [
            VolumeBindingLocation(instance=instance, target=binding["target"])
            for instance, settings in (self.spec.get("vclusters") or {}).items()
            for binding in settings.get("volumeBindings") or []
            if binding.get("name") == name
        ]

    def volumes(self, *, management: bool) -> list[Volume]:
        published = {entry["name"]: entry for entry in self.status.get("volumes") or [] if isinstance(entry, dict) and entry.get("name")}
        declarations = self.spec.get("volumes") or {}
        names = declarations if management else published
        result = []
        for name in sorted(names):
            entry = published.get(name) or {}
            backup = entry.get("backup") or {}
            volume = Volume(
                name=name,
                phase=entry.get("phase"),
                backup=VolumeBackup(ready_snapshots=backup.get("readySnapshots", 0), last_successful_time=backup.get("lastSuccessfulTime"))
                if backup
                else None,
            )
            if management:
                declaration = declarations[name]
                volume.storage = declaration.get("storage")
                volume.backups = declaration.get("backups", False)
                self.availability(volume, entry)
            result.append(volume)
        return result

    def availability(self, volume: Volume, published: dict[str, Any]) -> None:
        locations = self.locations(volume.name)
        if locations:
            volume.binding = locations[0]
            volume.binding_state = "bound" if len(locations) == 1 else "unavailable"
            volume.binding_message = "Binding is configured" if len(locations) == 1 else "Volume has duplicate bindings"
            return
        removal = self.removing.get(volume.name)
        if removal:
            volume.binding = VolumeBindingLocation(instance=removal.instance, target=removal.target)
            volume.binding_state = "removing"
        try:
            message = self._unavailable(volume.name, published, removal)
        except (ApiException, HTTPException):
            volume.binding_state = "unavailable"
            volume.binding_message = "Cannot verify binding cleanup; cluster read access is required"
            return
        if message:
            volume.binding_message = message
        else:
            volume.binding = None
            volume.binding_state = "available"

    def require_available(self, name: str) -> None:
        published: dict[str, Any] = next((entry for entry in self.status.get("volumes") or [] if entry.get("name") == name), {})
        volume = Volume(name=name)
        self.availability(volume, published)
        if volume.binding_state != "available":
            raise HTTPException(status_code=409, detail=volume.binding_message or "Volume is not available for binding")

    def _unavailable(self, name: str, published: dict[str, Any], removal: VolumeRemoval | None) -> str | None:
        pvc = published.get("pvcRef") or {}
        if not pvc.get("namespace") or not pvc.get("name"):
            return "Waiting for the provider to publish the host PVC"
        if published.get("phase") == "Lost":
            return "The host PVC is lost"
        if removal:
            if not self._reconciled(removal):
                return "Waiting for the provider to reconcile binding removal"
            if not self._resources_removed(name, removal):
                return "Waiting for the old binding resources to be removed"
        return self._host_unavailable(name, pvc)

    def _host_unavailable(self, name: str, pvc: dict[str, Any]) -> str | None:
        uid = field(field(self.datalab, "metadata"), "uid")
        if not uid:
            raise HTTPException(status_code=503, detail="Datalab UID is missing")
        inventory = self.objects().get(namespace=self.namespace, label_selector=f"datalabs.versioneer.at/volume-binding={name}")
        for item in field(inventory, "items", []):
            if any(field(owner, "uid") == uid for owner in field(field(item, "metadata"), "ownerReferences", []) or []):
                return "Waiting for existing binding resources to be removed"
        if field(field(inventory, "metadata"), "continue"):
            raise HTTPException(status_code=503, detail="Binding inventory is incomplete")
        if pvc["namespace"] not in self.pods:
            self.pods[pvc["namespace"]] = client.CoreV1Api().list_namespaced_pod(namespace=pvc["namespace"])
        pods = self.pods[pvc["namespace"]]
        if mapping(pods.metadata).get("_continue"):
            raise HTTPException(status_code=503, detail="Pod inventory is incomplete")
        for pod in pods.items:
            for volume in (pod.spec.volumes if pod.spec else None) or []:
                claim = volume.persistent_volume_claim
                if claim and claim.claim_name == pvc["name"]:
                    return "Remove the host Pods that still reference this volume"
        return None

    def _reconciled(self, removal: VolumeRemoval) -> bool:
        generation = field(field(self.datalab, "metadata"), "generation")
        if not isinstance(generation, int) or generation < removal.generation:
            return False
        return any(
            condition.get("type") == "Synced"
            and condition.get("status") == "True"
            and isinstance(condition.get("observedGeneration"), int)
            and condition["observedGeneration"] >= generation
            for condition in self.status.get("conditions") or []
        )

    def _resources_removed(self, name: str, removal: VolumeRemoval) -> bool:
        workspace = field(field(self.datalab, "metadata"), "name")
        objects, policy = removal_resources(workspace, name, removal)
        if any(not _absent(partial(self.objects().get, name=key, namespace=self.namespace)) for key in objects):
            return False
        admission = client.AdmissionregistrationV1Api()
        return _absent(lambda: admission.read_mutating_admission_policy_binding(policy)) and _absent(
            lambda: admission.read_mutating_admission_policy(policy)
        )
