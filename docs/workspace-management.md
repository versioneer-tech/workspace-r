# Manage a workspace

In workspace-r, open `/workspaces` and select a workspace. Use the dashboard to
find service addresses, copy credentials, and download kubeconfigs. Management tabs depend
on your role and the installed providers. Ready browser services also appear as links.
[Permissions](permissions.md) lists the access each role grants.

## Create a workspace

Global API admins can select **Create workspace** on the workspace list.
Enter the name after any fixed prefix and choose the owner username. For each
provider, choose a Composition and, if needed, a Configuration override. Keep
the composition's default configuration when no override is needed. Storage
and Datalab can use different choices.

After creation, open the workspace and wait for its services to become ready.
The delete button on the workspace list also requires global administration
and opens a confirmation dialog. It requests deletion of the workspace
Storage and Datalab resources.

## Members

In **Management → Members**, select **Add Member**, enter the username, choose
a role, and select **Save**. You can also change an existing member's role.
The owner's role cannot be edited here.

## Buckets

In **Management → Buckets**, select **Add Bucket**, enter a name, and select
**Save**. The dashboard shows the connection when the provider reports it as
ready.

To use a bucket from another workspace, enable **Show all available buckets**
under **Linked Buckets**, then select **Request bucket access**. Admins of the
workspace that owns the bucket can grant, deny, or revoke access in
**Management → Bucket requests**. Check the request status before using the
bucket.

Use **Lifecycle rules** to set a target and a `Notify` or `Delete` action.
Choose a minimum age or a fixed time, apply the rules, then save the bucket
changes.

## Stores

In **Management → Stores**, create a PostgreSQL or Valkey instance. Choose its
name, storage size, and database names or key prefixes. Each instance has its
own credentials; names within the same instance share them. Valkey prefixes
do not isolate users.

Copy the connection details from the dashboard once the instance is ready.
Backups use provider-managed CSI snapshots and need platform support.

## Virtual clusters

In **Management → Vclusters**, add a namespace access profile with `view`,
`edit`, or `admin` access. When the profile is ready, download its kubeconfig
from the dashboard. Your token must contain the matching profile role; see
[credential access](permissions.md#credentials).

The kubeconfig selects a server and a default namespace. Its token and the
Kubernetes role bindings determine what you can do. Removing a profile blocks
new credential reads and token exchanges. Tokens already issued can remain
valid until they expire.

## Volumes

In **Management → Volumes**, create a named volume and check its PVC and backup
status. Volume names start with a letter. Sizes must be positive integers in
Mi, Gi, or Ti, such as `500Mi` or `2Gi`.

To make a volume available inside a virtual cluster:

1. Open **Vclusters → Volume bindings** and select **Add volume binding**.
2. Select the volume and enter the target namespace and PVC name.
3. Select **Add volume binding** to confirm, then configure the workload to use that PVC.

Each volume can have one binding across all virtual clusters. The selector
shows existing bindings and disables volumes that are unavailable or waiting
for cleanup. Reload the page to check the latest state.

Before removing a binding, stop and remove the Pods that use it. Removing the
binding keeps the host volume. The volume and its old target PVC name stay
reserved until cleanup finishes. If they remain unavailable, ask the platform
admin to check [binding cleanup](../SECURITY.md#volume-binding-cleanup).

A binding shown as configured does not confirm that a Pod has mounted it.
A PVC in `Pending` can still be selected because some storage binds only when
a workload starts. The provider uses `ReadWriteOnce`, which allows more than
one Pod on the same node; one binding does not enforce a single consuming Pod.

## API data and names

The running API's `/docs` page has the request fields and response schemas.
New resource names use 1–30 lowercase letters, digits, or hyphens, and start
and end with a letter or digit. Bucket names need at least three characters.
Volume names start with a letter. Binding target names start with a letter
and have at most 63 characters.

The dashboard reads provider status. Management forms also read the declared
configuration: `spec.stores`, `spec.volumes`, and
`spec.vclusters.<instance>.volumeBindings`. The provider has no separate
readiness status for bindings, so the UI shows them as configured. Credentials
come from ready connections; [Permissions](permissions.md#select-connections)
explains how to request them through the API.
