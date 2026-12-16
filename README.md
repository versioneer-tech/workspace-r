<!-- markdownlint-disable-next-line MD033 -->
# <img src="images/versioneer-logo.png" height="48" alt="Versioneer logo" /> workspace-r

[![CI & Trivy](https://img.shields.io/github/actions/workflow/status/versioneer-tech/workspace-r/ci.yml?branch=main&event=push&label=CI%20%26%20Trivy)](https://github.com/versioneer-tech/workspace-r/actions/workflows/ci.yml?query=branch%3Amain+event%3Apush)
[![Image version](https://img.shields.io/github/v/tag/versioneer-tech/workspace-r?sort=semver&label=image)](https://github.com/versioneer-tech/workspace-r/pkgs/container/workspace-r)
[![License](https://img.shields.io/github/license/versioneer-tech/workspace-r)](LICENSE)

workspace-r manages workspace buckets, PostgreSQL and Valkey stores, members,
volumes, and virtual Kubernetes access through a web UI or HTTP API. Platform
users connect to services; operators select the providers and access policy.
The API runs behind an OpenID Connect gateway and uses provider resources in
Kubernetes. It does not provision services on its own.

## Documentation

The [documentation site](https://workspace-r.versioneer.at/) is the publication
target. Until it is available, use the guides below.

Open `/workspaces` and select a workspace. The dashboard shows connections and
credentials; **Management** lets you change resources.

| I want to… | Guide |
| --- | --- |
| Add members, buckets, stores, or volumes | [Manage a workspace](docs/workspace-management.md) |
| Sign in and use kubectl yourself | [Human access](docs/workspace-tokens.md#human-login) |
| Give an agent or script selected access | [Agent access](docs/workspace-tokens.md#agent-access) |
| Check which role or credential I need | [Permissions](docs/permissions.md) |
| Operate the platform | [Operations](docs/operations.md) |

For endpoints and schemas, see the [API reference](docs/api.md) and `/docs`
on your installation. [Architecture](docs/architecture.md) describes the
provider and authentication boundaries.

## Development

### Setup

Use the Python and uv versions in the [Dockerfile](Dockerfile), plus Git, Make,
and Docker. Docker supplies the pinned check and build environments. Local UI
development and candidate scans also need Node.js/npm from the Dockerfile.
Install rsync for local UI builds.
Install dependencies and Git hooks from the repository root:

```bash
uv sync --locked --extra prod
uv run --locked python scripts/install_tools.py gitleaks
uv run --locked pre-commit install
```

The fixed tool installer supports Linux AMD64.

### Build and run

Start the backend on port **8181** against a development cluster with your kubeconfig path.
This example disables gateway authentication and must stay on localhost:

```bash
AUTH_MODE=no UI_MODE=ui FRONTEND_URL=http://localhost:9000 \
KUBECONFIG=/path/to/config \
uv run --locked uvicorn workspace_api:app --reload --port 8181
```

Use gateway mode when testing scoped profile credentials.

In a second terminal, go to `workspace_ui/management`. Review the package install
scripts, then install dependencies and start the UI development server on port **9000**:

```bash
npm ci --ignore-scripts
npm rebuild
npm run dev
```

Open `http://localhost:8181/workspaces`. The backend serves the application shell,
which loads the UI from port 9000 through `FRONTEND_URL`.

To preview sample data without a backend, stop both servers and run
`npm run shell+dev` from `workspace_ui/management`. Open `http://localhost:8181`.
This uses port 8181 for the sample shell and port 9000 for the UI development
server. The sample UI cannot save changes.

To serve built assets, run `workspace_ui/build_dist.sh` and start the backend
with `UI_MODE=ui` and no `FRONTEND_URL` override. Rebuild after UI changes.
The backend then serves both the shell and UI on port 8181. The script keeps
the previous bundle until the replacement is ready.

### Deployment

Install [Provider Storage](https://github.com/versioneer-tech/provider-storage)
for buckets and [Provider Datalab](https://github.com/versioneer-tech/provider-datalab)
for members, stores, volumes, and virtual clusters. Either provider can run
on its own. Follow [Security](SECURITY.md#deployment-boundary) for gateway,
Kubernetes access, and provider requirements.

Build the image with the API and UI:

```bash
docker build --pull --build-arg VERSION=0.0.0+local -t workspace-r .
```

Run with a mounted kubeconfig or Kubernetes ServiceAccount. Set `UI_MODE=ui`
and expose port 8181.

| Variable | Default | Purpose |
| --- | --- | --- |
| `PREFIX_FOR_NAME` | Empty | Prefix for workspace resource names. |
| `DISABLE_STORAGE` | `false` | Hide Storage features without deleting resources. |
| `DISABLE_DATALAB` | `false` | Hide Datalab features without deleting resources. |
| `STORES` | `postgres,valkey` | Enabled store types. An empty value disables stores; unknown values stop startup. |
| `USE_VCLUSTER` | `false` | Add an initial `vc0` instance when creating a Datalab. |
| `UI_MODE` | `no` | Set to `ui` to serve the web UI. |
| `FRONTEND_URL` | `/ui/management` | Built UI path or development server URL. |
| `AUTH_MODE` | `gateway` | Use gateway authentication. Set to `no` only for local development. |
| `AUTH_AUDIENCE` | `workspace-api` | Required audience in incoming tokens. |
| `AUTH_DEBUG` | `false` | Log role summaries for authentication checks. |
| `OAUTH_TIMEOUT_SECONDS` | `10` | Timeout for each discovery or JWKS request when validating S3 export tokens. |

`GET /status` reports API health and enabled provider features.

Configure Keycloak roles, optional scopes, and token lifetimes as described in
[operator requirements](docs/operations.md#identity-provider-and-proxy-dependencies).

### Checks

Run `make ci-setup` to install the tools and frozen dependencies. Local checks
and CI use the same targets:

```bash
python3 scripts/ci-checks.py --base origin/main
make check-docs
make check-runtime
```

When the selector prints `docs_only=true`, run only `check-docs`. Otherwise,
run both targets. An empty or unavailable comparison selects all checks;
manual CI runs and release calls also run all checks.
Changes to `mkdocs.yml` select full checks because it controls plugins and
hooks used in documentation builds and release publication.

`check-runtime` runs lint and types, then backend and frontend tests in Docker.
The docs target runs file and Python checks through hooks, validates links and
dependency pins, and builds the site strictly. CI uses that target and runs the
Docker tests once in the candidate job. Preview the site with
`uv run --locked mkdocs serve`.

| Check | Command | Scope |
| --- | --- | --- |
| Backend units | `uv run --locked pytest workspace_api/tests` | Mocked Kubernetes, API permissions, resource changes, release and scan safety |
| Frontend units and lint | `npm test` and `npm run lint` in `workspace_ui/management` | UI actions, credential requests, provider choices, and volume state; no browser |
| Frontend build | `npm run build` in `workspace_ui/management` | Production assets and type checks |

No live provider suite is part of these targets. Live checks need an isolated
test cluster, installed providers, and a separate choice of target and access.

For full checks with a saved production candidate, run `make check-docs candidate
smoke-candidate security security-verify VERSION=<version>`. This builds the UI,
saves images in `build/candidate`, and verifies startup, a sample service path,
SBOMs, and scan records in `build/security`. It needs Docker, registry access,
and current vulnerability data.

See the [CI and scan policy](SECURITY.md#checks-and-release-policy),
[release procedure](CONTRIBUTING.md#release-procedure), and
[contribution guide](CONTRIBUTING.md).

## Security

See [Security](SECURITY.md) for private vulnerability reports, deployment
requirements, and release checks.

## Origins

workspace-r is based on [rm-workspace-api](https://github.com/EOEPCA/rm-workspace-api),
originally developed as part of the [EOEPCA project](https://eoepca.org/).

## License

[Apache 2.0](LICENSE)
