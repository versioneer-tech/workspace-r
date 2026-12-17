# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import importlib.util
import json
import subprocess
from collections.abc import Iterator
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Never

import pytest
import yaml

COMMIT = "a" * 40
FULL_JOBS = {"changes", "documentation", "security_checks", "required_checks"}
ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("release_checks", ROOT / "scripts/release-checks.py")
assert SPEC is not None and SPEC.loader is not None
release_checks = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release_checks)


def run_gate(gate: dict, results: dict, *, optimize: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - Execute the checked workflow with synthetic job results.
        ["/bin/sh", "-c", gate["steps"][0]["run"]],
        env={"PATH": "/usr/local/bin:/usr/bin:/bin", "RESULTS": json.dumps(results), "PYTHONOPTIMIZE": str(int(optimize))},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("selection", ["true", "false"])
def test_ci_gate_requires_every_selected_result(selection):
    gate = yaml.safe_load((ROOT / ".github/workflows/pr.yaml").read_text())["jobs"]["required_checks"]
    required = {"changes", "documentation", "security_checks"}
    assert set(gate["needs"]) == required
    results = {job: {"result": "success"} for job in required}
    results["changes"]["outputs"] = {"docs_only": selection}
    if selection == "true":
        results["security_checks"]["result"] = "skipped"
    success = run_gate(gate, results)
    assert success.returncode == 0, success.stderr

    for job in required:
        missing = {name: result for name, result in results.items() if name != job}
        assert run_gate(gate, missing).returncode != 0, f"Missing {job} passed"
        for state in {"success", "failure", "cancelled", "skipped"} - {results[job]["result"]}:
            changed = deepcopy(results)
            changed[job]["result"] = state
            optimized = job == "security_checks" and state == "failure"
            assert run_gate(gate, changed, optimize=optimized).returncode != 0, f"{job}={state} passed"
    for invalid in ("", "unexpected", True, None):
        changed = deepcopy(results)
        changed["changes"]["outputs"]["docs_only"] = invalid
        assert run_gate(gate, changed).returncode != 0, f"docs_only={invalid!r} passed"


@pytest.mark.parametrize("selection", ["true", "false"])
def test_publication_gate_requires_every_selected_result(selection):
    workflow = yaml.safe_load((ROOT / ".github/workflows/tag.yaml").read_text())
    gate = workflow["jobs"]["required_publication"]
    required = {"select_release_checks", "full_tests", "verify_release_commit", "build_candidate", "publish", "documentation"}
    assert set(gate["needs"]) == required
    assert set(workflow["jobs"]) == required | {"required_publication"}
    assert gate["if"] == "always()"
    assert 0 < gate["timeout-minutes"] <= 5
    assert gate["permissions"] == {}
    results = {job: {"result": "success"} for job in required}
    results["select_release_checks"]["outputs"] = {"run_full_ci": selection}
    results["full_tests"]["result"] = "success" if selection == "true" else "skipped"
    cases = [("complete publication", results, True)]
    for job in required:
        for state in ("failure", "cancelled", "skipped", "success", "unknown", "", None):
            if state == results[job]["result"]:
                continue
            changed = deepcopy(results)
            changed[job]["result"] = state
            cases.append((f"{job}={state}", changed, False))
        changed = deepcopy(results)
        del changed[job]
        cases.append((f"missing {job}", changed, False))
    for invalid in (None, "", "unexpected", True, False):
        changed = deepcopy(results)
        changed["select_release_checks"]["outputs"] = {"run_full_ci": invalid}
        cases.append((f"selection={invalid}", changed, False))
    changed = deepcopy(results)
    del changed["select_release_checks"]["outputs"]
    cases.append(("missing outputs", changed, False))
    changed = deepcopy(results)
    changed["publish"] = {}
    cases.append(("missing result", changed, False))
    changed = deepcopy(results)
    changed["unexpected_job"] = {"result": "success"}
    cases.append(("unexpected job", changed, False))
    for name, value, allowed in cases:
        result = run_gate(gate, value)
        assert (result.returncode == 0) == allowed, (name, result.stderr)


def test_release_jobs_handle_optional_skips_and_cancellation():
    jobs = yaml.safe_load((ROOT / ".github/workflows/tag.yaml").read_text())["jobs"]
    prerequisites = {
        "verify_release_commit": ["select_release_checks", "full_tests"],
        "build_candidate": ["verify_release_commit"],
        "publish": ["verify_release_commit", "build_candidate"],
        "documentation": ["publish"],
    }
    for name, required in prerequisites.items():
        job = jobs[name]
        assert job["needs"] == (required[0] if len(required) == 1 else required)
        assert "!cancelled()" in job["if"]
        for prerequisite in required:
            assert f"needs.{prerequisite}.result == 'success'" in job["if"]
    verify = jobs["verify_release_commit"]["if"]
    assert "needs.select_release_checks.outputs.run_full_ci == 'true' && needs.full_tests.result == 'success'" in verify
    assert "needs.select_release_checks.outputs.run_full_ci == 'false' && needs.full_tests.result == 'skipped'" in verify


@pytest.mark.parametrize("workflow,job", [("pr.yaml", "security_checks"), ("tag.yaml", "build_candidate")])
def test_candidate_jobs_require_build_smoke_scan_and_retained_reports(workflow, job):
    candidate = yaml.safe_load((ROOT / ".github/workflows" / workflow).read_text())["jobs"][job]
    assert not candidate.get("continue-on-error", False)
    steps = candidate["steps"]
    commands = [step for step in steps if step.get("run", "").startswith("make ")]
    assert [step["run"] for step in commands] == ["make ci-setup", "make candidate smoke-candidate", "make security security-verify"]
    for step in commands:
        assert "if" not in step
        assert not step.get("continue-on-error", False)
    reports = next(step for step in steps if step.get("id") == "reports")
    assert reports["if"] == "always()"
    assert not reports.get("continue-on-error", False)
    assert steps.index(reports) > steps.index(commands[-1])
    assert reports["with"]["retention-days"] == 90
    assert reports["with"]["if-no-files-found"] == "error"
    summary = next(step for step in steps if "GITHUB_STEP_SUMMARY" in step.get("run", ""))
    assert summary["if"] == "always()"
    assert not summary.get("continue-on-error", False)
    saved_candidate = next(step for step in steps if step.get("id") == "candidate")
    assert saved_candidate["if"] == "always()"
    assert saved_candidate["with"]["retention-days"] == 7


def test_tag_publication_uses_versioned_artifacts_without_colliding_with_full_ci():
    workflows = ROOT / ".github/workflows"
    tag_jobs = yaml.safe_load((workflows / "tag.yaml").read_text())["jobs"]
    ci_name = Path(tag_jobs["full_tests"]["uses"]).name
    ci = yaml.safe_load((workflows / ci_name).read_text())["jobs"]["security_checks"]
    candidate = tag_jobs["build_candidate"]
    publish = tag_jobs["publish"]
    for artifact in ("candidate", "reports"):
        ci_upload = next(step for step in ci["steps"] if step.get("id") == artifact)
        release_upload = next(step for step in candidate["steps"] if step.get("id") == artifact)
        assert ci_upload["with"]["name"] != release_upload["with"]["name"]
        assert candidate["outputs"][f"{artifact}_id"] == f"${{{{ steps.{artifact}.outputs.artifact-id }}}}"
    downloads = [step["with"]["artifact-ids"] for step in publish["steps"] if "download-artifact@" in step.get("uses", "")]
    assert downloads == [
        "${{ needs.build_candidate.outputs.candidate_id }}",
        "${{ needs.build_candidate.outputs.reports_id }}",
    ]


def test_daily_scans_require_release_selection_and_retain_evidence():
    jobs = yaml.safe_load((ROOT / ".github/workflows/security-daily.yaml").read_text())["jobs"]
    scan = jobs["scan"]
    assert scan["needs"] == "releases"
    assert "if" not in scan
    assert scan["strategy"]["fail-fast"] is False
    assert scan["strategy"]["max-parallel"] == 2
    assert not jobs["releases"].get("continue-on-error", False)
    summary = next(step for step in scan["steps"] if "GITHUB_STEP_SUMMARY" in step.get("run", ""))
    assert summary["if"] == "always()"
    reports = next(step for step in scan["steps"] if "upload-artifact@" in step.get("uses", ""))
    assert reports["if"] == "always()"
    assert reports["with"]["retention-days"] == 90


@pytest.fixture
def history(monkeypatch):
    state = SimpleNamespace(ci=[], releases=[], messages=[], jobs={}, protected=True, ancestor=COMMIT)

    def api(path) -> dict:
        if "/branches/" in path:
            return {"protected": state.protected}
        if "/compare/" in path:
            return {"merge_base_commit": {"sha": state.ancestor}}
        return {"default_branch": "main"}

    def pages(path, _key) -> Iterator[dict]:
        if "/workflows/tag.yaml/" in path:
            return iter(state.releases)
        assert "/workflows/pr.yaml/" in path
        return iter(state.ci)

    def jobs_for(_repository, run) -> dict:
        return state.jobs[(run["id"], run["run_attempt"])]

    monkeypatch.setattr(release_checks, "api", api)
    monkeypatch.setattr(release_checks, "pages", pages)
    monkeypatch.setattr(release_checks, "jobs_for", jobs_for)
    return state


def run_info(**changes: Any):
    return {
        "id": 1,
        "run_attempt": 1,
        "head_sha": COMMIT,
        "head_branch": "main",
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "html_url": "https://example.org/runs/1",
        **changes,
    }


@pytest.mark.parametrize("event", ["push", "workflow_dispatch"])
def test_full_default_branch_ci_is_reused(history, event):
    history.ci = [run_info(event=event)]
    history.jobs[(1, 1)] = dict.fromkeys(FULL_JOBS, "success")
    assert release_checks.select("example/workspace-r", COMMIT, 9, 0, history.messages.append) is False
    assert "Reuse full CI" in history.messages[-1]


@pytest.mark.parametrize("docs", [False, True])
def test_missing_full_ci_selects_the_shared_cycle(history, docs):
    if docs:
        history.ci = [run_info()]
        history.jobs[(1, 1)] = {
            **dict.fromkeys({"changes", "documentation", "required_checks"}, "success"),
            "security_checks": "skipped",
        }
    assert release_checks.select("example/workspace-r", COMMIT, 9, 0, history.messages.append) is True


@pytest.mark.parametrize("change", [{"event": "pull_request"}, {"head_branch": "feature"}, {"head_sha": "b" * 40}])
def test_unrelated_or_pr_runs_cannot_qualify(history, change):
    history.ci = [run_info(**change)]
    assert release_checks.select("example/workspace-r", COMMIT, 9, 0, history.messages.append) is True


@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped", "missing"])
def test_failed_or_incomplete_ci_blocks_without_a_retry(history, result):
    history.ci = [run_info(conclusion=result if result in {"failure", "cancelled"} else "success")]
    job = "documentation" if result == "skipped" else "security_checks"
    history.jobs[(1, 1)] = {**dict.fromkeys(FULL_JOBS, "success"), job: result}
    if result == "missing":
        del history.jobs[(1, 1)]["security_checks"]
    with pytest.raises(ValueError, match="no automatic retry"):
        release_checks.select("example/workspace-r", COMMIT, 9, 0, history.messages.append)


def test_active_ci_is_waited_for_and_reused(history, monkeypatch):
    history.ci = [run_info(status="in_progress", conclusion=None)]
    history.jobs[(1, 1)] = dict.fromkeys(FULL_JOBS, "success")
    waits = []

    def finish(seconds) -> None:
        waits.append(seconds)
        history.ci[0].update(status="completed", conclusion="success")

    monkeypatch.setattr(release_checks.time, "sleep", finish)
    assert release_checks.select("example/workspace-r", COMMIT, 9, 60, history.messages.append) is False
    assert waits == [30]


def test_pending_ci_timeout_blocks_publication(history):
    history.ci = [run_info(status="queued", conclusion=None)]
    with pytest.raises(ValueError, match="Timed out"):
        release_checks.select("example/workspace-r", COMMIT, 9, 0, history.messages.append)


@pytest.mark.parametrize("current", [False, True])
def test_publication_retry_reuses_completed_full_ci_from_an_earlier_attempt(history, current):
    history.releases = [run_info(run_attempt=2, status="in_progress" if current else "completed", conclusion="failure")]
    history.jobs[(1, 1)] = {f"full_tests / {name}": "success" for name in FULL_JOBS}
    history.jobs[(1, 2)] = {"publish": "failure"}
    assert release_checks.select("example/workspace-r", COMMIT, 1 if current else 9, 0, history.messages.append) is False
    assert "/attempts/1" in history.messages[-1]


@pytest.mark.parametrize(
    "jobs, blocked",
    [
        ({"full_tests / security_checks": "failure"}, True),
        ({"full_tests / security_checks": "skipped"}, True),
        ({"full_tests": "cancelled"}, True),
        ({"full_tests": None}, True),
        ({"full_tests": "skipped"}, False),
    ],
)
def test_release_retry_distinguishes_incomplete_and_intentionally_skipped_ci(history, jobs, blocked):
    history.releases = [run_info(conclusion="failure")]
    history.jobs[(1, 1)] = jobs
    if blocked:
        with pytest.raises(ValueError, match="full CI failed"):
            release_checks.select("example/workspace-r", COMMIT, 9, 0, history.messages.append)
    else:
        assert release_checks.select("example/workspace-r", COMMIT, 9, 0, history.messages.append) is True


@pytest.mark.parametrize("change", [{"protected": False}, {"ancestor": "b" * 40}])
def test_unprotected_branch_or_unmerged_commit_blocks_publication(history, change):
    for name, value in change.items():
        setattr(history, name, value)
    with pytest.raises(ValueError, match=r"protected default branch|branch must be protected"):
        release_checks.select("example/workspace-r", COMMIT, 9, 0, history.messages.append)


def test_api_failure_cannot_select_a_fallback(history, monkeypatch):
    def unavailable(*_args: object) -> Never:
        message = "API unavailable"
        raise OSError(message)

    monkeypatch.setattr(release_checks, "pages", unavailable)
    with pytest.raises(OSError, match="API unavailable"):
        release_checks.select("example/workspace-r", COMMIT, 9, 0, history.messages.append)


def test_run_and_job_pages_are_not_truncated(monkeypatch):
    def api(path) -> dict:
        return {"jobs": [{"id": 1}] * 100 if path.endswith("page=1") else [{"id": 2}]}

    monkeypatch.setattr(release_checks, "api", api)
    assert [job["id"] for job in release_checks.pages("jobs?", "jobs")] == [1] * 100 + [2]
