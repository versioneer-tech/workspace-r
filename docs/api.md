# API reference

Open `/docs` on your installation to browse endpoints and try requests.
Download the OpenAPI schema from `/openapi.json`.

Send `Authorization: Bearer <access-token>` and `Accept: application/json`
through the platform gateway. The [token](workspace-tokens.md) needs the API
audience and the [roles for the operation](permissions.md).

`GET /status` lists the enabled providers. On `401`, check token validity
and audiences. On `403`, check roles. On `404`, check the workspace name.

## List your workspaces

`GET /workspaces` returns the name and URL of each workspace you can access.
Run the examples in one Python 3 session with HTTPX installed. Replace the
gateway URL and example names with yours. Keep the token and responses
out of logs.

```python
from getpass import getpass

import httpx

api = httpx.Client(
    base_url="https://workspaces.example.org",
    headers={
        "Authorization": "Bearer " + getpass("Access token: "),
        "Accept": "application/json",
    },
)
for workspace in api.get("/workspaces").raise_for_status().json():
    print(workspace["name"], workspace["url"])
```

## Get a connection

`GET /workspaces/ws-alice` can return credentials by default.
Use `GET /workspaces/ws-alice?resolve_connections=none` to discover
services without retrieving credentials.

```python
path = "/workspaces/ws-alice"


def datalab(selector="none"):
    response = api.get(path, params={"resolve_connections": selector})
    return response.raise_for_status().json()["datalab"]


for item in datalab()["connections"]:
    print(item["type"], item["name"], item["ready"])
```

When `ready` is true, use the connection's `type` and `name` to request
only its credentials. The response still lists other connections.
For the PostgreSQL store `pg0`, use
`GET /workspaces/ws-alice?resolve_connections=postgres:pg0`.

```python
connections = datalab("postgres:pg0")["connections"]
pg = next(c for c in connections if c["type"] == "postgres" and c["name"] == "pg0")
if "credentials" not in pg:
    raise RuntimeError(pg.get("resolution_error", "No PostgreSQL credentials"))
credentials = pg["credentials"]
```

Use the fields in `credentials` to [connect your database client](workspace-management.md#connect-a-client).
If credentials are missing, check
[`resolution_error`](permissions.md#connection-errors). Public S3 exports
use unsigned requests. See [connection selectors](permissions.md#select-connections)
for other options.

## Create a private export and wait for readiness

This request changes the workspace. Run it as a workspace admin with
the `path` and `datalab` function above. Choose an unused [export name](workspace-management.md#exports)
and a bucket the workspace can read. The export gives workspace members
read access to every file under `s3://imagery/2026/`.

```python
from time import sleep

export = {"name": "project-a", "source": {"bucket": "imagery", "prefix": "2026/"}}
api.post(f"{path}/exports", json=export).raise_for_status()

for _ in range(30):
    exports = datalab()["exports"]
    if any(e["name"] == export["name"] and e["ready"] for e in exports):
        print("Export ready")
        break
    sleep(5)
else:
    raise TimeoutError("Check export status before retrying")
```

The `201` response confirms the request. The export can take time to appear
in `datalab.exports`. On timeout, check the requested configuration with
`?resolve_connections=none&view=management` and [diagnose provisioning](operations.md#diagnose-failures).
Use the default view for readiness. To share the result with a partner,
[grant access to the private export](workspace-management.md#share-a-private-export).
