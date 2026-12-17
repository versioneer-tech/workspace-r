<!-- markdownlint-disable-next-line MD033 -->
# <img src="images/versioneer-logo.png" height="48" alt="Versioneer logo" /> workspace-r

[![CI & Trivy](https://img.shields.io/github/actions/workflow/status/versioneer-tech/workspace-r/pr.yaml?branch=main&event=push&label=CI%20%26%20Trivy)](https://github.com/versioneer-tech/workspace-r/actions/workflows/pr.yaml?query=branch%3Amain+event%3Apush)
[![Image version](https://img.shields.io/github/v/tag/versioneer-tech/workspace-r?include_prereleases&sort=semver&label=image)](https://github.com/versioneer-tech/workspace-r/pkgs/container/workspace-r)
[![License](https://img.shields.io/github/license/versioneer-tech/workspace-r)](LICENSE)

workspace-r is the web UI and HTTP API for workspaces on Kubernetes.
Provider Storage manages buckets. Provider Datalab supplies members, databases,
volumes, virtual clusters, and S3 exports. When both providers use the same
resource name, workspace-r shows them as one workspace.

Open `/workspaces` on your installation and select a workspace. The dashboard
shows services and how to connect to them. Use **Management** to request changes
that the providers apply.

## Documentation

Browse the [published documentation](https://workspace-r.versioneer.at/)
and choose your release in the version menu. See the [changelog](CHANGELOG.md)
for release notes.

<!-- markdownlint-disable-next-line MD033 -->
<a id="deployment"></a>

| I want to… | Start here |
| --- | --- |
| Connect to a service or manage resources | [Manage a workspace](docs/workspace-management.md) |
| Sign in with kubectl or give an agent selected access | [Human and agent access](docs/workspace-tokens.md) |
| Check which role or credential I need | [Permissions](docs/permissions.md) |
| Use the HTTP API | [API reference](docs/api.md) |
| Deploy or troubleshoot the platform | [Operations](docs/operations.md) |

See [Architecture](docs/architecture.md) for how workspace-r, the providers,
and the identity gateway work together.

## Development

<!-- markdownlint-disable-next-line MD033 -->
<a id="setup"></a><a id="build-and-run"></a><a id="checks"></a>

See [Contributing](CONTRIBUTING.md#development) to set up a checkout, run the
API and UI locally, and select the required checks.

## Security

See the [security policy](SECURITY.md) for private vulnerability reports,
supported releases, and deployment requirements.

## Origins

workspace-r is based on [rm-workspace-api](https://github.com/EOEPCA/rm-workspace-api),
originally developed as part of the [EOEPCA project](https://eoepca.org/).

## License

[Apache 2.0](LICENSE)
