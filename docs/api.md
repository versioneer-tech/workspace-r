# API reference

Open `/docs` on your workspace-r installation for endpoints, request fields,
and response schemas. `/openapi.json` returns the same OpenAPI schema.
Use the schema from the running version; this site does not contain a separate
generated copy.

Send an access token as `Authorization: Bearer <access-token>` through the
platform gateway. It must include the API audience and the required
[workspace or profile roles](permissions.md). See
[human and agent access](workspace-tokens.md) to obtain a token.

| Request | Purpose |
| --- | --- |
| `GET /status` | API health and enabled provider features. |
| `GET /workspaces` | List workspaces visible to the caller. |
| `GET /workspaces/<workspace>` | Published state and selected connections. |
| `GET /workspaces/<workspace>?view=management&resolve_connections=none` | Requested configuration for management. |

Use [connection selectors](permissions.md#select-connections) to request only
the credentials you need. First request `resolve_connections=none` to find the
published `type` and `name`, then resolve the selected connection. Check its
readiness and any `resolution_error`. Use the returned `credentials` where
required. Public S3 exports use unsigned requests. Make a service request
to confirm access. Credential responses use `Cache-Control: no-store`.

On `401`, check token validity and audience. On `403`, check roles for the
operation. Check the workspace name on `404`. If credential retrieval fails,
see [connection errors](permissions.md#connection-errors). For provider or
service failures, see [operations](operations.md#diagnose-failures).

The API reads published provider status for dashboard data. Management changes
update the requested configuration; wait for provider status before assuming
that a change is ready.
