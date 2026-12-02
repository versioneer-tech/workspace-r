# Security

## Private reports

Send vulnerability reports to **<oss@versioneer.at>** with the affected version
or image digest, impact, steps to reproduce with sample data, and any mitigation.
Keep exploit details out of public issues. Do not send live tokens, passwords,
kubeconfigs, or user data.

Maintainers coordinate fixes and disclosure with the reporter.

## Supported releases

Security fixes target the latest stable release and the newest release
candidate for a newer version. If no stable release exists, only the newest
release candidate is supported. Release candidates are for evaluation.
No additional release lines have extended support.

Older releases and unreleased `main` builds are outside this support scope.
Reports are still welcome. A manual scan of an older release does not extend
its support; [daily release scans](#daily-release-scans) follow the scope above.

## Deployment boundary

Place the API behind an OpenID Connect gateway and restrict backend access to
that gateway. For Bearer requests, the gateway must validate token signatures,
algorithms, issuers, audience, expiry, and not-before times. The API trusts that
validation: it decodes the claims, checks its audience, and maps roles.

Use `AUTH_MODE=gateway`, TLS for the API and service connections, and only the
required [Kubernetes permissions](#cluster-access). `AUTH_MODE=no` gives a
development identity and must stay local.

[Permissions](docs/permissions.md) defines who can read each credential.
S3 export resolution also verifies the caller token against the workspace's
published issuer and signing keys. Login, issuance, exchange, renewal, and
revocation go directly to Keycloak; the API does not hold login sessions.

## Provider configuration

| Provider | Kubernetes resource |
| --- | --- |
| Provider Storage | `Storage`, `versioneer.at/v1` |
| Provider Datalab | `Datalab`, `versioneer.at/v1` |

Install each provider's backing operators before enabling its features.
Verify that its CRD serves the listed API version and that its Compositions
reference that version. `GET /status` reports configuration switches, not CRD
discovery or compatibility.

### Workspace environments

Compositions must match the provider's resource type and API version. A
Configuration override needs the label `storages.versioneer.at/name` for Storage
or `datalabs.versioneer.at/name` for Datalab. A config can have both labels;
the label values do not filter the choices.

An override sets `spec.environmentName` and has a name of at most 63 characters.
The API validates both providers' choices before creating resources. See
[workspace creation](docs/workspace-management.md#create-a-workspace) for the UI steps.

Providers merge configs in this order: `default`, the composition's config,
the selected override, then the workspace-named config. Later values replace
earlier values. Nested maps keep fields that are not replaced, and missing
configs are skipped. Custom overrides need provider support for
`spec.environmentName`. For CloudFerro, include the project and
`storage.providerConfigName` in the configuration.

### Cluster access

The API ServiceAccount needs these permissions:

| Resource | Scope | Verbs |
| --- | --- | --- |
| Storage and Datalab resources | Managed namespaces | `get`, `list`, `create`, `patch`, `delete` |
| Referenced Secrets | Each published reference's namespace | `get` |
| EnvironmentConfigs and Compositions in `apiextensions.crossplane.io` | Cluster | `get`, `list` |
| `objects.kubernetes.m.crossplane.io` | Datalab namespace | `get`, `list` |
| Pods | Datalab host namespace | `list` |
| MutatingAdmissionPolicies and MutatingAdmissionPolicyBindings in `admissionregistration.k8s.io` | Cluster | `get` |

The last three rows let the API check volume binding cleanup. The provider
creates and removes these resources; the API only reads them.

### Volume binding cleanup

The API uses the Datalab resource version to reject concurrent binding changes
and duplicate reservations. Removed bindings stay reserved in the annotation
`workspace-api.versioneer.at/volume-binding-removals` until the API clears them
on a successful rebind. Preserve this annotation in direct Datalab edits.

The API releases a reservation only after:

- A successful `Synced` condition for the current Datalab generation.
- No old binding Objects or host mount policies.
- No host Pods that reference the published PVC.

Missing status or failed reads keep the reservation. If rebinding is blocked,
check reconciliation, remaining resources, host Pods, and the read permissions
above. The provider also checks for duplicates during reconciliation.

See the [volume guide](docs/workspace-management.md#volumes) for removal steps
and `ReadWriteOnce` limits.

### Identity provider and proxy dependencies

Enable device authorization, service accounts, and standard token exchange on
the confidential workspace OAuth client. See the
[access guide](docs/workspace-tokens.md) for human and agent flows.

Grant both human groups and the service account all vcluster profiles, including
cluster-admin, and all S3 exports. Keep human workspace roles off the service
account. Both human roles can read the shared client secret, which permits token
issuance for any assigned service-account profile. Give agents only selected
access tokens.

Configure an optional scope for each profile and `<workspace>:ws_api` for general
service credentials. Default scopes and `:interactive` must not add profile roles
or `ws_api` implicitly. Human workspace roles are for interactive login; omit
them from agent tokens. Enforce roles, scopes, and audiences at issuance.
To limit exchange to source-token scopes, enforce a client policy; scope
selection alone does not impose this limit.

Set the API audience, normally `workspace-api`, in `data.iam.extraAudiences`.
The provider adds the workspace audience. Each must identify an enabled Keycloak
client in the workspace realm.

Set token lifetimes and human session limits in Keycloak. Keep
**Allow exchange token expiration after subject token expiration** off to cap
exchanged access tokens at the source token's expiry. The provider client sets
`allowRefreshTokenInStandardTokenExchange: NO`; keep renewal credentials with
the human or trusted issuer.

To end renewal on human logout, use online sessions. Offline grants can survive
logout; the provider device helper requests `offline_access`. Review this
request before claiming that logout ends renewal. See
[Keycloak offline access](https://www.keycloak.org/docs/latest/server_admin/index.html#_offline-access).

Vclusters and API export-token checks validate JWTs locally. They can accept
issued tokens after logout, grant removal, or Keycloak revocation. Immediate
rejection needs session or revocation checks on every access path; the current
source does not establish this.
See [token exchange revocation](https://www.keycloak.org/securing-apps/token-exchange#_revocation)
and [revocation of self-contained tokens](https://www.rfc-editor.org/rfc/rfc7009.html#section-3).
Static service credentials copied through `ws_api` need separate revocation or
rotation.

Declare S3 exports in `spec.s3.exports` and configure platform S3 routing.
The provider must publish a ready `status.s3` endpoint and ready profiles with
the declared name, role, scope, signing identifier, and virtual bucket. See the
[S3 export fields](docs/permissions.md#s3-exports).

Do not add anonymous login-route exceptions or log authorization headers,
tokens, or credential responses. The API returns published kubeconfigs unchanged.

After provider and API changes, verify token claims, selected profiles, expiry,
logout, revocation, and service access. Source definitions do not prove deployed
enforcement.

## Checks and release policy

The [local targets](README.md#checks) are also used by CI. The workflows define
lint, types, units, file checks, a production image, an isolated image smoke
test, and artifact scans. The smoke test checks startup, version, health, UI
assets, anonymous denial, and a workspace read with sample data.
`required_checks` rejects failed, cancelled, and unexpectedly skipped jobs.

Check jobs have read permissions. Only publication jobs receive write access;
untrusted pull request code does not receive publication credentials.

Require signed commits and the `required_checks` status on the default branch.
Verify branch-rule scope, bypasses, and successful hosted runs; workflow
definitions alone do not establish enforcement.

### Scan policy

Keep findings at every severity. Fail a scan for any of these conditions:

- A CRITICAL finding, or a HIGH finding with a fix, unless an active build-image exception applies.
- An unsupported runtime operating system.
- A scanner error, missing inventory, or missing report.

Report unfixed HIGH findings separately; they do not fail the scan.
Maintainers must assess and own blocking daily results.

### Temporary vulnerability exceptions

The [exception policy](scripts/vulnerability-exceptions.json) records one owner,
reason, mitigation, tracking link, and acceptance period. Dates use `YYYY-MM-DD`;
the start date is included and the expiry date is excluded.

The UI build exception covers blocking vulnerability findings, including new
CRITICAL findings, while its pinned Node image, npm archive checksum, and
frontend lockfile checksum match. Rebuilds can change the output image digest.
Scan and publication checks compare these inputs from the saved candidate source.
Other images, source/native audit findings, secrets, unsupported operating
systems, scanner errors, and missing reports or inventories retain their gates.

Findings stay in raw reports; the summary's `accepted` list records accepted
findings and their assessment. Publication checks the policy checksum and applies
the current date and policy again. Policy changes require another scan. Review
exceptions before renewal; acceptance does not repair vulnerable packages.

### Coverage and retained files

| Input | Coverage |
| --- | --- |
| Runtime image | Installed OS and Python packages in the saved image. |
| Frontend and external UI inputs | Frozen npm dependencies, lockfile audits, and the pinned Luigi CDN inventory. |
| Build and test environments | Saved Python and frontend images, including their OS updates and npm tool. |
| Source | Dependency and secret scans of the saved source inputs. |

Record the source commit, artifact checksums, immutable image digest, scanner
and database versions, findings, accepted risks, and coverage limits. Keep
candidates for seven days and scan records and CycloneDX JSON SBOMs for 90 days,
including failed scans. Keep release inventories, the security manifest,
source inputs, and scan records as release assets.

Deployment services and standalone CI tools are outside these scans. Scanners
can miss vendored or dynamically loaded components. An SBOM does not replace
a vulnerability scan, and checksums do not establish build origin.

### Daily release scans

The Release security workflow checks the latest stable release and the newest
RC for a newer version. With no stable release, it checks the newest RC.
Drafts and older RCs are excluded. Manual runs accept older published tags;
empty input uses the defaults, and unknown tags fail.

Scans use saved release files, the manifest commit, checksums, and immutable
image digest without rebuilding or replacing releases. Default-branch source
scans do not check older published images.

## Dependency updates

Dependabot checks current image digests daily and Python, npm, Actions, and
hooks weekly. Minor and patch updates are grouped; majors are separate.
Review and test updates. Do not force audit fixes. Verify archive checksums
when changing `scripts/tools.json`, and review the npm and Luigi CDN pins.
The weekly Check tool updates workflow reports upstream versions for fixed
tools that Dependabot does not manage; review its saved report before updating.
The esbuild override avoids a binary with a vulnerable Go runtime; review
whether it is still needed when updating the frontend build tools.

## Release procedure

1. Prepare the changelog and release notes with changes, fixes, dependencies,
   known issues, and deployment requirements.
2. Verify a full successful CI run on the protected default branch for the
   exact release commit. After a documentation-only change, run CI manually.
3. Create an unsigned tag with `git tag <version> <commit>` and push it.
   Tags use `1.2.3` or `1.2.3-rc.1`; alpha and beta tags are also accepted.
4. The workflow saves a versioned candidate, smoke-tests it, and scans its
   runtime, build/test images, and source under the policy above.
5. Publication retrieves the candidate and reports by artifact ID, checks their
   source and checksums, then publishes the saved image without rebuilding.
   It verifies the registry digest and attaches the release files before
   publishing the draft. Prereleases do not update `latest`; older stable
   versions cannot move it backwards.
6. Documentation publication follows artifact publication. It saves each tagged
   version with mike; only the newest stable version sets `latest` and the
   default page. Older stable releases and prereleases keep their versioned URL.

The release workflow uses a shared concurrency group. After a partial
publication, keep the draft and the candidate and report artifact IDs. Retry
with those same files; do not move the tag or rebuild that release. A workflow
rerun uses the script at the tagged commit. If that script needs a fix, use
the corrected publisher with the saved files, or release a new version.

For a local candidate, use the planned version and source commit:

```bash
make candidate smoke-candidate security security-verify \
  VERSION=1.2.3-rc.1 SOURCE_COMMIT="$(git rev-parse HEAD)"
```

Candidates need a clean worktree. `CANDIDATE_FLAGS=--allow-dirty` permits local
checks but prevents publication. Keep each candidate directory until its
checks finish. Set `CANDIDATE_DIR` and `REPORTS_DIR` to keep separate local runs.

Release source archives include the documentation for that version. A failed
docs publication does not undo the artifacts; rerun that job from the same tag.

Configure GitHub Pages to serve the root of `gh-pages`, with custom domain
`workspace-r.versioneer.at`. The publication job writes the root CNAME. Configure
DNS and verify the domain and HTTPS in Pages before directing users to the site.
Local builds and workflow definitions do not verify those hosted settings.
