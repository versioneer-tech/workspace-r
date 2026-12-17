# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

"""Reuse full CI for the release commit or select the shared fallback."""

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

ALWAYS = {"changes", "documentation", "required_checks"}
FULL = ALWAYS | {"security_checks"}


def api(path: str) -> Any:
    result = subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True, timeout=60)
    return json.loads(result.stdout)


def pages(path: str, key: str) -> Iterator[dict[str, Any]]:
    page = 1
    while True:
        batch = api(f"{path}per_page=100&page={page}")[key]
        yield from batch
        if len(batch) < 100:
            return
        page += 1


def jobs_for(repository: str, run: dict[str, Any]) -> dict[str, str | None]:
    path = f"repos/{repository}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?"
    return {job["name"]: job["conclusion"] for job in pages(path, "jobs")}


def docs_only(jobs: dict[str, str | None]) -> bool:
    return all(jobs.get(name) == "success" for name in ALWAYS) and jobs.get("security_checks") == "skipped"


def require_protected_branch(repository: str, commit: str | None = None) -> str:
    branch = api(f"repos/{repository}")["default_branch"]
    info = api(f"repos/{repository}/branches/{quote(branch, safe='')}")
    if info.get("protected") is not True:
        message = "The default branch must be protected before publication"
        raise ValueError(message)
    if commit:
        comparison = api(f"repos/{repository}/compare/{quote(commit, safe='')}...{quote(branch, safe='')}")
        if comparison["merge_base_commit"]["sha"] != commit:
            message = "Release commit must belong to the protected default branch"
            raise ValueError(message)
    return str(branch)


def release_attempts(repository: str, commit: str, current_run: int, report: Callable[[str], None]) -> tuple[bool, list[str]]:
    failures = []
    # A publication retry can reuse full CI from an earlier release attempt.
    for run in pages(f"repos/{repository}/actions/workflows/tag.yaml/runs?head_sha={quote(commit)}&", "workflow_runs"):
        if run["head_sha"] != commit or run["event"] != "push" or (run["id"] != current_run and run["status"] != "completed"):
            continue
        latest = run["run_attempt"] - (run["id"] == current_run)
        for attempt in range(latest, 0, -1):
            all_jobs = jobs_for(repository, {**run, "run_attempt": attempt})
            prefix = "full_tests / "
            jobs = {name.removeprefix(prefix): result for name, result in all_jobs.items() if name.startswith(prefix)}
            link = f"{run['html_url']}/attempts/{attempt}"
            if all(jobs.get(name) == "success" for name in FULL):
                report(f"Reuse full release CI for `{commit}`: {link}")
                return True, []
            if jobs or ("full_tests" in all_jobs and all_jobs["full_tests"] != "skipped"):
                failures.append(f"{link}: full CI failed or is incomplete")
    return False, failures


def wait_for_ci(pending: list[dict[str, Any]], announced: set[int], deadline: float, report: Callable[[str], None]) -> None:
    for run in pending:
        if run["id"] not in announced:
            report(f"Wait for CI for `{run['head_sha']}`: {run['html_url']}")
            announced.add(run["id"])
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        message = "Timed out waiting for CI; publication remains blocked"
        raise ValueError(message)
    time.sleep(min(30, remaining))


def completed_run(repository: str, run: dict[str, Any]) -> str | None:
    if run["conclusion"] != "success":
        return str(run["conclusion"])
    jobs = jobs_for(repository, run)
    if all(jobs.get(name) == "success" for name in FULL):
        return None
    if docs_only(jobs):
        return "documentation"
    missing = ", ".join(f"{name}={jobs.get(name, 'missing')}" for name in sorted(FULL) if jobs.get(name) != "success")
    return f"incomplete full CI ({missing})"


def select(repository: str, commit: str, current_run: int, wait_seconds: int, report: Callable[[str], None]) -> bool:
    branch = require_protected_branch(repository, commit)
    reusable, release_failures = release_attempts(repository, commit, current_run, report)
    if reusable:
        return False
    deadline = time.monotonic() + wait_seconds
    announced = set()
    while True:
        runs = [
            run
            for run in pages(f"repos/{repository}/actions/workflows/pr.yaml/runs?head_sha={quote(commit)}&", "workflow_runs")
            if run["head_sha"] == commit and run["head_branch"] == branch and run["event"] in {"push", "workflow_dispatch"}
        ]
        pending = []
        rejected = list(release_failures)
        for run in runs:
            link = run["html_url"]
            if run["status"] != "completed":
                pending.append(run)
                continue
            result = completed_run(repository, run)
            if result is None:
                report(f"Reuse full CI for `{commit}`: {link}")
                return False
            if result != "documentation":
                rejected.append(f"{link}: {result}")
            elif run["id"] not in announced:
                report(f"Documentation-only CI does not qualify: {link}")
                announced.add(run["id"])
        if pending:
            wait_for_ci(pending, announced, deadline, report)
            continue
        if rejected:
            message = "CI did not qualify; no automatic retry:\n" + "\n".join(rejected)
            raise ValueError(message)
        report(f"No full CI run exists for `{commit}`. Run the shared full cycle in this release.")
        return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--commit")
    parser.add_argument("--run-id", type=int)
    parser.add_argument("--check-protection", action="store_true")
    parser.add_argument("--wait-seconds", type=int, default=5400)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()
    if not args.check_protection and (not args.commit or args.run_id is None):
        parser.error("--commit and --run-id are required to select CI")

    def report(message: str) -> None:
        print(message, file=sys.stderr, flush=True)
        if args.summary:
            with args.summary.open("a") as output:
                output.write(message + "\n\n")

    try:
        if args.check_protection:
            require_protected_branch(args.repository, args.commit)
            return
        run_full_ci = select(args.repository, args.commit, args.run_id, args.wait_seconds, report)
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        report(str(error))
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            report(error.stderr.strip())
        sys.exit(1)
    print("run_full_ci=" + str(run_full_ci).lower())


if __name__ == "__main__":
    main()
