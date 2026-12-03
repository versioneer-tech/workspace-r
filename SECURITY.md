# Security

## Private reports

Send private reports to **<oss@versioneer.at>** with the affected version or
image digest, impact, and reproduction steps using sample data. Do not send
credentials, kubeconfigs, or user data. Maintainers coordinate fixes and
disclosure with the reporter.

## Supported releases

Security fixes target the latest stable release and newest RC for a newer
version, or the newest RC alone when no stable exists. RCs are for evaluation.
Older releases and unreleased `main` builds have no support commitment.
Reports are welcome; a manual scan does not extend support.

## Deployment boundary

Restrict backend access to an OpenID Connect gateway. The gateway must validate
token signatures, algorithms, issuer, audience, expiry, and not-before times.
The API trusts this validation, checks its audience, and maps roles.
Use `AUTH_MODE=gateway`, TLS, and the required [RBAC](#cluster-access).
`AUTH_MODE=no` gives a development identity and must stay local.

[Permissions](docs/permissions.md) defines credential access. S3 export resolution
also verifies tokens against the workspace issuer and signing keys. Keycloak
handles login, token issuance, exchange, renewal, and revocation.

## Provider configuration

| Provider | Kubernetes resource |
| --- | --- |
| Provider Storage | `Storage`, `versioneer.at/v1` |
| Provider Datalab | `Datalab`, `versioneer.at/v1` |

Install each provider's backing operators. Its CRD and Compositions must use
the listed API version. `GET /status` reports configuration switches, not
provider discovery or compatibility.

### Workspace environments

Configuration overrides use `storages.versioneer.at/name` for Storage and
`datalabs.versioneer.at/name` for Datalab. Both labels can be present; their
values do not filter choices. The API sets `spec.environmentName`, validates
both provider choices before creation, and limits override names to 63 characters.

Providers merge `default`, composition, selected override, and workspace-named
configs in that order. Later values replace earlier ones; nested maps keep
other fields and missing configs are skipped. The provider must support
`spec.environmentName`. CloudFerro also needs the project and
`storage.providerConfigName`. See [workspace creation](docs/workspace-management.md#create-a-workspace).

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

The last three rows support volume cleanup checks; the provider owns those resources.

### Volume binding cleanup

Datalab resource versions reject concurrent binding changes. Removed bindings
stay reserved in `workspace-api.versioneer.at/volume-binding-removals` until a
successful rebind clears them. Preserve this annotation in direct edits.

Rebinding needs a successful `Synced` condition for the current generation,
no old binding Objects or mount policies, and no host Pods using the published
PVC. Missing status or failed reads keep the reservation. Check reconciliation,
remaining consumers, and the RBAC above when blocked. See the
[volume guide](docs/workspace-management.md#volumes) for removal and storage limits.

### Identity provider and proxy dependencies

Enable device authorization, service accounts, and standard token exchange on
the confidential workspace client. Grant both human groups and the service
account all vcluster profiles, including cluster-admin, and S3 exports. Both human roles can read the
shared client secret; it permits issuance for any assigned service-account
profile. Give agents only selected access tokens and keep human roles off the
service account. See [human and agent access](docs/workspace-tokens.md).

Use optional scopes for each profile and `<workspace>:ws_api` for general service
credentials. Default scopes and `:interactive` must not add these roles. Omit
human roles from agent tokens. Enforce roles, scopes, and audiences at issuance;
a client policy is needed to limit exchange to source-token scopes.
Set the API audience in `data.iam.extraAudiences`; the provider adds the workspace
audience. Each must name an enabled client in the workspace realm.

Set token and session limits in Keycloak. Keep **Allow exchange token expiration
after subject token expiration** off and
`allowRefreshTokenInStandardTokenExchange: NO`. Keep renewal credentials with
the human or trusted issuer. Use online sessions to end renewal on logout.
Offline grants can survive it; the provider device helper requests `offline_access`.
See [Keycloak offline access](https://www.keycloak.org/docs/latest/server_admin/index.html#_offline-access).

Local JWT checks can accept issued tokens after logout, grant removal, or
revocation. Immediate rejection needs checks on every access path; source does
not establish this. Static service credentials need separate revocation or
rotation. See [token revocation](https://www.rfc-editor.org/rfc/rfc7009.html#section-3).

Declare S3 exports in `spec.s3.exports` and configure S3 routing. The provider
must publish ready `status.s3` endpoints and profiles with the declared name,
role, scope, signing identifier, and virtual bucket. See
[S3 export fields](docs/permissions.md#s3-exports).

Do not add anonymous login exceptions or log tokens or credential responses.
Published kubeconfigs are returned unchanged. After provider or API changes,
verify token claims, selected profiles, expiry, logout, revocation, and service
access; source does not prove deployed enforcement.

## Checks and release policy

CI uses the [local targets](README.md#checks): file and secret checks, strict
documentation, lint, types, backend and frontend units, and a production image.
The saved-image smoke test checks startup, version, health, UI assets, anonymous
denial, and a workspace read with sample data. Units mock Kubernetes; these
checks do not verify a live provider deployment or a browser login.

Documentation-only changes run file and documentation checks. Manual CI and
release calls run all checks. `required_checks` rejects failed, cancelled,
missing, or unexpectedly skipped jobs. Require this status in branch rules to
block merges; workflow definitions alone do not establish enforcement.
Check jobs have read access; only publication jobs receive write access.

### Scan policy

| Finding | Result |
| --- | --- |
| CRITICAL, or HIGH with a fix | Block unless an active build-image exception applies |
| HIGH without a fix | Report separately; acceptance needs an owner, reason, mitigation, and review date |
| MEDIUM, LOW, UNKNOWN | Retain in reports |
| Unsupported image OS, scanner error, or missing inventory, report, or SBOM | Block |

Native dependency audit failures and secret findings also block publication.
Maintainers must assess and own failed daily scans.

### Temporary vulnerability exceptions

The [exception policy](scripts/vulnerability-exceptions.json) records the owner,
reason, mitigation, tracking link, and acceptance period. Acceptance starts on
`accepted_on` and ends at the start of `expires_on`, in UTC.

The UI build exception covers blocking vulnerability findings, including new
CRITICAL findings, while the pinned Node image, npm archive checksum, and
frontend lockfile checksum match the saved candidate source. Other scan gates
remain active. Reports retain accepted findings. Publication checks the policy
checksum and applies the current policy and date again. Policy changes require
another scan. Review exceptions before renewal; acceptance does not fix packages.

### Coverage and retained files

| Input | Coverage |
| --- | --- |
| Runtime image | Installed OS and Python packages |
| Frontend and external UI | Frozen npm inputs, native audits, and pinned Luigi CDN inventory |
| Build and test images | Saved Python and frontend images, including OS updates and npm |
| Source | Saved dependency inputs and secret checks |

Keep candidates for seven days and scan records and CycloneDX JSON SBOMs for
90 days, including failed scans. Release assets retain source, inventories,
the security manifest, and scan records tied to the commit and image digest.
Deployment services and standalone CI tools are outside these scans. Scanners
can miss vendored or dynamically loaded components. Checksums identify content,
not trusted build origin.

### Daily release scans

The [Release security workflow](.github/workflows/security-daily.yml) scans the
latest stable release and newest RC for a newer version, or the newest RC alone
when no stable exists. It excludes drafts and superseded RCs. Manual runs can
select older published tags; unknown tags fail. Scans use saved files and the
immutable image digest without rebuilding or replacing releases.

## Dependency updates

[Dependabot](.github/dependabot.yml) checks images daily and Python, npm,
Actions, and hooks monthly. Routine minor/patch updates are grouped; majors are
separate. Python 3.12 and Node 22, including Node types, stay within the declared
application support ranges. Review and test updates; do not force audit fixes. Verify checksums
when changing [fixed tools](scripts/tools.json), and review npm and Luigi pins.
The weekly tool workflow reports inputs outside Dependabot's scope. Review the
esbuild override when updating frontend build tools.

Digest-only updates stay in separate PRs because Dependabot's
[group filters](https://docs.github.com/en/code-security/reference/supply-chain-security/dependabot-options-reference#update-types-groups)
support only SemVer levels. The daily [image report](.github/workflows/image-updates.yml)
compares all pinned build and hook image tags with their current digests.
Coordinate hook revision, version label, and container pins when updating hooks.
Supported security updates run when vulnerability alerts arrive, independent of
the monthly version schedule. Docker and pre-commit have no security-update PR
coverage; daily image reports and release scans remain required.

## Release procedure

1. Prepare the changelog and release notes with changes, fixes, dependencies,
   known issues, and deployment requirements. Merge with signed commits and
   wait for selected checks to pass.
2. From a clean checkout, create and push an unsigned tag with Git:
   `git -c tag.gpgSign=false tag <version> <commit>`. Tags use `1.2.3` or
   `1.2.3-rc.1`; alpha and beta tags are also accepted.
3. Check publication, release assets, and versioned documentation. Assess any
   failed scan before retrying.

The [release workflow](.github/workflows/tag.yaml) checks that the commit belongs
to the protected default branch. It reuses full CI for that exact commit from a
default-branch push, a manual run on that branch, or an earlier release attempt.
It waits up to 90 minutes for active CI. If no run exists, or only documentation
checks ran, it calls the shared full CI workflow at the tagged commit. A PR run
alone does not qualify. Failures, cancellations, unexpected skips, API errors,
and timeouts block publication without an automatic retry.

After qualification, the workflow rechecks branch protection, then builds,
smoke-tests, and scans the versioned candidate. Publication retrieves the
candidate and reports by artifact ID, checks their identity and contents,
and publishes the saved image without rebuilding. It verifies the registry
digest and attaches release notes, source, SBOMs, and scan records. Versioned
documentation follows artifacts. `required_publication` checks every required
job and accepts skipped full tests only after successful CI-reuse selection.
Prereleases do not advance `latest`; version
checks prevent older stable releases from moving aliases backward.

Publication is serialized. After a partial publication, retain the draft and
candidate/report artifact IDs. Retry publication with those same files; do not
move the tag or rebuild that release. A failed docs job can be retried after
artifact publication. CI checks the protected-branch flag; it does not verify
commit signatures or exact branch rules and bypasses.

For local candidate checks, use a separate directory for each run:

```bash
make candidate smoke-candidate security security-verify \
  VERSION=1.2.3-rc.1 SOURCE_COMMIT="$(git rev-parse HEAD)" \
  CANDIDATE_DIR=build/local-candidate REPORTS_DIR=build/local-security
```

Candidates need a clean worktree. `CANDIDATE_FLAGS=--allow-dirty` permits local
checks but prevents publication. Keep the candidate until its checks finish.

Configure GitHub Pages to serve the root of `gh-pages` with custom domain
`workspace-r.versioneer.at`. The docs job writes the root CNAME. Verify DNS,
HTTPS, and versioned routes before directing users to the site; a local build
does not verify hosted settings.
