# Contribute

Open an issue before a large change. For bugs, include the affected version,
expected result, and steps to reproduce it with sample data. Report
[vulnerabilities privately](SECURITY.md#report-a-vulnerability).

Keep pull requests focused. Describe the change and list the checks that
passed, failed, or couldn't run. Add tests for required behavior, known bugs,
or material risks. Sign your commits and use Conventional Commit messages.

Contributions use [Apache-2.0](LICENSE). Keep copyright notices.

## Development

### Setup

For backend development, install Git and the Python and uv versions in the
[Dockerfile](Dockerfile). From the repository root, install the locked dependencies.

```bash
uv sync --locked --extra prod
```

### Build and run

#### Preview the UI with sample data

Install Python 3 and the Node.js and npm versions in the [Dockerfile](Dockerfile).
Start in `workspace_ui/management`. Review the package install scripts before
running `npm rebuild`.

```bash
npm ci --ignore-scripts
npm rebuild
npm run shell+dev
```

Open `http://localhost:8181`. The read-only preview uses ports 8181 and 9000
and runs without a cluster.

#### Run against a development cluster

Stop the preview. Use an isolated cluster with the [required providers and permissions](docs/operations.md#provider-configuration).
Replace the kubeconfig path and start the API from the repository root.
Keep it on localhost because `AUTH_MODE=no` grants global admin access
without authentication.

```bash
AUTH_MODE=no UI_MODE=ui FRONTEND_URL=http://localhost:9000 \
KUBECONFIG=/path/to/config \
uv run --locked uvicorn workspace_api:app --reload --port 8181
```

In another terminal, run `npm run dev` in `workspace_ui/management` after
installing the UI dependencies above. Open `http://localhost:8181/workspaces`.
The shell loads the UI from port 9000.
Use [gateway mode](docs/operations.md#identity-provider-and-proxy-dependencies)
to test scoped credentials.

#### Serve built assets

With Docker and rsync installed, run `workspace_ui/build_dist.sh` from the
repository root. Start the API with `UI_MODE=ui` and leave `FRONTEND_URL`
unset. Rebuild after UI changes.

To build a local image with the API and UI, run this from the repository root.

```bash
docker build --pull --build-arg VERSION=0.0.0+local -t workspace-r .
```

### Checks

Install Git, Make, Docker, and the Python version in the [Dockerfile](Dockerfile).
Docker supplies Node.js and npm for tests and audits. The tool installer
supports Linux AMD64. From the repository root, run these commands.
`make ci-setup` installs uv, Trivy, Gitleaks, and crane in `build/tools/`
and syncs Python dependencies.

```bash
make ci-setup
python3 scripts/ci-checks.py --base origin/main
make check-docs
```

For Git hooks, install uv on your `PATH` and run
`uv run --locked pre-commit install` after `make ci-setup`.

If the selector prints `docs_only=false`, also run the [local candidate checks](#local-candidate-checks).
Empty or unavailable comparisons, manual CI, and releases require full checks.
The final CI result is `required_checks`.

`make check-docs` checks files, secrets, Python, links, and dependency pins,
then builds the site. Preview it with `uv run --locked mkdocs serve`.

| Task | Command |
| --- | --- |
| Backend tests with mocked Kubernetes | `uv run --locked pytest workspace_api/tests` |
| Backend and UI tests in Docker, Python lint and types | `make check-runtime` |
| UI tests, lint, and production build | In `workspace_ui/management`, run `npm test`, `npm run lint`, and `npm run build`. |

Local UI tests need Bash and Python 3.10 or later. They check the
[AWS commands](workspace_ui/management/src/services/awsCli.ts) and
[bucket config](workspace_ui/management/src/services/templates/aws-config.ini).
Backend tests run the [export login helper](workspace_api/export_credentials.py)
with sample credentials and a simulated identity provider. For live checks,
use an isolated cluster and [test access](docs/operations.md#check-access).

### Maintain dependencies

Update manifests and locks together. Review the [daily image report](.github/workflows/image-updates.yml)
and [weekly tool report](.github/workflows/tool-updates.yml). Verify image
digests and [tool checksums](scripts/tools.json), review install scripts,
and test changes before merging. Review audit fixes individually.
See the [update schedule](SECURITY.md#dependency-updates-and-tool-installation).

<!-- markdownlint-disable-next-line MD033 -->
<a id="ci-and-security-checks"></a>

## Local candidate checks

After [setup](#setup) and `make ci-setup`, run the following from the
repository root. You need Docker, registry access, and current vulnerability
data. For uncommitted changes, add `CANDIDATE_FLAGS=--allow-dirty` to the
make command. Publication requires a clean checkout.

```bash
mkdir -p build
run_dir="$(mktemp -d "$PWD/build/candidate-check.XXXXXX")"
make candidate smoke-candidate security security-verify \
  VERSION=0.0.0-rc.1 \
  CANDIDATE_DIR="$run_dir/candidate" REPORTS_DIR="$run_dir/reports"
```

Each run uses a fresh directory. The build runs backend and UI tests in
Docker. The smoke check starts the saved image, checks the bundled UI,
and sends a sample API request. Review `"$run_dir/reports/summary.md"`
and keep failed reports under the [scan policy](SECURITY.md#scan-policy).

<!-- markdownlint-disable-next-line MD033 -->
<a id="release-procedure"></a>

## Candidate and publication

1. Prepare release notes in [CHANGELOG.md](CHANGELOG.md). Merge signed commits
   and wait for `required_checks` to pass.
2. From a clean checkout, create an unsigned tag with
   `git -c tag.gpgSign=false tag <version> <commit>` and push the tag.
   Use `1.2.3` or `1.2.3-rc.1`. Alpha and beta tags also work.
3. Check `required_publication`, the [GitHub release](https://github.com/versioneer-tech/workspace-r/releases),
   and the versioned documentation. Compare the generated notes with the
   changelog. Check DNS, HTTPS, and provider links at [the published site](https://workspace-r.versioneer.at/).

The [release workflow](.github/workflows/tag.yaml) requires the tagged commit
on the protected default branch and full CI for that exact commit.
Maintainers verify signatures and branch rules separately.

- A successful default branch push, manual run, or earlier release attempt
  can supply full CI. A pull request run alone cannot qualify.
- The workflow waits up to 90 minutes for active CI. If only documentation
  checks ran or no run exists, it starts full CI.
- If CI failed, was cancelled, or is incomplete, publication stops unless
  another run qualifies.

The workflow builds, tests, and scans a versioned candidate. It retrieves
the candidate and reports by artifact ID, verifies them, publishes the saved
image as `v<version>`, and checks the registry digest. Documentation follows
the release assets on `gh-pages`.

Releases publish one at a time. Only the newest stable version across GitHub,
the registry, and the documentation can advance `latest`.

### Retry publication

Keep the draft, tag, and image. Investigate any scan failure first. Choose
**Re-run failed jobs** in the same Actions run. Re-running all jobs builds
another candidate with different artifact IDs.

Check the candidate and report IDs in `publication.json` and asset hashes in
`release-checksums.txt`. A retry verifies the tag, saved policy, and existing
assets before uploading. If the candidate expires after seven days, the IDs
are missing, or verification fails, keep the release intact and prepare a
new version.

### Rescan a release

Run [Release security](.github/workflows/security-daily.yaml) in GitHub Actions.
Enter published tags separated by commas or leave the field empty to scan
[supported releases](SECURITY.md#supported-releases).
