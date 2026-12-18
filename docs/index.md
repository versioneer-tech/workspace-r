# workspace-r

Use workspace-r to manage a Kubernetes workspace and connect to its services.
Sign in at `/workspaces` on your platform and select a workspace.

The dashboard shows which services are ready. If you have admin access,
open **Management** to add members or change resources.

- [Connect to a service](workspace-management.md#get-connection-details) or
  [create a workspace](workspace-management.md#create-a-workspace).
- [Use the AWS CLI with a bucket or export](workspace-management.md#aws-cli-access).
- [Sign in with kubectl](workspace-tokens.md#human-login) or
  [give an agent access](workspace-tokens.md#agent-access).
- [Call the HTTP API](api.md) and [check permissions](permissions.md).
- [Deploy workspace-r](operations.md) or [troubleshoot a connection](operations.md#diagnose-failures).

See [Architecture](architecture.md) for how the API, gateway, and providers
work together.
