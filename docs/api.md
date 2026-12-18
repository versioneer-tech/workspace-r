# API reference

Open `/docs` on your installation to browse endpoints and try requests.
Download the OpenAPI schema from `/openapi.json`.

Send `Authorization: Bearer <access-token>` and `Accept: application/json`
through the platform gateway. The [token](workspace-tokens.md) needs the API
audience and the [roles for the operation](permissions.md).

`GET /status` lists the enabled providers. Use `GET /workspaces` to list
the workspaces you can access.

## Get a connection

Workspace responses can include credentials by default. To find the
PostgreSQL connection for `ws-alice`, first request metadata only.

```text
GET /workspaces/ws-alice?resolve_connections=none
```

Find the service in `datalab.connections`. When `ready` is true, use its
`type` and `name` to request credentials. This example selects `pg0`.

```text
GET /workspaces/ws-alice?resolve_connections=postgres:pg0
```

Try a query with the returned `credentials`. If they're missing, check
[`resolution_error`](permissions.md#connection-errors). Public S3 exports
use unsigned requests. See [connection selectors](permissions.md#select-connections)
for other options.

For edits, add `&view=management` to the metadata request to see the
requested configuration. Check the default view for service readiness.

On `401`, check token validity and audiences. On `403`, check roles.
On `404`, check the workspace name. If the service itself fails, see
[troubleshooting](operations.md#diagnose-failures).
