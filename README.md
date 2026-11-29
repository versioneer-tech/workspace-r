<!-- markdownlint-disable-next-line MD033 -->
# <img src="images/versioneer-logo.png" height="48" alt="Versioneer logo" /> Workspace API & UI

[![CI & Trivy](https://img.shields.io/github/actions/workflow/status/EOEPCA/rm-workspace-api/tag.yaml?branch=main&event=push&label=CI%20%26%20Trivy)](https://github.com/EOEPCA/rm-workspace-api/actions/workflows/tag.yaml?query=branch%3Amain+event%3Apush)
[![Image version](https://img.shields.io/github/v/tag/EOEPCA/rm-workspace-api?sort=semver&label=image)](https://github.com/EOEPCA/rm-workspace-api/pkgs/container/rm-workspace-api)
[![Dependabot configured](https://img.shields.io/badge/Dependabot-configured-0366d6?logo=dependabot)](.github/dependabot.yml)
[![License](https://img.shields.io/github/license/EOEPCA/rm-workspace-api)](LICENSE)

Manage workspace buckets, PostgreSQL and Valkey stores, members, volumes, and
virtual Kubernetes access through a web UI or HTTP API.

Open `/workspaces` and select a workspace. Its dashboard shows service
connections; workspace admins use Management to change resources. Global API
admins can create and delete workspaces. The running API reference is at `/docs`.

- [Workspace management](docs/workspace-management.md): stores, vcluster profiles, volumes, and bindings.
- [Permissions](docs/permissions.md): workspace roles, credential access, and S3 exports.
- [Workspace tokens](docs/workspace-tokens.md): service accounts and restricted user-token exchange.
- [Security](SECURITY.md): deployment boundary, vulnerability reports, and release scan policy.

## Providers and configuration

Install the providers and their backing operators before enabling their features:

| Provider | Resource | Purpose |
| --- | --- | --- |
| Provider Storage | `Storage`, `pkg.internal/v1beta1` | Buckets and bucket access. |
| Provider Datalab | `Datalab`, `versioneer.at/v1` | Members, stores, volumes, virtual clusters, and connection metadata. |

Either provider can be used alone. `DISABLE_STORAGE=true` and
`DISABLE_DATALAB=true` hide the matching features without deleting resources.
`GET /status` reports health and provider configuration flags; a missing provider
does not make the API unhealthy.

### Workspace environments

For each installed provider, workspace creation requires a composition and
allows an optional configuration override. Keep the composition default when
no override is needed. Enter the workspace name after the fixed prefix.

Compositions must match the provider's resource type and API version.
EnvironmentConfig overrides need `storages.pkg.internal/name` for Storage or
`datalabs.pkg.internal/name` for Datalab. A config can have both labels; label
values do not filter choices. The composition's own config is part of its defaults.

Creation sets `spec.crossplane.compositionRef.name`. A selected override sets
`spec.environmentName`; otherwise that field is omitted. The API validates both
providers' selections before creating resources. Each provider can use a
different composition and override. Override names have at most 63 characters.

Providers merge `default`, the composition config, the selected override, and
workspace-named config, in that order. Later values replace earlier values;
nested maps retain fields not replaced. Missing configs are skipped.
CloudFerro needs its project and `storage.providerConfigName` in that configuration.
Custom overrides require provider support for `spec.environmentName`.

### Authentication and cluster access

Use `AUTH_MODE=gateway` behind an OpenID Connect gateway that validates incoming
tokens. The API checks their audience and roles; it does not verify their
signatures. Restrict direct backend access. `AUTH_MODE=no` is for local development.
Other values stop startup. See [the deployment boundary](SECURITY.md#deployment-boundary).

[Permissions](docs/permissions.md) defines caller access. In particular,
`ws_access` retains backend S3 credentials, OAuth2 client secrets stay on the
server, and token requests require the target workspace's actual `ws_admin` role.

The API ServiceAccount needs these Kubernetes permissions:

| Resource | Scope | Verbs |
| --- | --- | --- |
| Storage and Datalab resources | Managed namespaces | `get`, `list`, `create`, `patch`, `delete` |
| Referenced Secrets | Each published reference's namespace | `get` |
| EnvironmentConfigs and Compositions in `apiextensions.crossplane.io` | Cluster | `get`, `list` |
| `objects.kubernetes.m.crossplane.io` | Datalab namespace | `get`, `list` |
| Pods | Datalab host namespace | `list` |
| MutatingAdmissionPolicies and MutatingAdmissionPolicyBindings in `admissionregistration.k8s.io` | Cluster | `get` |

The last three rows are read-only binding cleanup checks. The provider creates
and removes binding resources. Missing read access keeps rebinding blocked.

The API records pending removals in the Datalab annotation
`workspace-api.versioneer.at/volume-binding-removals`. Preserve it until the API
clears it during a successful rebind. Cleanup requires a successful `Synced`
condition for the current generation, no old binding Objects or host mount
policies, and no host Pods that reference the published PVC. Missing status or
failed reads keep the reservation.

### Identity provider and proxy dependencies

Configure the workspace OAuth client for standard token exchange. Its baseline
role and service-account tokens must contain only `ws_api`. Optional scopes
select additional held profile roles. Exclude interactive privileges from exchange.
The API accepts `scope=ws_api` as a request option; Keycloak needs no scope
with that name. The API sends `basic profile email` for that exchange.

Vcluster roles use `vclusters_<instance>_<profile>`, with optional scopes
named `<workspace>:vclusters_<instance>_<profile>`. These names match the current
provider. See the [token guide](docs/workspace-tokens.md) for request examples.

Set the API audience, normally `workspace-api`, in `data.iam.extraAudiences`.
The provider adds the workspace audience. Each audience must identify an enabled
Keycloak client in the workspace realm. The API uses HTTPS discovery and JWKS
to verify issued tokens. Issued-at timestamps allow five seconds of clock
variation; expiry and not-before checks are strict.

S3 exports use the provider's `spec.s3.exports` and published `status.s3` contract:

```yaml
status:
  s3:
    endpoint: https://s3.example.org
    ready: true
    profiles:
    - name: project-a
      role: s3_project-a
      scope: ws-alice:s3_project-a
      accessKeyId: ws-alice.s3.project-a
      bucket: project-a
      ready: true
```

The API exposes these as `s3-export` connections. Each needs `ws_api` and its
`s3_<export>` role. It uses the published proxy endpoint, public signing
identifier, and caller token, with explicit expiry and region `us-east-1` as in
the provider's S3 client examples. It does not return backend keys to API-only
callers, infer an export from `s3:primary`, or create a default export.
Platform S3 routing and at least one declared export are provider prerequisites.

The provider assigns additional vcluster and S3 profile roles to workspace
users and admins; built-in vcluster administration is assigned only to admins.
Login tokens must contain the grants needed for the request, and exchange
must return only selected roles. Source definitions do not verify a running
Keycloak installation. Real user exchange and S3 proxy traffic need separate
integration checks.

Admin-only device login and automated admin CLI login need provider, Keycloak,
and credential-helper controls. This API does not enforce those login rules.

## Development

Use the Python, Node.js, and uv versions in the [Dockerfile](Dockerfile).
Docker and rsync are required. Run backend commands from the repo root:

```bash
uv sync --locked --extra dev --extra prod
uv run --no-sync pre-commit install
KUBECONFIG=/path/to/config uv run uvicorn workspace_api:app --reload --port=8181
```

For UI development, review package install scripts, then run these commands
in `workspace_ui/management`:

```bash
npm ci --ignore-scripts
npm rebuild
npm run dev
```

Start the backend with `UI_MODE=ui` and `FRONTEND_URL=http://localhost:9000`.
Open `http://localhost:8181/workspaces/<workspace-name>`. For a sample UI without
a backend, run `npm run shell+dev` and open `http://localhost:8181`; the sample
cannot save changes. Its data is in
`workspace_ui/luigi-shell/standalone/config/app-config.js`.

To serve built assets, run `workspace_ui/build_dist.sh`, then start the backend
with `UI_MODE=ui`. The script keeps the previous bundle until the replacement
is ready. Rebuild after UI changes. Startup fails if required UI files are missing.
Entry files revalidate on each request; assets with a content hash cache for
one year. Missing files are not cached.

### Settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `PREFIX_FOR_NAME` | Empty | Workspace resource name prefix. |
| `DISABLE_STORAGE` | `false` | Disable Storage features. |
| `DISABLE_DATALAB` | `false` | Disable Datalab features. |
| `STORES` | `postgres,valkey` | Enabled store types; empty disables all stores. Unknown values stop startup. |
| `UI_MODE` | `no` | `ui` enables the web UI. |
| `FRONTEND_URL` | `/ui/management` | Built UI path or development server URL. |
| `AUTH_MODE` | `gateway` | Gateway authentication; `no` disables it for local development. |
| `AUTH_AUDIENCE` | `workspace-api` | Required token audience. |
| `AUTH_DEBUG` | `false` | Log authentication role summaries. |
| `TOKEN_BROKER_TIMEOUT_SECONDS` | `10` | Timeout for each discovery, JWKS, or token request. |

### Checks

Install fixed tools and frozen dependencies with `make ci-setup`.
Tool versions and archive checksums are in `scripts/tools.json`.
Local and CI checks use the same targets:

```bash
python3 scripts/ci-checks.py --base origin/main
make check-docs
make check-runtime
```

For `docs_only=true`, run `check-docs`; otherwise run both targets. Unknown,
empty, or unavailable comparisons select full checks. Manual CI runs full checks.
`check-runtime` uses the pinned Docker toolchain for backend and frontend tests.
For direct backend checks:

```bash
uv run --no-sync pytest workspace_api/tests
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync mypy .
uv run --no-sync pre-commit run --all-files
git diff --check
```

Frontend checks are `npm test`, `npm run lint`, and `npm run build` in
`workspace_ui/management`, after the preparation above. Backend units mock
Kubernetes. Live provider checks require an isolated test cluster.

## Images, CI, and releases

Build the runtime image, including the UI:

```bash
docker build --pull --build-arg VERSION=0.0.0+local -t workspace-api .
```

Run with a mounted kubeconfig or Kubernetes ServiceAccount, set `UI_MODE=ui`,
and expose port 8181. Builds use frozen Python and npm inputs; runtime images
exclude build tools. `VERSION` sets the package version and image label.

CI defines units, lint, types, file checks, a production image, an isolated
image smoke check, and artifact security scans. The smoke check tests startup,
version, health, UI assets, anonymous denial, and a synthetic workspace read.
It does not contact Kubernetes. `required_checks` rejects failed, cancelled,
and unexpectedly skipped jobs. On 2026-11-29, the public GitHub API reported
`main` as unprotected with no rulesets. Maintainers must configure branch rules
and verify scope, bypasses, signed commits, and successful hosted runs.

Dependabot checks current image digests daily and Python, npm, Actions, and
hooks weekly. Routine minor and patch updates are grouped; majors stay separate.
Review and test updates. Do not force audit fixes. Verify tool checksums when
updating `scripts/tools.json`, and review the pinned npm and Luigi CDN inputs.
The scoped esbuild override avoids an upstream binary with a vulnerable Go
runtime; remove it when the upstream range selects a checked binary.

### Release procedure

1. Prepare the changelog and notes: changes, fixes, dependencies, known issues,
   and deployment requirements. Use signed commits.
2. Require full successful CI on the protected default branch for the exact
   release commit. Run CI manually after documentation-only changes.
3. Create an unsigned tag with `git tag <version> <commit>` and push it.
   Accepted examples are `1.2.3` and `1.2.3-rc.1`; alpha and beta tags also work.
4. The workflow saves a versioned candidate, smoke-tests it, and scans its saved
   runtime, build/test images, and source inputs. It records checksums, image
   digest, inventories, scanner/database versions, findings, and coverage limits.
5. Publication retrieves the candidate and reports by artifact ID, verifies
   their identity and checksums, and publishes the saved image without rebuilding.
   It checks the registry digest and attaches notes, CycloneDX JSON SBOMs,
   a security manifest, source inputs, and scan records before publishing the draft.
   Prereleases do not update `latest`; older stable versions cannot move it backwards.

Release runs are serialized. After partial publication, retain the draft and
candidate/report artifact IDs. Retry with the same artifacts. Never overwrite
an existing tag with different bytes or rebuild that release. Complete a partial
draft with the checked image; retry a failed stable alias update from those
artifacts. Hosted serialization, recovery, and alias behavior still need verification.

For a local candidate, run `make candidate smoke-candidate security security-verify
VERSION=<version> SOURCE_COMMIT=<commit>`. Candidates require a clean worktree;
`CANDIDATE_FLAGS=--allow-dirty` permits local checks but prevents publication.
Preserve each candidate directory until verification finishes.

Daily scans select the latest stable release and newest RC for a newer version,
or the newest RC when no stable exists. Manual **Release security** runs accept
older published tags; unknown tags fail. Scans use the saved release artifacts
and immutable image digest without rebuilding. Maintainers assess blocking results.
See [SECURITY.md](SECURITY.md#checks-and-release-policy) for scan coverage and retention.

Versioned documentation is included in release source archives. There is no
hosted versioned documentation or stable documentation alias.
See [CONTRIBUTING.md](CONTRIBUTING.md) for contribution rules.

## License

[Apache 2.0](LICENSE)
