# workspaceR

<!-- markdownlint-disable-next-line MD033 -->
<a id="workspace-r"></a>

A workspace brings together the resources your team uses for a project.
Depending on your Kubernetes platform, you can manage S3 buckets, databases,
caches, persistent volumes, and virtual clusters through the web interface
or the [HTTP API](api.md).

To make flood maps, for example, request access to another team's satellite
imagery. Process it with Python and save the results in your own bucket.
Share just the finished maps with a partner through a [read-only export](workspace-management.md#exports).
You can also [give an agent a short-lived token](workspace-tokens.md#agent-access)
for one export or a namespace in a virtual cluster.

Sign in at `/workspaces` on your platform and select a workspace. The
dashboard shows which services are ready and [how to connect your tools](workspace-management.md#get-connection-details).
Admins can add members and resources under **Management**.

[![Sample dashboard for ws-alice with the imagery bucket, PostgreSQL store, and private and public exports](imgs/dashboard.png)](imgs/dashboard.png)

## Get started

- [Connect to a service](workspace-management.md#get-connection-details) or
  [create a workspace](workspace-management.md#create-a-workspace).
- [Choose how to share data](workspace-management.md#choose-how-to-share-data)
  or [give someone access to a private export](workspace-management.md#share-a-private-export).
- [Use the AWS CLI with a bucket or export](workspace-management.md#aws-cli-access).
- [Sign in with kubectl](workspace-tokens.md#human-login) or
  [give an agent access](workspace-tokens.md#agent-access).
- [Call the HTTP API](api.md) and [check permissions](permissions.md).
- [Deploy workspaceR](operations.md) or [troubleshoot a connection](operations.md#diagnose-failures).

See [Architecture](architecture.md) for how the API, gateway, and providers
work together.
