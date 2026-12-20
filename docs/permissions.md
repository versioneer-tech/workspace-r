# Workspace permissions

The API checks the roles in your token. You can have access to a single
virtual cluster profile or private S3 export without joining a workspace.

## Workspace roles

| Role | Access |
| --- | --- |
| `ws_access` | View resources and read service credentials and the workspace client secret. |
| `ws_admin` | All `ws_access` permissions plus management of members and resources. |
| `ws_api` | Read connection details and permitted service credentials. |
| `workspace-api:admin` | Create, delete, and manage workspaces globally. Individual workspace and profile roles are separate. |

Members, admins, and the workspace service account can [request scopes](workspace-tokens.md#select-scopes)
for their assigned profiles. The service account has neither `ws_access`
nor `ws_admin`.

## Credentials

| Credential | Required role |
| --- | --- |
| PostgreSQL, Valkey, registry, or custom connection | `ws_api`, `ws_access`, `ws_admin`, or global admin |
| S3 bucket keys | `ws_access`, `ws_admin`, or global admin (see the restriction below) |
| OAuth2 client secret | `ws_access` or `ws_admin` in that workspace |
| Virtual cluster namespace profile | `vclusters_<instance>_<profile>` |
| Virtual cluster administrator | `vclusters_<instance>_cluster-admin` |
| Private S3 export | `s3_<export>` |

For S3, a token with `ws_api` or a profile role also needs `ws_access` or
`ws_admin` to retrieve bucket keys. Otherwise, even a global admin must
use an export.

A token with only profile roles needs both the workspace and API audiences.
It cannot read general credentials, OAuth2 secrets, or management data.
The API blocks credentials for removed or changed profiles and hibernated
clusters. The cluster-admin role grants no workspace management rights.

## Select connections

On `GET /workspaces/<workspace>`, use a selector to request credentials.
Copy `type` and `name` from the [connection](api.md#get-a-connection).
The name can differ from the instance name.

| Query parameter | Example value | Result |
| --- | --- | --- |
| `resolve_connections` | `none` | Metadata only |
| `resolve_connections` | `postgres:pg0`, `vcluster:vclusters.vc0.demo`, or `s3-export:project-a` | One service or profile |
| `resolve_connections` | `*`, `type:*`, or `*:name` | All permitted matches |
| `resolve_oauth2` | `client:<workspace>` or `*` | Selected OAuth2 client secrets |

Repeat a parameter to request several connections. Unknown selectors return
no credentials. OAuth2 secrets always require `resolve_oauth2`.

The default is `s3:primary`. For `ws_api` without `ws_access` or `ws_admin`,
the API also selects S3 exports. Tokens with only profile roles default to
their granted profiles. Workspace responses use `Cache-Control: no-store`.

## Connection errors

Check the connection's `resolution_error` if credentials are missing.

| Error | What to do |
| --- | --- |
| `not_ready` | Wait for the service to become ready. |
| `secret_not_found`, `secret_unavailable`, `invalid_secret` | Ask the platform operator to check the Secret reference, contents, and read permissions. |
| `not_permitted`, `profile_not_permitted`, `s3_export_not_permitted` | Check token roles and the current profile or export. |
| `oauth2_server_only` | Use `resolve_oauth2` with `ws_access` or `ws_admin`. |
| `s3_export_required` | Select an S3 export. |
| `s3_proxy_unavailable` | Ask the operator to check [export readiness and routing](operations.md#s3-exports). |

## S3 exports

Public exports accept unsigned reads. For a private export,
[grant the recipient access](workspace-management.md#share-a-private-export) first. The
[AWS CLI browser login](workspace-management.md#private-export-login)
can cover several exports. The helper accepts only export roles for the
workspace. A [delegated token](workspace-tokens.md#private-s3-exports)
must have just the selected export role there.

To see `project-a` on the `ws-alice` dashboard as a recipient, your token
needs role `s3_project-a` and both the `ws-alice` and API audiences.
With that token, request `resolve_connections=s3-export:project-a` as JSON.

| Field | Value for `project-a` |
| --- | --- |
| `type`, `name`, `bucket` | `s3-export`, `project-a`, `project-a` |
| `scope` | `ws-alice:s3_project-a` |
| `credentials.AWS_ACCESS_KEY_ID` and `credentials.AWS_SECRET_ACCESS_KEY` | Both use the public signing ID `ws-alice.s3.project-a` |
| `credentials.AWS_SESSION_TOKEN` | Your signed access token |
| `endpoint`, `region` | S3 endpoint and optional region, also in `AWS_ENDPOINT_URL` and `AWS_REGION` |
| `expiration` | Token expiry in UTC |

At expiry, get a new token and request the connection again. The API cannot
renew the token or substitute bucket keys.
