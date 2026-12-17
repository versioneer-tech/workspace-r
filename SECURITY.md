# Security policy

## Supported releases

Security fixes target the latest stable release and the newest release candidate
(RC) for a newer version. Until there is a stable release, fixes target the
newest RC. Use RCs for evaluation. A manual scan does not extend support.

<!-- markdownlint-disable-next-line MD033 -->
<a id="private-reports"></a>

## Report a vulnerability

Send private reports to **<oss@versioneer.at>** with the affected version or
image digest, impact, and reproduction steps using sample data. Keep credentials,
kubeconfigs, and user data out of reports. Maintainers coordinate fixes and
disclosure with the reporter.

<!-- markdownlint-disable-next-line MD033 -->
<a id="checks-and-release-policy"></a>

## Build and release checks

CI uses the [local check commands](CONTRIBUTING.md#checks). Documentation-only
changes run file and documentation checks. Full CI also runs tests in Docker
and checks a saved candidate. The final job rejects failed, cancelled,
missing, and unexpectedly skipped jobs. Require `required_checks` in branch
rules to block merges on failed checks. The workflow checks the protected
branch flag and ancestry for releases. It does not verify signatures.

| Scan | Coverage |
| --- | --- |
| Files | Current source and redacted secret checks. |
| Dependencies | Trivy scans saved source, including the Python and npm locks. Native audits use the pinned npm tool image for both npm locks and independently block HIGH and CRITICAL findings. |
| Candidate | Saved runtime and build images, their inventories, and the saved source. |

### Dependency updates and tool installation

[Dependabot](.github/dependabot.yml) checks image updates daily and Python,
npm, Actions, and hook updates monthly. The daily image and weekly fixed-tool
reports cover other pinned inputs. Actions and hooks use full SHAs, images use
digests, and downloaded tools use fixed checksums. Follow
[dependency maintenance](CONTRIBUTING.md#maintain-dependencies) when updating pins.

### Local candidate checks

Use the [candidate check procedure](CONTRIBUTING.md#local-candidate-checks)
to build, smoke-test, scan, and verify a local image.

### Candidate and publication

Follow the [release procedure](CONTRIBUTING.md#candidate-and-publication)
to publish the checked candidate.

### Scan policy

CRITICAL and HIGH findings block release until fixed or covered by a current
risk acceptance. All findings stay in the reports, with unfixed HIGH findings
also listed separately.

Secret findings, unsupported image OS, failed checks, and missing required
inventories, reports, or SBOMs also block release.

Keep temporary risk acceptances in
[vulnerability-exceptions.json](scripts/vulnerability-exceptions.json).
Record the acceptance date (`accepted_on`) and reviewer email (`accepted_by`).
Image exceptions match the exact image digest, severity, and listed advisories.
Set `accepted_reason` when deferring an available fix. Dependency exceptions
apply only to unfixed HIGH findings and match the exact advisory, package,
version, and inventory checksum. Review entries against the current candidate
and supported releases. Remove entries when these scans no longer need them.

The UI build exception covers only the reviewed copy of `tar` bundled with
npm. It also checks the Node base image digest, npm archive checksum, and
frontend lockfile checksum. It stops applying on its expiry date (UTC).
It does not cover the runtime or native npm audits.

### Daily scans and retention

The [daily workflow](.github/workflows/security-daily.yaml) scans the supported
published releases from saved artifacts. It checks the tag commit, publication
record, checksums, and image digest. It applies the current policy and
vulnerability data without rebuilding the release. For a manual scan, enter published tags
separated by commas. Leave the input empty to scan the supported releases.
Missing release evidence fails the scan. Maintainers assess and follow up on
failed scans.

Workflow candidates are kept for seven days. Reports and SBOMs are kept for 90
days, including failed scans. Release assets retain the published scan records.

### Coverage and verification limits

Tests use sample data and mocked Kubernetes. Live provider deployments and
browser login need separate checks. Deployed services and standalone CI tools
are outside the candidate scans. Scanners can miss vendored or dynamically
loaded components. Checksums identify file contents. Build origin needs
separate verification.

## Deployment boundary

Restrict backend access to an OpenID Connect gateway and use TLS. The gateway
must validate token signatures, algorithms, issuer, audience, expiry, and
not-before times. The API relies on those checks, validates its own audience,
and maps token roles to permissions. Use `AUTH_MODE=gateway` in deployments.

Workspace roles control access to shared service credentials and the workspace
client secret. Give agents only selected access tokens and keep renewal and
client credentials with a human or trusted issuer. Exclude credentials and
tokens from logs. See [permissions](docs/permissions.md) and
[human and agent access](docs/workspace-tokens.md).

Issued tokens and download URLs can remain usable after logout or access
removal. Static service credentials need separate revocation or rotation.
Follow the [operator guide](docs/operations.md) to set up providers and identity,
and verify access on the deployed platform.
