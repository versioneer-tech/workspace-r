# Manage a workspace

Open `/workspaces` and select a workspace. The dashboard shows published
connections and service links. Management tabs depend on your workspace role
and the installed providers. See [Permissions](permissions.md).

## Stores

In **Management → Stores**, create a PostgreSQL or Valkey instance. Choose a
name, storage size, and database names or key prefixes. Backups require platform
support. Each instance has its own credentials; names within one instance share
them. Valkey prefixes do not isolate users.

## Virtual clusters

In **Management → Vclusters**, add a namespace access profile with `view`,
`edit`, or `admin` access. Download its kubeconfig from the dashboard after
the provider reports readiness and your token contains the matching profile
role. Workspace access alone does not grant virtual-cluster administration.

A kubeconfig selects a server and default namespace. Its token and Kubernetes
role bindings determine access. Removing a profile blocks new credential
resolution and exchange. Previously issued tokens can remain valid until
expiry.

## Volumes

In **Management → Volumes**, create a named volume and view its PVC and backup
status. New volume names start with a letter. Sizes must be positive integers
in Mi, Gi, or Ti, for example `500Mi` or `2Gi`.

In **Vclusters → Volume bindings**, select a volume and set the target
namespace and PVC name. The selector shows existing bindings and disables
volumes that are unavailable or waiting for cleanup. Each volume can have one
binding across all virtual clusters. Refresh reloads the state.

Before removing a binding, stop and remove its consuming Pods. Removal keeps
the host volume. Both the volume and its old target PVC name stay reserved
until cleanup finishes. Simultaneous requests cannot reserve the same volume
or target through this API.

A configured binding does not confirm that a workload has mounted the volume.
A PVC in `Pending` can be selected because some storage binds only after a
workload starts. One binding does not enforce a single consuming Pod; the
provider currently uses `ReadWriteOnce`.

## API data

The running API's `/docs` page lists request fields and response schemas.
New resource names use 1–30 lowercase letters, digits, or hyphens and start
and end with a letter or digit. Bucket names need at least three characters;
volume names start with a letter. Volume binding targets start with a letter
and have at most 63 characters.

Normal dashboard data comes from provider status. Management forms also read
declared configuration. Datalab stores use `spec.stores`, volumes use
`spec.volumes`, and bindings use `spec.vclusters.<instance>.volumeBindings`.
The provider has no separate binding readiness status, so bindings are shown
as configured. Credentials use only ready, published Secret references.

The API does not manage browser sessions or Secret bindings. Store and volume
backups use provider-managed CSI snapshots.
