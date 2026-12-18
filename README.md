<!-- markdownlint-disable-next-line MD033 -->
# <img src="images/versioneer-logo.png" height="48" alt="Versioneer logo" /> workspace-r

[![CI & Trivy](https://img.shields.io/github/actions/workflow/status/versioneer-tech/workspace-r/pr.yaml?branch=main&event=push&label=CI%20%26%20Trivy)](https://github.com/versioneer-tech/workspace-r/actions/workflows/pr.yaml?query=branch%3Amain+event%3Apush)
[![Image version](https://img.shields.io/github/v/tag/versioneer-tech/workspace-r?include_prereleases&sort=semver&label=image)](https://github.com/versioneer-tech/workspace-r/pkgs/container/workspace-r)
[![License](https://img.shields.io/github/license/versioneer-tech/workspace-r)](LICENSE)

workspace-r gives teams a web UI and HTTP API for their Kubernetes workspaces.
Provider Storage manages buckets. Provider Datalab manages members, databases,
caches, volumes, virtual clusters, and S3 exports. Resources with the same name
in both providers appear in one workspace.

## Documentation

Open `/workspaces` on your platform, sign in, and select a workspace.
Expand a service on the dashboard to get its connection details.
Workspace admins can add services and members under **Management**.

<!-- markdownlint-disable-next-line MD033 -->
<a id="deployment"></a>

| Task | Guide |
| --- | --- |
| Connect to a service or manage resources | [Manage a workspace](docs/workspace-management.md) |
| Sign in with kubectl or give an agent access | [Human and agent access](docs/workspace-tokens.md) |
| Check which role you need | [Permissions](docs/permissions.md) |
| Use the HTTP API | [API reference](docs/api.md) |
| Deploy or troubleshoot the platform | [Operations](docs/operations.md) |

See [Architecture](docs/architecture.md) for how the services work together.
Choose your release in the [published documentation](https://workspace-r.versioneer.at/)
or read the [changelog](CHANGELOG.md).

## Development

<!-- markdownlint-disable-next-line MD033 -->
<a id="setup"></a><a id="build-and-run"></a><a id="checks"></a>

Run `uv sync --locked --extra prod` from the repository root.
[Contributing](CONTRIBUTING.md#development) covers prerequisites, the UI
preview with sample data, local startup, and checks.

## Security

See the [security policy](SECURITY.md) for supported releases, private
reporting, and deployment requirements.

## Origins

workspace-r is based on [rm-workspace-api](https://github.com/EOEPCA/rm-workspace-api),
originally developed as part of the [EOEPCA project](https://eoepca.org/).

## License

[Apache 2.0](LICENSE)
