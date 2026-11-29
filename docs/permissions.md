# Workspace permissions

Roles apply to one workspace. For example, `ws_access` must appear in
`resource_access.ws-alice.roles` to grant access to `ws-alice`.
An administrator role for another workspace does not apply.

## Workspace roles

| Role | What it allows |
| --- | --- |
| `ws_access` | View members, buckets, stores, volumes, and vcluster profiles. Read ready backend S3, PostgreSQL, Valkey, registry, and custom connection credentials. |
| `ws_api` | Read workspace and connection metadata and selected PostgreSQL, Valkey, registry, and custom credentials. Use ready S3 exports with their additional profile roles. No workspace management. |
| `ws_admin` | All workspace views and management operations, backend service credentials, and token requests. |
| `workspace-api:admin` | Global API administration, including workspace creation and deletion. Does not supply workspace roles for token requests or vcluster credentials. |

The first three roles belong to the workspace client. The global role is
`admin` under `resource_access.workspace-api.roles`. Global admins can manage
all workspaces and read service credentials, subject to the S3 rule below.
Workspace roles cannot create or delete a whole workspace.

`ws_api` also permits listing the caller's workspaces. It does not grant the
members, bucket, store, volume, or vcluster management views. Ready connection
metadata remains available, including endpoints and service names.

## Credentials

| Credential | Required grant |
| --- | --- |
| Backend S3 keys | `ws_access`, `ws_admin`, or global API administration. A caller with `ws_api` and neither workspace role gets proxy details instead. |
| PostgreSQL, Valkey, registry, custom connection | Any workspace role above, or global API administration. |
| Additional vcluster profile | Workspace access and the actual `vclusters_<instance>_<profile>` role. |
| Built-in vcluster `cluster-admin` profile | Actual workspace `ws_admin` and `vclusters_<instance>_cluster-admin` roles. Global administration alone is insufficient. |
| S3 export | Actual `ws_api` and `s3_<export>` roles. Global administration alone is insufficient. |
| OAuth2 client secret | Never returned to callers, including admins. Used only by the server's token broker. |

OAuth2 client IDs and issuer URLs are public to authorized workspace callers.
`ws_access` alone grants no vcluster kubeconfig or token. An explicitly granted
additional profile remains available. The profile must still be configured,
match published status, and be ready; hibernated instances cannot resolve.

These checks run before reading a Secret. They apply to individual connection
selectors, wildcards, aliases that reference the same Secret, and
`storage.credentials`. An explicit `resolve_oauth2` query cannot export client
secrets. A selected but denied connection has no `credentials` and reports
`oauth2_server_only` or `profile_not_permitted`.

## Select connections

`GET /workspaces/<workspace>` returns metadata and resolves `s3:primary` by
default. For callers with only `ws_api`, the default also selects S3 exports. Use `resolve_connections` to choose other credentials:

| Query value | Result |
| --- | --- |
| `postgres:pg0` | Named PostgreSQL connection. |
| `valkey:cache` | Named Valkey connection. |
| `s3-export:project-a` | Named S3 export. |
| `*` or `*:*` | All permitted, ready connections. |
| `type:*` or `*:name` | Connections matching that type or name. |
| `none` | Metadata only. |

Repeat the query parameter to select several connections. Unknown selectors
resolve nothing. Unready or unavailable Secrets produce a per-connection
`resolution_error`; they do not expose credentials from another connection.
Workspace responses use `Cache-Control: no-store`.

## S3 exports

Backend S3 credentials and S3 exports serve different access needs. A caller
with `ws_access` or `ws_admin` can read backend bucket credentials. A caller
with only `ws_api` cannot read those keys and must select an export.

Each export requires `ws_api` and its `s3_<export>` role in the workspace.
For example, export `project-a` needs `ws_api` and `s3_project-a`. Request its
credentials with `resolve_connections=s3-export:project-a`.

| Connection field | Value for `ws-alice`, export `project-a` |
| --- | --- |
| `type` | `s3-export` |
| `name` and `bucket` | `project-a`, the virtual bucket. |
| `scope` | `ws-alice:s3_project-a` |
| `credentials.AWS_ACCESS_KEY_ID` | `ws-alice.s3.project-a` |
| `credentials.AWS_SECRET_ACCESS_KEY` | The same public signing identifier. |
| `credentials.AWS_SESSION_TOKEN` | The caller's signed, unexpired workspace Keycloak access token. |
| `endpoint` | Ready proxy endpoint from provider status. |
| `region` | `us-east-1`, as used by the provider's S3 clients. |
| `expiration` | Access token expiry as a UTC timestamp. |

The endpoint and region also appear as `AWS_ENDPOINT_URL` and `AWS_REGION`
in the credentials. The token must have both the workspace and Workspace API
audiences. An export connection has no Secret reference; its signing values
are public identifiers, and access depends on the token and export role.

Exports are read only and expose the declared backend bucket or prefix through
one virtual bucket. There is no implicit full-backend export. `ws_api` alone
does not grant an export, even when its name is `all`.

The workspace GET does not issue or renew tokens. Use the authorized
[token endpoint](workspace-tokens.md), then repeat the workspace request.
Keep bearer tokens out of logs and saved files.

Missing roles return `s3_export_not_permitted` on the selected connection.
Missing, stale, or unready proxy status returns `s3_proxy_unavailable`.
Selecting backend S3 credentials with only `ws_api` returns `s3_export_required`
when export metadata exists, or `s3_proxy_unavailable` otherwise. It never
falls back to backend keys, and `storage.credentials` stays absent for these
callers. The [provider requirements](../README.md#identity-provider-and-proxy-dependencies)
describe the status and identity contracts.
