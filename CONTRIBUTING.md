# Contribute

Open an issue before a large change. For a bug, include the affected version,
expected result, and steps to reproduce it. Use sample data and remove private
information.

Keep pull requests focused. Explain the behavior change and list completed
checks, failures, and checks that could not run. Add tests for required behavior,
a known defect, or a material risk. Update dependency manifests and lockfiles
together. Use signed commits and Conventional Commit messages.

Contributions use [Apache-2.0](LICENSE). Keep copyright notices. Send private
vulnerability reports through the [security policy](SECURITY.md#report-a-vulnerability).

## Development

### Setup

Use the Python and uv versions in the [Dockerfile](Dockerfile), plus Git, Make,
and Docker. For direct UI development, use the Node.js and npm
versions in the Dockerfile. Docker supplies both for tests and native audits.
Install rsync to copy built assets with `workspace_ui/build_dist.sh`.
Install dependencies and Git hooks from the repository root.

```bash
uv sync --locked --extra prod
uv run --locked python scripts/install-tools.py gitleaks
uv run --locked pre-commit install
```

The fixed tool installer supports Linux AMD64.

### Build and run

For a UI preview with sample data, run `npm ci --ignore-scripts` and
`npm rebuild` from `workspace_ui/management` after reviewing the package
install scripts. Run `npm run shell+dev` there and open
`http://localhost:8181`. The read-only preview uses ports 8181 and 9000.

To develop against a cluster, stop the preview and start the backend from the
repository root. This command disables gateway authentication for local
development. Keep the listener on localhost.

```bash
AUTH_MODE=no UI_MODE=ui FRONTEND_URL=http://localhost:9000 \
KUBECONFIG=/path/to/config \
uv run --locked uvicorn workspace_api:app --reload --port 8181
```

In another terminal, run `npm run dev` from `workspace_ui/management` after
installing the UI dependencies above. Open `http://localhost:8181/workspaces`.
The backend serves the application shell, which loads the UI from port 9000.
Use gateway mode when testing scoped credentials.

To serve built assets, run `workspace_ui/build_dist.sh` from the repository
root. Start the backend with `UI_MODE=ui` and leave `FRONTEND_URL` unset.
The backend then serves both the shell and UI. Rebuild after UI changes.

For [AWS CLI downloads](docs/workspace-management.md#aws-cli-access),
[`awsCli.ts`](workspace_ui/management/src/services/awsCli.ts) fills
[`aws-config.ini`](workspace_ui/management/src/services/templates/aws-config.ini).
For private exports it embeds
[`private_export.py`](workspace_ui/management/src/services/templates/private_export.py)
in the same file.

### Checks

Run `make ci-setup` to install uv, Trivy, Gitleaks, and crane in `build/tools/`
and sync the locked Python dependencies.
Select checks from the repository root.

```bash
python3 scripts/ci-checks.py --base origin/main
make check-docs
```

Run only `check-docs` if the selector prints `docs_only=true`. Otherwise,
also run the [local candidate checks](#local-candidate-checks). An empty
or unavailable comparison selects full checks. Manual CI and release calls
also select full checks.

`check-docs` runs file, secret, Python, link, and pin checks and builds the
site. Preview it with `uv run --locked mkdocs serve`. The candidate build
runs backend and frontend tests once in Docker. The final CI status is
`required_checks`. See [Build and release checks](SECURITY.md#build-and-release-checks).

Use these targets for focused feedback during development.

| Check | Command |
| --- | --- |
| Backend and frontend tests in Docker, Python lint and types | `make check-runtime` |
| Backend units with mocked Kubernetes | `uv run --locked pytest workspace_api/tests` |
| Frontend units, lint, and production assets | `npm test`, `npm run lint`, and `npm run build` from `workspace_ui/management`. |

Running `npm test` locally requires Bash and Python 3.10 or later. The AWS
tests run the downloaded helper with synthetic credentials. They need no AWS
CLI installation or live identity provider.

Live provider checks need an isolated cluster, installed providers, and a
separate choice of target and access.

### Maintain dependencies

Update manifests and locks together. Review the weekly
[fixed-tool report](.github/workflows/tool-updates.yml) and the daily
[image report](.github/workflows/image-updates.yml). Check the corresponding
digests or checksums before changing image or [tool](scripts/tools.json) pins.
Review install scripts and repeat the relevant checks. Avoid automatic audit
fixes. See the [dependency update schedule](SECURITY.md#dependency-updates-and-tool-installation).

<!-- markdownlint-disable-next-line MD033 -->
<a id="ci-and-security-checks"></a>

## Local candidate checks

After [setup](#setup) and `make ci-setup`, use a fresh candidate and report
directory for each run. This needs Docker, registry access, and current
vulnerability data.

```bash
mkdir -p build
run_dir="$(mktemp -d "$PWD/build/candidate-check.XXXXXX")"
make candidate smoke-candidate security security-verify \
  VERSION=0.0.0-rc.1 \
  CANDIDATE_DIR="$run_dir/candidate" REPORTS_DIR="$run_dir/reports"
```

The smoke check starts the saved image and tries a sample API request and
the bundled UI. The scan saves SBOMs and reports. Read
`"$run_dir/reports/summary.md"` for findings and errors. Keep failed reports
for review under the [scan policy](SECURITY.md#scan-policy).

Use a clean worktree for a publishable candidate. Add
`CANDIDATE_FLAGS=--allow-dirty` to the make command when checking local changes.

<!-- markdownlint-disable-next-line MD033 -->
<a id="release-procedure"></a>

## Candidate and publication

1. Update [CHANGELOG.md](CHANGELOG.md). Merge signed commits and wait for the
   selected checks to pass.
2. From a clean checkout, create and push an unsigned tag with Git:
   `git -c tag.gpgSign=false tag <version> <commit>`. Use `1.2.3` or
   `1.2.3-rc.1`; alpha and beta tags are also accepted.
3. Check the [GitHub release](https://github.com/versioneer-tech/workspace-r/releases),
   its assets, and the documentation for that version. Review the generated
   release notes against the prepared notes. Assess any failed scan before retrying.

The [release workflow](.github/workflows/tag.yaml) checks that the commit is
on the protected default branch. Full CI for that commit can come from a push
or manual run on the default branch, or from an earlier release attempt.
A successful PR alone does not qualify. The workflow waits up to 90 minutes
for active CI. If no full run exists and only documentation checks passed
or no checks ran, the workflow calls full CI at the tag. A failed, cancelled,
or incomplete run without a qualifying success blocks automatic fallback.
The workflow checks the branch protection flag and commit ancestry again
before publication.
Maintainers verify signatures and effective branch rules separately.

The workflow builds, smoke-tests, and scans the versioned candidate. The
publication job retrieves the candidate and reports by artifact ID, verifies
them, and publishes the saved image under `v<version>`. It checks the registry
digest. Release assets include source, SBOMs, and scan records. The workflow
publishes versioned documentation after the release assets.

Releases publish one at a time. GitHub generates release notes from the
changes since the preceding release. Only a stable release at least as recent
as all published stable versions in GitHub, the registry, and the documentation
can advance `latest`. Check `required_publication` for the overall result.

### Retry publication

If publication or documentation fails, keep the draft, tag, and image.
Choose **Re-run failed jobs** in the same Actions run. Re-running all jobs
builds a different candidate and changes the artifact IDs.

Check the candidate and report IDs in `publication.json` and the asset hashes
in `release-checksums.txt`. A retry checks the tag, saved scan policy, and
existing assets before resuming uploads. If the original pair has expired
after seven days, the draft lacks its identity, or verification fails, stop
the retry and prepare a new version. Keep the existing release intact.

GitHub Pages serves `gh-pages` at `workspace-r.versioneer.at`. After publication,
check DNS, HTTPS, the versioned route, and links to the provider guides. The
site root is set when the first stable version publishes.
