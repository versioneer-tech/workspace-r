# Workspace permissions

Workspace roles control API access. A profile role grants access to one
vcluster profile or private S3 export. The API reads roles from the token.
Use a connection selector to choose from the connections those roles permit.

## Workspace roles

| Role | Access |
| --- | --- |
| `ws_access` | View resources and read service and OAuth2 client credentials. |
| `ws_admin` | The same access, plus workspace resource management, including export creation and removal. |
| `ws_api` | Read connection metadata and permitted service credentials. No resource management. |
| `workspace-api:admin` | Create, delete, and manage workspaces globally. Does not supply workspace or profile roles. |

Both human roles and the service account can select granted vcluster profiles,
including cluster-admin, and private S3 exports. The service account has no
human workspace roles.

See [human and agent access](workspace-tokens.md) to select an identity and
scopes. Available scopes depend on provider role grants and configuration.

## Credentials

| Credential | Required token role |
| --- | --- |
| Backend S3 keys | `ws_access`, `ws_admin`, or global administration, with the restriction below. |
| PostgreSQL, Valkey, registry, or custom connection | `ws_api`, `ws_access`, `ws_admin`, or global administration. |
| Vcluster namespace profile | `vclusters_<instance>_<profile>`. |
| Vcluster cluster-admin | `vclusters_<instance>_cluster-admin`; no workspace admin role is needed. |
| Private S3 export | `s3_<export>`. The [AWS CLI helper](workspace-management.md#private-export-login) requires it to be the only role for this workspace. |
| OAuth2 client secret | The target workspace's `ws_access` or `ws_admin`. Global administration alone is insufficient. |

Profile-only tokens return their selected connections without general
credentials, OAuth2 secrets, or management data. Removed, changed, or hibernated
vcluster profiles cannot return credentials. Vcluster cluster-admin does not
grant workspace administration.

Tokens with `ws_api` or profile roles, but no human workspace role, must use
S3 exports, even with global administration. Human members retain backend S3 access.

## Select connections

Use `GET /workspaces/<workspace>` with these query parameters:

| Parameter | Example | Selection |
| --- | --- | --- |
| `resolve_connections` | `postgres:pg0`, `vcluster:vclusters.vc0.demo`, `s3-export:project-a` | Named service or profile. |
| `resolve_connections` | `*`, `type:*`, `*:name` | Matching permitted connections. |
| `resolve_connections` | `none` | Metadata only. |
| `resolve_oauth2` | `client:<workspace>` or `*` | OAuth2 secrets, with a human workspace role. |

Copy `type` and `name` from the published connection. A connection name can
differ from the instance name. Repeat a parameter to select several connections.
Unknown selectors return no credentials. The default is `s3:primary`, plus S3
exports for API-only callers.
Profile-only tokens select their granted profiles instead. OAuth2 secrets need
an explicit `resolve_oauth2` selector; service aliases cannot select them.

Workspace responses use `Cache-Control: no-store`.

## Connection errors

If an authorized request for credentials returns none, check the connection's
`resolution_error`.

| Error | Action |
| --- | --- |
| `not_ready` | Wait for provider readiness. |
| `secret_not_found`, `secret_unavailable`, `invalid_secret` | Ask the platform admin to check the published Secret reference and data. |
| `not_permitted`, `profile_not_permitted`, `s3_export_not_permitted` | Check token roles and current profile configuration. |
| `oauth2_server_only` | Use `resolve_oauth2` with a human workspace role. |
| `s3_export_required` | Select an S3 export instead of backend keys. |
| `s3_proxy_unavailable` | Ask the platform admin to check export readiness and routing. |

## S3 exports

An export gives read access to a bucket or prefix through a virtual bucket.
For public exports, send unsigned requests to the published S3 endpoint.
For the [AWS CLI](workspace-management.md#aws-cli-access), download the config
from the dashboard.

To get private export credentials through the API, use a token with both the
workspace and API audiences. For workspace `ws-alice` and export `project-a`, use
`resolve_connections=s3-export:project-a` and role `s3_project-a`.

| Field | Value for workspace `ws-alice`, export `project-a` |
| --- | --- |
| `type`, `name`, `bucket` | `s3-export`, `project-a`, `project-a`. |
| `scope` | `ws-alice:s3_project-a`. |
| `credentials.AWS_ACCESS_KEY_ID`, `credentials.AWS_SECRET_ACCESS_KEY` | Public signing identifier `ws-alice.s3.project-a`. |
| `credentials.AWS_SESSION_TOKEN` | The caller's signed, unexpired access token. |
| `endpoint`, `region` | Published S3 endpoint and optional storage region; also returned as `AWS_ENDPOINT_URL` and `AWS_REGION`. |
| `expiration` | Token expiry as a UTC timestamp. |

Exports have no Secret reference or fallback to backend keys. At expiry, get a
new token and read the connection again. The API cannot renew the token.
