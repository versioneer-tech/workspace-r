# Workspace tokens

`GET /workspaces/<workspace>/token` requires the target workspace's actual
`ws_admin` role. Global `workspace-api:admin` access alone cannot issue tokens.

| Request | Flow and subject | Workspace roles in the result |
| --- | --- | --- |
| No `scope` query | Client credentials; workspace service account. | `ws_api` only. |
| `scope=ws_api` | User-token exchange; original caller. | `ws_api` only. |
| Configured profile scopes | User-token exchange; original caller. | `ws_api` and exactly the selected vcluster or S3 export roles. |

Client secrets stay on the server. Responses use `Cache-Control: no-store`
and contain no refresh token. Keep bearer tokens in memory, out of logs and
saved files.

## Service account

Omit `scope` for a task that runs as the workspace service account:

```bash
curl -H 'Authorization: Bearer <workspace-admin-access-token>' \
  https://api.example.org/workspaces/ws-alice/token
```

The caller authorizes issuance but is not the returned token's subject.
The result must have exactly the API and workspace audiences and only `ws_api`.
It cannot access vclusters or S3 exports without their additional roles.

## User exchange

The caller needs `ws_admin`, `ws_api`, and every requested profile role in the
target workspace. Exchange retains the caller's `sub`.

Use `scope=ws_api` when no vcluster or S3 export is needed:

```bash
curl --get -H 'Authorization: Bearer <workspace-admin-access-token>' \
  --data-urlencode 'scope=ws_api' \
  https://api.example.org/workspaces/ws-alice/token
```

`ws_api` is an API option; it is not sent as an OAuth scope to Keycloak.

Select configured profiles by their workspace-qualified scope:

| Profile | Request scope | Required additional caller role |
| --- | --- | --- |
| `demo` in `vc0` | `ws-alice:vclusters_vc0_demo` | `vclusters_vc0_demo` |
| S3 export `project-a` | `ws-alice:s3_project-a` | `s3_project-a` |

For example, select one S3 export and one vcluster profile:

```bash
curl --get -H 'Authorization: Bearer <workspace-admin-access-token>' \
  --data-urlencode 'scope=ws-alice:s3_project-a ws-alice:vclusters_vc0_demo' \
  https://api.example.org/workspaces/ws-alice/token
```

Separate scopes with spaces. Duplicate names are removed. An empty scope,
interactive scope, or built-in cluster-admin profile is rejected.

Vcluster profiles must be declared, published with matching namespace and
role, and ready. Hibernated instances cannot exchange profile tokens. S3
exports must be declared and published with matching role, scope, signing
identifier, virtual bucket, and readiness. Removed or stale profiles cannot
be selected.

The caller token must use the workspace issuer and have the workspace in
`aud` or the workspace client in `azp`. The API sends that original token
as `subject_token`; it never substitutes a service account for user exchange.

## Token checks

Before returning a token, the API verifies its signature with the issuer's
HTTPS JWKS, issuer, expiry, not-before time, bearer type, and audiences.
Issued-at checks allow five seconds of clock variation; expiry is strict.

The result must have exactly the API and workspace audiences, the expected
subject for exchange, and exactly `ws_api` plus the requested profile roles.
The API rejects `ws_access`, `ws_admin`, cluster-admin, realm roles, roles
for other clients, authorization permissions, and unrequested profile roles
or scopes. Allowed identity scopes are `openid`, `basic`, `profile`, and `email`.
Checks apply to both signed token claims and the token response's scopes.

| Failure | HTTP status |
| --- | --- |
| Missing caller role or mismatched exchange identity | 403 |
| Invalid or undeclared scope | 422 |
| Unready OAuth client, vcluster profile, or S3 export | 503 |
| Invalid issued token or issuer response | 502 |

## Use the token

Send it as a Bearer token to the workspace endpoint. For an S3 export:

```bash
curl --get -H 'Authorization: Bearer <workspace-access-token>' \
  --data-urlencode 'resolve_connections=s3-export:project-a' \
  https://api.example.org/workspaces/ws-alice
```

The GET does not mint or renew tokens. Repeat authorized issuance when a token
expires. See [Permissions](permissions.md) for connection selectors and S3
credential fields, and [provider dependencies](../README.md#identity-provider-and-proxy-dependencies)
for deployment requirements and external login controls.
