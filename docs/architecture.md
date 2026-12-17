# Architecture

The browser UI and HTTP clients use workspace-r through an OpenID Connect
gateway. The gateway validates tokens. The API checks its audience and maps
workspace and profile roles to permissions. Keycloak handles login and token
issuance directly; workspace-r has no login sessions.

The API reads and changes Kubernetes resources through its ServiceAccount or
configured kubeconfig:

| Provider | Workspace resources |
| --- | --- |
| [Provider Storage](https://github.com/versioneer-tech/provider-storage) | Buckets, sharing, and lifecycle rules. |
| [Provider Datalab](https://github.com/versioneer-tech/provider-datalab) | Members, stores, volumes, virtual clusters, OAuth2 clients, and S3 exports. |

Either provider can run alone. Matching resource names form one workspace.
Providers reconcile requested configuration into services and publish their
observed state and connection references. The dashboard uses that status;
management reads use the declarations needed for edits.

Credential resolution reads only permitted, selected Secret references.
Private S3 exports use the caller's validated access token with published
signing settings. Public exports allow unsigned reads. Downloaded kubeconfigs
retain the provider's login helper. The caller still needs a token for the
selected profile. See [permissions](permissions.md) and the
[security boundary](https://github.com/versioneer-tech/workspace-r/blob/main/SECURITY.md#deployment-boundary).
