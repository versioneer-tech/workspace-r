# Architecture

The web UI and HTTP clients reach workspaceR through an OpenID Connect
(OIDC) gateway. Keycloak issues tokens, and the gateway validates them.
The API checks the audience and [roles](permissions.md) on each workspace
request. It keeps no login sessions.

The API uses a Kubernetes ServiceAccount or kubeconfig to read and update
resources. Either provider can run alone. When a `Storage` resource and a
`Datalab` resource have the same name, they appear as one workspace.

[![The gateway routes requests to workspaceR. The API reads and updates the Storage and Datalab resources named ws-alice through the Kubernetes API.](imgs/architecture.svg)](imgs/architecture.svg)

| Provider | Resources |
| --- | --- |
| [Provider Storage](https://github.com/versioneer-tech/provider-storage) | Buckets, sharing, and lifecycle rules |
| [Provider Datalab](https://github.com/versioneer-tech/provider-datalab) | Members, stores, volumes, virtual clusters, OAuth2 clients, and S3 exports |

**Management** shows the configuration you requested. The provider applies
it and reports service readiness and connection details to the dashboard.
This can take time after you save a change.

The API reads Secrets only for permitted, selected connections.
See the [security policy](https://github.com/versioneer-tech/workspace-r/blob/main/SECURITY.md#deployment-boundary).
