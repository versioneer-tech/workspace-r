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

| Finding | Result |
| --- | --- |
| CRITICAL, or HIGH with a fix | Block unless an active build-image exception applies |
| HIGH without a fix | Report separately; acceptance needs an owner, reason, mitigation, and review date |
| MEDIUM, LOW, UNKNOWN | Retain in reports |
| Unsupported image OS, scanner error, missing inventory/report/SBOM, audit failure, or secret finding | Block |

Tests use sample data and mocked Kubernetes. They do not verify a live provider
deployment or browser login. Scanners can miss vendored or dynamically loaded
components; deployed services and standalone CI tools are outside these scans.
Checksums identify content, not trusted build origin. Maintainers use the
[check and release procedures](CONTRIBUTING.md#ci-and-security-checks).

### Temporary vulnerability exceptions

The [exception record](scripts/vulnerability-exceptions.json) lists accepted
advisories, the owner, reason, mitigation, and review period. The current
exception is limited to the reviewed npm-bundled tar package in the UI build
image. It requires the exact recorded build inputs and package identity.
Other copies, unlisted advisories, and mismatched or missing evidence stay
subject to the normal policy.

Acceptance starts on `accepted_on` and ends at the start of `expires_on`, in
UTC. Publication rechecks the current policy and expiry; a policy change
requires another scan. Reports retain accepted blockers separately from
unfixed HIGH findings. Exceptions do not repair packages or waive other checks.
