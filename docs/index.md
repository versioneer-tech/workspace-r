# workspace-r

Use workspace-r to connect to services and manage resources in your workspace.
Provider Storage manages buckets. Provider Datalab supplies members, databases,
volumes, virtual clusters, and S3 exports. If both providers use the same resource
name, the dashboard shows their services in one workspace.

Open `/workspaces` on your installation and select a workspace. Use the dashboard
to connect to a ready service, then make a client request to confirm access.
Use **Management** to request changes and check the dashboard for the result.

| Reader | Start here |
| --- | --- |
| Platform user | [Connect to a service or manage resources](workspace-management.md). |
| Human or agent using kubectl | [Choose an identity and access scope](workspace-tokens.md). |
| Platform operator | [Deploy workspace-r and verify access](operations.md). |
| API client developer | [API reference](api.md) and [permissions](permissions.md). |

Features depend on installed providers and your permissions. The
[architecture](architecture.md) explains how the API, identity gateway, and
providers work together.
