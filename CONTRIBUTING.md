# Contributing

Open an issue before a large change. For a bug, include the affected version,
expected result, and steps to reproduce it. Use sample data and remove private
information.

Keep pull requests focused. Explain the behavior change and list completed
checks, failures, and checks that could not run. Add tests for required behavior,
a known defect, or a material risk. Update dependency manifests and lockfiles
together. Use signed commits and Conventional Commit messages.

Follow the [development and check instructions](README.md#development).
The UI's private export command comes from
[`private_export.py`](workspace_ui/management/src/services/templates/private_export.py);
edit that template to change the Python helper.

Contributions use [Apache-2.0](LICENSE). Keep copyright notices. Send private
vulnerability reports through the [security policy](SECURITY.md#private-reports).

## CI and security checks

Use the [local check targets and selector](README.md#checks). Documentation-only
changes need file and documentation checks; other changes, manual CI, and
release calls need full checks. Units mock Kubernetes; candidate smoke checks
use sample data. They do not verify a live deployment or browser login.
The final CI status is `required_checks`; configure branch rules to require it.

Follow the [security policy](SECURITY.md#checks-and-release-policy). After a
policy change, build and scan a fresh candidate, then verify its saved evidence.
Use a new candidate and reports directory for each run:

```bash
make candidate smoke-candidate security security-verify \
  VERSION=1.2.3-rc.1 SOURCE_COMMIT="$(git rev-parse HEAD)" \
  CANDIDATE_DIR=build/local-candidate REPORTS_DIR=build/local-security
```

Candidates need a clean worktree. `CANDIDATE_FLAGS=--allow-dirty` permits local
checks but prevents publication. Review `summary.md` for findings, errors, and
exception expiry. Keep failed reports for assessment; do not renew exceptions
to make checks pass. Publication rechecks the policy checksum and review period.

[Dependabot](.github/dependabot.yml) checks images daily and language, Actions,
and hook updates monthly. Review the weekly fixed-tool and daily image reports.
Test updates, keep lockfiles current, and verify checksums when changing
[fixed tools](scripts/tools.json). Do not force audit fixes.

## Release procedure

1. Update the changelog and release notes with changes, security fixes, known
   issues, and deployment requirements. Merge with signed commits and wait for
   the selected checks to pass.
2. From a clean checkout, create and push an unsigned tag with Git:
   `git -c tag.gpgSign=false tag <version> <commit>`. Use `1.2.3` or
   `1.2.3-rc.1`; alpha and beta tags are also accepted.
3. Check publication, release assets, and versioned documentation. Assess any
   failed scan before retrying.

The [release workflow](.github/workflows/tag.yaml) verifies default-branch
ancestry and protection, and requires successful full CI for the exact commit.
It waits for active CI or calls full CI when only documentation checks or no
qualifying run exists. A PR run alone does not qualify. CI does not verify
commit signatures or exact branch rules and bypasses.

The workflow builds, smoke-tests, and scans a candidate, retrieves the candidate
and reports by artifact ID, and verifies them before publication. It publishes
the saved image without rebuilding and verifies the registry digest. Release
assets include source, SBOMs, and scan records; documentation follows artifacts.
Candidates are retained for seven days and scan reports for 90 days.

Publication is serialized. Prereleases do not advance `latest`, and older
stable versions cannot move aliases backward. After a partial publication,
retain the draft and candidate/report artifact IDs. Retry with those same files;
do not move the tag or rebuild the release. Retry failed documentation after
artifact publication. The final publication status is `required_publication`.

GitHub Pages serves the root of `gh-pages` at `workspace-r.versioneer.at`.
The docs job writes the root CNAME. Verify DNS, HTTPS, and versioned routes
after publication.
