# Security

## Private reports

Send vulnerability reports to **<oss@versioneer.at>**. Do not open a public issue
with exploit details. Include the affected version or image digest, impact,
steps to reproduce with synthetic data, and any available mitigation. Never
send live tokens, passwords, kubeconfigs, or user data.

The maintainers assess reports and coordinate a fix and disclosure with the
reporter. Response times and additional supported release lines are not yet
defined. Automated scan defaults cover the latest stable release and the newest
release candidate for a newer version, or the newest candidate if no stable
release exists. Older tags can be scanned manually.

## Deployment boundary

Use `AUTH_MODE=gateway` behind an OpenID Connect gateway. The gateway must
validate signatures, allowed algorithms, trusted issuers, audience, expiry,
and not-before times. Restrict backend access to the gateway. The API decodes
incoming JWT claims, checks its audience, and maps roles; it does not verify
incoming signatures, issuer, or time claims. Direct backend access can bypass
the gateway's token validation. `AUTH_MODE=no` grants a development identity
and must stay local. Unsupported mode values stop startup.

Workspace token issuance verifies returned tokens against the published
workspace issuer and its HTTPS JWKS. It also checks time claims, audience,
subject where applicable, scopes, and restricted roles. These checks do not
replace incoming request validation.

Grant the API ServiceAccount only the resource and Secret access listed in
[README.md](README.md#authentication-and-cluster-access). Keep workspace client secrets on the server. Place the API and its
service dependencies behind TLS. Provider and identity-provider permissions
remain separate deployment controls.

[Permissions](docs/permissions.md) defines credential access. OAuth2 client
secrets are never exported. Vcluster credentials and S3 exports require actual
profile grants before resolution; global API permissions do not supply them.
API-only S3 callers cannot fall back to backend keys. Export session credentials
use the caller's verified access token and are not stored by the server.

Volume creation needs workspace management permission. Binding changes need
virtual-cluster management permission. The API rejects duplicate source and
target bindings and uses the Datalab resource version to reject concurrent
updates. Pending removal records survive API restarts. Rebinding remains
blocked until provider reconciliation, resource cleanup, and host consumer
checks pass. Direct Datalab changes outside the API must preserve these rules;
the provider's duplicate check runs during reconciliation.

One virtual binding does not ensure one consuming Pod. The provider currently
declares `ReadWriteOnce`, which permits multiple Pods on one node. A strict
single-Pod requirement needs `ReadWriteOncePod` and compatible storage and
virtual-cluster support. This API change does not change the volume access mode.

## Checks and release policy

The workflows and local targets are defined in README.md. On 2026-11-29,
the public GitHub API reported `main` as unprotected and no repository rulesets.
Required checks and signed commits are not enforced on that branch. A maintainer
must configure the rules and verify their scope, bypasses, dependency alerts,
and successful hosted runs after these changes are pushed.

Vulnerability scans retain all severities. They block CRITICAL findings,
HIGH findings with an available fix, unsupported runtime operating systems,
scanner errors, and missing inventories or reports. Unfixed HIGH findings are
reported separately and do not fail the check. An acceptance requires an owner,
reason, available mitigation, and review date.
Blocking daily results need a maintainer to assess and own the finding.

Record unfixed HIGH acceptances in
[`scripts/vulnerability-exceptions.json`](scripts/vulnerability-exceptions.json).
Match `Target`, `VulnerabilityID`, `PkgName`, and `InstalledVersion` from the
report. Supply `owner`, `reason`, `mitigation`, and a `review_date` in
`YYYY-MM-DD` form. Expired or incomplete entries do not count as accepted.
These entries cannot waive CRITICAL findings, fixed HIGH findings, or scanner
errors.

Candidates are retained for seven days; scan records and CycloneDX JSON SBOMs
are retained for 90 days, including failed scans. Releases retain the security
manifest, inventories, and scan records as assets. Each inventory is tied to
the image, input checksums, and source commit. The scan record contains tool
and database versions, findings, accepted risks, and coverage limits.

Coverage includes installed runtime OS and Python packages, frozen frontend
dependencies, and saved Python/frontend build and test environments. These
environments include OS updates and the fixed npm tool. Their archives and
digests are release assets, so daily scans check the same bytes. Pinned base
image references are recorded as build inputs. Standalone CI lint and scan
tools are pinned but are outside the saved build-image inventories. The Luigi
shell loads an external CDN component; its version and inventory must be
recorded separately. Scanner matching can miss vendored, dynamically loaded,
or external service components. PostgreSQL, Valkey, Kubernetes, providers,
the gateway, and the identity provider are deployment dependencies and are
outside the application image scan. An SBOM is an inventory, not a
vulnerability check.

Only publication jobs receive write permissions. Pull request checks do not
receive publication credentials. Candidates are smoke-tested and retained
before security checks. Publication requires complete passing scans, retrieves
artifacts by ID, and checks findings against the current policy and acceptance
dates. Publication must preserve their checked image digest and must not rebuild.
Stable aliases must not move to older versions.
See the release procedure for partial publication recovery.

Checksums identify content. Build attestations and consumer verification of
build origin are deferred.
