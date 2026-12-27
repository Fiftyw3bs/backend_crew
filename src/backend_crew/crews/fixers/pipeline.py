"""Fixer pipeline runner — loop-until-clean with per-phase sandbox lifecycle.

    for each phase in [lint, typecheck, build, verify]:
        for iteration in 1..MAX_ITERATIONS_PER_PHASE:
            1. CollectorCrew:
                 - on iteration 1, short-circuit if
                   reports/{phase}-collected.json exists and parses
                   against the phase schema (unless force_collect=True)
                 - otherwise: sandbox_initialize (fresh), run phase checks,
                   copy files back to host, write collected.json, sandbox_stop
            2. pipeline: git commit all changes the collector made on host
            3. If collect report has no workspaces_with_issues → phase clean
            4. FixerCrew: reads collected.json, fixes on HOST, emits report
            5. pipeline: git commit fixer changes
            6. Loop back to re-collect and verify

The short-circuit is only attempted on iteration 1 of each phase. On
iteration 2+ the fixer has just modified files, so the cached collect
report is stale by construction and must not be reused.

No separate cleanup phase — every collector owns its own sandbox
lifecycle (init → work → copy-back → stop).

**Staleness caveat.** The iteration-1 short-circuit assumes any cached
collected.json reflects the current workspace state. If an *earlier*
phase's fixer modified files in this same run, later phases' cached
files may be stale (they will short-circuit at iteration 1, then the
normal loop will re-collect from iteration 2 onward). To be safe across
runs, pass force_collect=True or delete the stale files, e.g.:

    rm reports/{typecheck,build,verify}-collected.json

Usage:
    from backend_crew.crews.pipeline import run_pipeline
    result = run_pipeline("/path/to/project")
    result = run_pipeline("/path/to/project", force_collect=True)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from typing import Any, Dict, List, Optional

from backend_crew.crews.fixers.collector.crew import CollectorCrew
from backend_crew.crews.fixers.fixer.crew import FixerCrew
from backend_crew.crews.fixers.schema import (
    BuildCollectReport,
    BuildFixReport,
    LintCollectReport,
    LintFixReport,
    TypecheckCollectReport,
    TypecheckFixReport,
    VerifyCollectReport,
    VerifyFixReport,
)

PHASES = [
    ("lint", LintCollectReport, LintFixReport),
    ("typecheck", TypecheckCollectReport, TypecheckFixReport),
    ("build", BuildCollectReport, BuildFixReport),
    ("verify", VerifyCollectReport, VerifyFixReport),
]

MAX_ITERATIONS_PER_PHASE = 5


def _parse_task_output(task_output, model):
    if task_output.pydantic is not None:
        return task_output.pydantic
    raw = task_output.raw if hasattr(task_output, "raw") else str(task_output)
    return model.model_validate_json(raw)


def _collected_report_path(base_path: str, phase: str) -> str:
    return os.path.join(base_path, "reports", f"{phase}-collected.json")


def _try_load_collected(base_path: str, phase: str, schema):
    """Return the loaded report if reports/<phase>-collected.json exists
    and parses against `schema`; otherwise None.

    A corrupt/malformed file logs a warning and returns None so the caller
    can re-collect instead of failing hard.
    """
    path = _collected_report_path(base_path, phase)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return schema.model_validate_json(f.read())
    except Exception as e:  # noqa: BLE001
        print(
            f"[{phase}] collected report at {path} is invalid ({e}) → will re-collect"
        )
        return None


def _git_commit(
    base_path: str, phase: str, iteration: int, kind: str, summary: str = ""
) -> None:
    """Stage all changes in base_path and commit them.

    `kind` is "collect" or "fix" — used to make git history readable.
    No-ops if base_path is not a git repo, or if there's nothing to commit.
    """
    try:
        probe = subprocess.run(
            ["git", "rev-parse", "--git-dir"],
            cwd=base_path,
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode != 0:
            print(f"[git] {base_path} is not a git repo — skipping commit")
            return

        subprocess.run(
            ["git", "add", "-A"],
            cwd=base_path,
            capture_output=True,
            text=True,
            check=True,
        )
        diff = subprocess.run(
            ["git", "diff", "--cached", "--quiet"],
            cwd=base_path,
            capture_output=True,
            text=True,
            check=False,
        )
        if diff.returncode == 0:
            print(f"[git] nothing to commit after {kind}({phase}, iter {iteration})")
            return

        message = f"{kind}({phase}, iter {iteration})" + (
            f": {summary}" if summary else ""
        )
        subprocess.run(
            ["git", "commit", "-m", message],
            cwd=base_path,
            capture_output=True,
            text=True,
            check=True,
        )
        print(f"[git] committed: {message}")
    except subprocess.CalledProcessError as e:
        print(f"[git] commit failed: {e.stderr or e}")
    except Exception as e:  # noqa: BLE001
        print(f"[git] commit failed with unexpected error: {e}")


def run_collect(
    base_path: str,
    phase: str,
    schema,
    force: bool = False,
    allow_short_circuit: bool = True,
):
    """Run CollectorCrew for one phase.

    When `allow_short_circuit` is True and `force` is False, this method
    first tries to reuse reports/<phase>-collected.json if it exists and
    parses against `schema`. Otherwise it runs CollectorCrew.

    The collector owns its sandbox lifecycle: it calls sandbox_initialize
    at the start, does all its work in the sandbox, copies results back
    to the host, writes reports/{phase}-collected.json via FileWriterTool,
    and calls sandbox_stop before finishing. The pipeline reads the file
    after kickoff.

    The pipeline calls this with `allow_short_circuit=(iteration == 1)`
    so iteration 1 may reuse a prior run's cache, but iterations 2+
    always re-collect fresh (the fixer just modified files).
    """
    if allow_short_circuit and not force:
        cached = _try_load_collected(base_path, phase, schema)
        if cached is not None:
            print(
                f"\n=== [{phase.upper()}] COLLECT (short-circuit) ===\n"
                f"[{phase}] reusing {_collected_report_path(base_path, phase)} — "
                f"issues={len(cached.issues)} "
                f"workspaces_with_issues={cached.workspaces_with_issues}"
            )
            return cached

    print(f"\n=== [{phase.upper()}] COLLECT ===")
    crew = CollectorCrew(base_path=base_path, phase=phase)
    crew.crew().kickoff()

    path = _collected_report_path(base_path, phase)
    with open(path, "r", encoding="utf-8") as f:
        report = schema.model_validate_json(f.read())

    print(
        f"[{phase}] issues={len(report.issues)} "
        f"workspaces_with_issues={report.workspaces_with_issues}"
    )
    return report


def run_fix(base_path: str, phase: str, issues_by_workspace, schema):
    """Run FixerCrew for one phase. Fixer works on the host filesystem."""
    print(f"\n=== [{phase.upper()}] FIX ({len(issues_by_workspace)} workspace(s)) ===")
    # print(f"\n=== [{phase.upper()}] FIX ===")
    crew = FixerCrew(
        base_path=base_path, phase=phase, issues_by_workspace=issues_by_workspace
    )
    output = crew.kickoff_parallel(max_workers=3)
    report = _parse_task_output(output, schema)
    print(f"[{phase}] fix passed={report.passed} iterations={report.iterations}")
    return report


def run_pipeline(
    base_path: str,
    force_collect: bool = False,
) -> Dict[str, Any]:
    """Run the full fixer pipeline and return a summary dict.

    `force_collect` disables the iteration-1 short-circuit for every
    phase, forcing a fresh CollectorCrew run. Use after an earlier
    phase's fixer modified files in the same run if you want the later
    phases to reflect those changes immediately.
    """
    base_path = os.path.abspath(base_path)
    if not os.path.isdir(base_path):
        raise ValueError(f"base_path does not exist or is not a directory: {base_path}")

    print(f"[pipeline] base_path (abs): {base_path}")
    print(f"[pipeline] max iterations per phase: {MAX_ITERATIONS_PER_PHASE}")
    print(f"[pipeline] force_collect: {force_collect}")

    results: Dict[str, Any] = {"phases": {}, "iterations": {}}

    for phase, collect_schema, fix_schema in PHASES:
        phase_result: Dict[str, Any] = {
            "collect": [],
            "fix": [],
            "clean": False,
        }
        iterations_used = 0

        for iteration in range(1, MAX_ITERATIONS_PER_PHASE + 1):
            iterations_used = iteration
            print(
                f"\n######## [{phase.upper()}] iteration "
                f"{iteration}/{MAX_ITERATIONS_PER_PHASE} ########"
            )

            # 1. Collect. Only iteration 1 is allowed to short-circuit
            #    against an existing collected.json — on later iterations
            #    the fixer has just modified files, so the cache is stale.
            collect_report = run_collect(
                base_path,
                phase,
                collect_schema,
                force=force_collect,
                allow_short_circuit=(iteration == 1),
            )
            phase_result["collect"].append(collect_report.model_dump())

            # 2. Git-commit whatever the collector wrote to host
            _git_commit(
                base_path,
                phase,
                iteration,
                "collect",
                summary=(
                    f"{len(collect_report.issues)} issues, "
                    f"{len(collect_report.workspaces_with_issues)} "
                    f"workspace(s) with issues"
                ),
            )

            # 3. Clean → done with this phase
            if not collect_report.workspaces_with_issues:
                print(f"[{phase}] ✓ clean after iteration {iteration}")
                phase_result["clean"] = True
                break

            # ---- group issues by workspace ----
            issues_by_workspace: Dict[str, List[Dict[str, Any]]] = {}
            for issue in collect_report.issues:
                issues_by_workspace.setdefault(issue.workspace, []).append(
                    issue.model_dump()
                )

            # ---- fix (dynamic per-workspace tasks + aggregate) ----
            fix_report = run_fix(base_path, phase, issues_by_workspace, fix_schema)

            # 4. Fix on host
            # fix_report = run_fix(base_path, phase, fix_schema)
            phase_result["fix"].append(fix_report.model_dump())

            # 5. Git-commit fixer changes
            _git_commit(
                base_path,
                phase,
                iteration,
                "fix",
                summary=(
                    f"passed={fix_report.passed}, "
                    f"{len(fix_report.modified_files)} file(s) modified"
                ),
            )

            # 6. If fixer failed, stop this phase's loop
            if not fix_report.passed:
                print(
                    f"[{phase}] ✗ fixer reported passed=false — "
                    f"stopping loop for this phase"
                )
                break
            # else: loop back and re-collect (iteration 2+ always fresh)

        else:
            print(
                f"[{phase}] ✗ hit max iterations "
                f"({MAX_ITERATIONS_PER_PHASE}) without clean collect"
            )

        results["phases"][phase] = phase_result
        results["iterations"][phase] = iterations_used

    return results


def _main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the fixer pipeline.",
    )
    parser.add_argument(
        "base_path",
        nargs="?",
        default="./sample-project",
        help="Project root (default: ./sample-project).",
    )
    parser.add_argument(
        "--force-collect",
        action="store_true",
        help=(
            "Ignore existing reports/<phase>-collected.json files and "
            "re-run every collector on iteration 1 of every phase. Use "
            "this after an earlier phase's fixer modified files in the "
            "same pipeline run."
        ),
    )
    parser.add_argument(
        "--clear-collected",
        action="store_true",
        help=(
            "Delete reports/<phase>-collected.json for all phases, then "
            "run the pipeline. Equivalent to a fresh full collect without "
            "needing --force-collect."
        ),
    )
    args = parser.parse_args()

    if args.clear_collected:
        for phase, _, _ in PHASES:
            p = _collected_report_path(args.base_path, phase)
            if os.path.exists(p):
                os.remove(p)
                print(f"[cleanup] removed {p}")

    summary = run_pipeline(args.base_path, force_collect=args.force_collect)
    print("\n=== PIPELINE SUMMARY ===")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    _main()
