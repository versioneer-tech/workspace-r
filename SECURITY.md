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

Restrict backend access to an OpenID Connect gateway and use TLS. The gateway
must validate token signatures, algorithms, issuer, audience, expiry, and
not-before times. The API trusts this validation, checks its audience, and
maps roles. Use `AUTH_MODE=gateway`; `AUTH_MODE=no` is for local development.

Workspace roles control access to shared service credentials and the workspace
client secret. Give agents only selected access tokens and keep renewal and
client credentials with a human or trusted issuer. Do not log tokens or
credential responses. See [permissions](docs/permissions.md) and
[human and agent access](docs/workspace-tokens.md).

Issued tokens and download URLs can remain usable after logout or access
removal. Static service credentials need separate revocation or rotation.
Follow the [operator requirements](docs/operations.md) for provider setup,
Kubernetes permissions, identity policy, and cleanup. Application source and
readiness indicators alone do not prove deployed enforcement or client access.

## Checks and release policy

CI checks source, dependencies, and saved runtime and build images. The daily
workflow scans supported published releases without rebuilding them. Missing release
evidence fails the scheduled scan. A failed daily scan needs a maintainer's
assessment and follow-up.

CRITICAL and HIGH findings block release until fixed or covered by a current
risk acceptance. All findings stay in the reports.

Secret findings, unsupported image OS, failed checks, and missing required
inventories, reports, or SBOMs also block release.

Tests use sample data and mocked Kubernetes. They do not verify a live provider
deployment or browser login. Scanners can miss vendored or dynamically loaded
components; deployed services and standalone CI tools are outside these scans.
Checksums identify content, not trusted build origin. Maintainers use the
[check and release procedures](CONTRIBUTING.md#ci-and-security-checks).

### Temporary vulnerability exceptions

Each acceptance names the finding, its owner, the reason, and an expiry date.
Explain the mitigation, or why none is available. Limit acceptance to the
reviewed image or dependencies.

CI checks the current records and expiry before publication. Acceptance ends
at the start of the expiry date in UTC. Review it before renewal.

The [current acceptance](scripts/vulnerability-exceptions.json) covers only
the reviewed npm-bundled tar package in the UI build image. It requires the
recorded build inputs, package identity, and listed advisories.
