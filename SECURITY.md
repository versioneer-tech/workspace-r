# Security policy

## Supported releases

We provide security fixes for the latest stable release and the newest
release candidate (RC) for a later version. If there is no stable release,
we support the newest RC. Use RCs for evaluation.

<!-- markdownlint-disable-next-line MD033 -->
<a id="private-reports"></a>

## Report a vulnerability

Email **<oss@versioneer.at>** privately. Include the affected version or
image digest, impact, and steps to reproduce the issue with sample data.
Leave out credentials, kubeconfigs, and user data. Maintainers coordinate
fixes and disclosure with you.

<!-- markdownlint-disable-next-line MD033 -->
<a id="checks-and-release-policy"></a>

## Build and release checks

CI runs [file and documentation checks](CONTRIBUTING.md#checks) for every
change. Full CI also runs tests in Docker and scans a saved candidate.
The final job rejects failed, cancelled, missing, or unexpectedly skipped
jobs. To block merges on failure, require `required_checks` in branch rules.

<!-- markdownlint-disable-next-line MD033 -->
<a id="local-candidate-checks"></a><a id="candidate-and-publication"></a>

The [release workflow](.github/workflows/tag.yaml) checks
branch protection, commit ancestry, and full CI for the tagged commit.
Maintainers check signatures separately. See [local candidate checks](CONTRIBUTING.md#local-candidate-checks)
and [publication](CONTRIBUTING.md#candidate-and-publication).

| Scan | Coverage |
| --- | --- |
| Files | Current source and redacted secret checks |
| Dependencies | Trivy scans saved source, including the Python and npm locks. Native audits check both npm locks with the pinned npm image. |
| Images | Saved runtime and build images and their component inventories |

### Dependency updates and tool installation

[Dependabot](.github/dependabot.yml) checks images daily and Python, npm,
Actions, and hooks monthly. Daily image and weekly tool reports cover other
pins. Actions and hooks use full commit SHAs, images use digests, and
downloaded tools use fixed checksums. See [dependency maintenance](CONTRIBUTING.md#maintain-dependencies).

### Scan policy

HIGH and CRITICAL findings block release unless a current risk acceptance
covers them. Native npm audits block HIGH and CRITICAL findings independently.
Reports retain all severities and list unfixed HIGH findings separately.

Secret findings, unsupported image operating systems, failed checks,
and missing inventories, reports, or software bills of materials (SBOMs)
also block release.

Record [temporary exceptions](scripts/vulnerability-exceptions.json) with
the advisory, severity, acceptance date (`accepted_on`), and reviewer email
(`accepted_by`). Give an `accepted_reason` when deferring an available fix.

- Image exceptions must match the exact image digest.
- Dependency exceptions cover only unfixed HIGH findings and must match
  the package, version, and inventory checksum.
- The UI build exceptions cover only npm's bundled `tar`. Each requires
  the pinned Node image digest, npm archive checksum, and UI lockfile
  checksum. It expires at 00:00 UTC on the listed date and excludes the
  runtime and native audits.

Review exceptions against the current candidate and supported releases.
Remove entries that no longer apply.

### Daily scans and retention

The [daily workflow](.github/workflows/security-daily.yaml) rescans supported
published releases with current policy and vulnerability data. It verifies
the tag commit, publication record, checksums, and image digest against
the saved artifacts. Missing evidence fails the scan. Maintainers investigate
failures.

A [manual rescan](CONTRIBUTING.md#rescan-a-release) does not extend support.

CI retains candidates for seven days and reports and SBOMs for 90 days,
including failed scans. Published scan records remain with the release.

### Coverage and verification limits

Tests use sample data and mocked Kubernetes. Live providers and browser
login need separate checks. Candidate scans exclude deployed services and
standalone CI tools. Scanners can miss vendored or dynamically loaded code.
Checksums verify file contents. Build origin needs separate verification.

## Deployment boundary

Restrict API access to a TLS gateway with OpenID Connect. The gateway must
validate token signatures, algorithms, issuer, audience, expiry, and
not-before times. In `AUTH_MODE=gateway`, the API relies on the gateway,
verifies its own audience, and applies [workspace permissions](docs/permissions.md).

Both human workspace roles can read the shared client secret. Give agents
only [scoped access tokens](docs/workspace-tokens.md#agent-access). Keep
credentials and tokens out of logs.

Tokens and download links can remain valid after logout or access removal.
Revoke or rotate static credentials separately. Follow the [operator guide](docs/operations.md)
to configure the gateway and verify access.
