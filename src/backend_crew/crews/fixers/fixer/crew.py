"""FixerCrew — dynamic per-workspace fix tasks + aggregate (parallel-capable).

Instantiated per phase with the issues collected by CollectorCrew:

    fixer = FixerCrew(
        base_path=base_path,
        phase="lint",
        issues_by_workspace={"./apps/web": [...], ".": [...]},
    )
    fixer.kickoff_parallel(max_workers=4)        # recommended
    # fixer.crew().kickoff()                     # sequential fallback

Two-phase execution
-------------------
1. **Config pass** (serial). Issues whose target is a config file
   (`tsconfig.json`, `package.json`, …) or `file: null` bootstrap gaps.
   These are the *only* writes that can affect another batch's read, so
   they run first and serially. The existing callback chain is kept here
   — it is race-free because config tasks never overlap.
2. **Snapshot**. After the last config task, every path referenced by
   the source batches (plus each workspace's context files) is read once
   into an in-memory snapshot.
3. **Source pass** (parallel). Source files are already guaranteed
   unique per batch by `_group_issues_by_file`, so every batch can run
   concurrently. Each batch gets its own fresh `Agent` and
   `IdempotentFileWriterTool`; task descriptions are rendered from the
   frozen snapshot (no disk re-reads at execution time).
4. **Aggregate**. Runs only after every fix task has produced its
   `FixWorkspaceReport`.

`crew()` still exists and returns a sequential `Crew` for backwards
compatibility; it uses the same fixed task builders and guardrails but
runs everything one-at-a-time.

Agents are *not* shared across tasks anymore. `@agent fixer` /
`@agent aggregator` still exist so `map_all_task_variables` during init
doesn't complain, but `fixer` returns a template; every executing task
gets a fresh agent via `_new_fixer_agent()`.

MCP: `codegraph` (typecheck/build) and `mobile` (verify) are attached to
each fixer agent. Under `kickoff_parallel`, the number of concurrent MCP
connections is bounded by `max_workers`. Set `max_workers=1` if you see
stdio churn from the shared `codegraph serve` process.
"""
from __future__ import annotations

import json
import math
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.mcp import MCPServerStdio, create_static_tool_filter
from crewai.project import CrewBase, agent, crew, task
from backend_crew.mcps.codegraph import codegraph_mcp
from crewai_fs_plus import DirectoryReadTool

from backend_crew.crews.fixers.schema import (
    BuildFixReport,
    BuildFixWorkspaceReport,
    LintFixReport,
    LintFixWorkspaceReport,
    TypecheckFixReport,
    TypecheckFixWorkspaceReport,
    VerifyFixReport,
    VerifyFixWorkspaceReport,
)
from backend_crew.crews.fixers.tools import IdempotentFileWriterTool
from backend_crew.crews.guardrail import valid_json_syntax
from backend_crew.crews.llms import qwen38_27b
from backend_crew.mcps.git import linter
from backend_crew.skills.linting import linting_skills
from backend_crew.skills.monorepo import monorepo_skills
from backend_crew.skills.nestjs import activated_nestjs_skills
from backend_crew.skills.sandbox import sandbox_skills
from backend_crew.skills.typescript import typescript_skills

PHASE_WORKSPACE_SCHEMA = {
    "lint": LintFixWorkspaceReport,
    "typecheck": TypecheckFixWorkspaceReport,
    "build": BuildFixWorkspaceReport,
    "verify": VerifyFixWorkspaceReport,
}

PHASE_AGGREGATE_SCHEMA = {
    "lint": LintFixReport,
    "typecheck": TypecheckFixReport,
    "build": BuildFixReport,
    "verify": VerifyFixReport,
}

_MAX_FILE_CONTENT_CHARS = 60_000
_DEFAULT_BATCH_SIZE = 3

CONTEXT_FILENAMES = (
    "tsconfig.json",
    "tsconfig.build.json",
    "tsconfig.app.json",
    "package.json",
    ".eslintrc.js",
    ".eslintrc.json",
    "eslint.config.js",
)

# Bootstrap rules: the collector emitted `file: null` because the
# underlying config file was missing (or the script was wrong). We
# synthesize a concrete target path so the fixer can write / verify it
# instead of being told "skip the edit".
_BOOTSTRAP_TARGET_FILES: Dict[str, str] = {
    "BUILD_TSC_NO_TSCONFIG": "tsconfig.json",
    "BUILD_NEST_NO_TSCONFIG": "tsconfig.json",
}


@CrewBase
class FixerCrew:
    """Dynamic per-workspace fixer + aggregate."""

    agents: List[BaseAgent]
    tasks: List[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    # ------------------------------------------------------------------
    # construction
    # ------------------------------------------------------------------
    def __init__(
        self,
        base_path: str = "./sample-project",
        phase: str = "lint",
        issues_by_workspace: Dict[str, List[Dict[str, Any]]] | None = None,
        batch_size: int = _DEFAULT_BATCH_SIZE,
    ):
        if phase not in PHASE_WORKSPACE_SCHEMA:
            raise ValueError(f"Unknown phase: {phase}")
        if batch_size < 1:
            raise ValueError(f"batch_size must be >= 1, got {batch_size}")

        base_path = os.path.abspath(base_path)
        if not os.path.isdir(base_path):
            raise ValueError(
                f"FixerCrew base_path does not exist or is not a directory: "
                f"{base_path}"
            )

        self.base_path = base_path
        self.phase = phase
        self.batch_size = batch_size

        if issues_by_workspace is not None:
            self.issues_by_workspace = issues_by_workspace
            self._collected_report_path: str | None = None
        else:
            self._collected_report_path = os.path.join(
                base_path, "reports", f"{phase}-collected.json"
            )
            self.issues_by_workspace = self._load_issues_from_file(
                self._collected_report_path
            )

        # Compatibility-only enrichment. Real rendering always reads from
        # disk (or a snapshot) so callers inspecting `issues_by_workspace`
        # get the same convenience shape as before.
        self._enrich_issues_with_file_content()

        self._ws_schema = PHASE_WORKSPACE_SCHEMA[phase]
        self._agg_schema = PHASE_AGGREGATE_SCHEMA[phase]

        # Template agent cache — `@agent` methods must return *some* agent
        # during init. Executing tasks never reuse these.
        self._template_agents: Dict[str, Agent] = {}

        self.dir_reader = DirectoryReadTool(
            directory=base_path,
            blacklist=[
                "**/node_modules/**", ".git/**", ".nx/**", ".codegraph/**",
                ".pnpm/**", "**/dist/**", "**/.next/**", "ux/**",
            ],
        )

        self._mobile_mcp = self._build_mobile_mcp() if phase == "verify" else None
        self._codegraph_mcp = (
            self._build_codegraph_mcp()
            if phase in ("typecheck") # , "build")
            else None
        )

        self._wire_aggregate_guardrails()

    # ------------------------------------------------------------------
    # MCP factories (one per phase, per agent instance)
    # ------------------------------------------------------------------
    def _build_mobile_mcp(self) -> MCPServerStdio:
        return MCPServerStdio(
            command="npx",
            args=["-y", "@mobilenext/mobile-mcp@latest"],
            tool_filter=create_static_tool_filter(
                allowed_tool_names=[
                    "mobile_list_available_devices",
                    "mobile_launch_app",
                    "mobile_terminate_app",
                    "mobile_install_app",
                    "mobile_list_elements_on_screen",
                    "mobile_click_on_screen_at_coordinates",
                    "mobile_type_keys",
                    "mobile_press_button",
                    "mobile_take_screenshot",
                    "mobile_save_screenshot",
                    "mobile_get_device_logs",
                    "mobile_list_crashes",
                    "mobile_get_crash",
                    "mobile_open_url",
                ]
            ),
            cache_tools_list=True,
        )

    def _build_codegraph_mcp(self) -> MCPServerStdio:
        return codegraph_mcp(self.base_path)

    def _mcps_for_fixer(self) -> List[Any]:
        out: List[Any] = []
        if self._mobile_mcp is not None:
            out.append(self._mobile_mcp)
        if self._codegraph_mcp is not None:
            out.append(self._codegraph_mcp)
        return out

    # ------------------------------------------------------------------
    # batching helpers (unchanged, they're what makes source parallelism safe)
    # ------------------------------------------------------------------
    def _group_issues_by_file(
        self, issues: List[Dict[str, Any]]
    ) -> Dict[str, List[Dict[str, Any]]]:
        by_file: Dict[str, List[Dict[str, Any]]] = {}
        for issue in issues:
            key = issue.get("file") or "<unknown>"
            by_file.setdefault(key, []).append(issue)
        return by_file

    def _batch_issues(
        self, issues: List[Dict[str, Any]], batch_size: int
    ) -> List[List[Dict[str, Any]]]:
        by_file = self._group_issues_by_file(issues)
        files = list(by_file.keys())
        batches: List[List[Dict[str, Any]]] = []
        for i in range(0, len(files), batch_size):
            batch_files = files[i:i + batch_size]
            batch_issues: List[Dict[str, Any]] = []
            for f in batch_files:
                batch_issues.extend(by_file[f])
            batches.append(batch_issues)
        return batches

    def _max_iter_for_batch(self, issues: List[Dict[str, Any]]) -> int:
        per_issue = 3
        n = max(1, len(issues))
        return max(50, math.ceil(n * per_issue))

    # ------------------------------------------------------------------
    # issue partitioning
    # ------------------------------------------------------------------
    def _is_config_issue(self, issue: Dict[str, Any]) -> bool:
        f = issue.get("file")
        if not f:
            return True  # file:null bootstrap gap — serial, may synthesize target
        return os.path.basename(f) in CONTEXT_FILENAMES

    def _partition_per_workspace(
        self, issues_by_workspace: Dict[str, List[Dict[str, Any]]]
    ) -> Dict[str, Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]]:
        """Per-workspace config/source split.

        Config tasks for workspace W must run before source tasks for W
        (a source batch reads W's config as context). Across workspaces,
        everything is independent — different files, different directories,
        different context reads. So we parallelize at the *workspace* level.
        """
        out: Dict[str, Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]] = {}
        for ws, issues in issues_by_workspace.items():
            config = [i for i in issues if self._is_config_issue(i)]
            source = [i for i in issues if not self._is_config_issue(i)]
            out[ws] = (config, source)
        return out

    def _run_workspace_pipeline(
        self, workspace: str, config_issues: List[Dict[str, Any]],
        source_issues: List[Dict[str, Any]],
    ) -> List[Task]:
        """Run one workspace end-to-end: config serial → source parallel.

        Returns the fix tasks for that workspace so the aggregate can use them
        as context.
        """
        finished: List[Task] = []

        # --- config pass (serial, per-workspace) --------------------------
        config_specs: List[Tuple[str, List[Dict[str, Any]]]] = []
        config_tasks: List[Task] = []
        for batch in self._batch_issues(config_issues, self.batch_size):
            config_specs.append((workspace, batch))
            config_tasks.append(self._build_fix_workspace_task(workspace, batch))

        for i in range(len(config_tasks) - 1):
            nws, nb = config_specs[i + 1]
            config_tasks[i].callback = self._make_refresh_callback(
                nws, nb, config_tasks[i + 1]
            )

        if config_tasks:
            self._make_crew(
                [t.agent for t in config_tasks], config_tasks
            ).kickoff()
            finished.extend(config_tasks)

        # --- source pass (parallel *within* the workspace) ----------------
        source_specs: List[Tuple[str, List[Dict[str, Any]]]] = []
        for batch in self._batch_issues(source_issues, self.batch_size):
            source_specs.append((workspace, batch))

        if source_specs:
            # snapshot AFTER this workspace's config pass finished
            snapshot = self._capture_snapshot(
                self._collect_source_paths(source_specs)
            )
            source_tasks = [
                self._build_fix_workspace_task(ws, batch, snapshot=snapshot)
                for ws, batch in source_specs
            ]
            with ThreadPoolExecutor(max_workers=len(source_tasks)) as pool:
                futures = {
                    pool.submit(self._run_single_task_crew, t): t
                    for t in source_tasks
                }
                for fut in as_completed(futures):
                    fut.result()
            finished.extend(source_tasks)

        return finished


    def kickoff_parallel(self, max_workers: int = 4) -> Any:
        """Parallel fixer run.

        Top-level parallel units are *workspaces*: each workspace runs its
        config pass serially, then its source batches in parallel. Within a
        workspace, config→source ordering is preserved. Across workspaces
        nothing is shared, so they run concurrently.
        """
        per_ws = self._partition_per_workspace(self.issues_by_workspace)

        all_fix_tasks: List[Task] = []
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {
                pool.submit(
                    self._run_workspace_pipeline, ws, cfg, src
                ): ws
                for ws, (cfg, src) in per_ws.items()
            }
            for fut in as_completed(futures):
                ws = futures[fut]
                try:
                    all_fix_tasks.extend(fut.result())
                except Exception as e:
                    raise RuntimeError(
                        f"Workspace pipeline failed for {ws}: {e}"
                    ) from e

        # aggregate only after every workspace finished
        agg_task = self.aggregate_task()
        agg_task.context = all_fix_tasks
        return self._make_crew([self.aggregator()], [agg_task]).kickoff()

    def _synthesize_target_path(
        self, issue: Dict[str, Any], workspace: str
    ) -> Optional[str]:
        rule = issue.get("rule", "")
        name = _BOOTSTRAP_TARGET_FILES.get(rule)
        if not name:
            return None
        ws_root = (
            self.base_path
            if workspace == "."
            else os.path.join(self.base_path, workspace)
        )
        return os.path.abspath(os.path.join(ws_root, name))

    # ------------------------------------------------------------------
    # path resolution + reading
    # ------------------------------------------------------------------
    def _resolve_path(self, path: str, workspace: Optional[str] = None) -> str:
        if not path:
            return path
        if os.path.isabs(path):
            return path

        project_relative = os.path.join(self.base_path, path)
        if os.path.exists(project_relative):
            return os.path.abspath(project_relative)

        if workspace and workspace != ".":
            workspace_relative = os.path.join(self.base_path, workspace, path)
            if os.path.exists(workspace_relative):
                return os.path.abspath(workspace_relative)

        return os.path.abspath(project_relative)

    def _resolve_issue_file(self, issue: Dict[str, Any]) -> Optional[str]:
        file_path = issue.get("file")
        if not file_path:
            return file_path
        return self._resolve_path(file_path, issue.get("workspace"))

    def _load_issues_from_file(
        self, path: str
    ) -> Dict[str, List[Dict[str, Any]]]:
        if not os.path.exists(path):
            raise FileNotFoundError(
                f"Collected report not found: {path}\n"
                f"The pipeline writes this file after the '{self.phase}' "
                f"collector task completes."
            )
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        issues_by_workspace: Dict[str, List[Dict[str, Any]]] = {}
        for raw_issue in data.get("issues", []):
            issue = dict(raw_issue)
            workspace = issue.get("workspace", ".")
            if issue.get("file"):
                issue["file"] = self._resolve_issue_file(issue)
            if issue.get("related_files"):
                issue["related_files"] = [
                    self._resolve_path(r, workspace)
                    for r in issue["related_files"]
                    if r
                ]
            issues_by_workspace.setdefault(workspace, []).append(issue)
        return issues_by_workspace

    def _read_paths_now(
        self, paths: Set[str]
    ) -> Tuple[Dict[str, str], Dict[str, str], Dict[str, bool]]:
        contents: Dict[str, str] = {}
        errors: Dict[str, str] = {}
        truncated: Dict[str, bool] = {}
        for p in paths:
            if not os.path.isfile(p):
                errors[p] = f"file not found: {p}"
                continue
            try:
                with open(p, "r", encoding="utf-8") as fh:
                    content = fh.read()
            except (OSError, UnicodeDecodeError) as e:
                errors[p] = str(e)
                continue
            if len(content) > _MAX_FILE_CONTENT_CHARS:
                contents[p] = content[:_MAX_FILE_CONTENT_CHARS]
                truncated[p] = True
            else:
                contents[p] = content
                truncated[p] = False
        return contents, errors, truncated

    def _collect_source_paths(
        self, source_specs: List[Tuple[str, List[Dict[str, Any]]]]
    ) -> Set[str]:
        paths: Set[str] = set()
        for ws, batch in source_specs:
            ws_root = (
                self.base_path
                if ws == "."
                else os.path.join(self.base_path, ws)
            )
            for name in CONTEXT_FILENAMES:
                paths.add(os.path.abspath(os.path.join(ws_root, name)))
            for issue in batch:
                f = issue.get("file")
                if f:
                    paths.add(self._resolve_path(f, ws))
                for rel in issue.get("related_files", []) or []:
                    if rel:
                        paths.add(self._resolve_path(rel, ws))
        return paths

    def _capture_snapshot(self, paths: Set[str]) -> Dict[str, Any]:
        c, e, t = self._read_paths_now(paths)
        return {
            "file_contents": c,
            "file_content_errors": e,
            "file_contents_truncated": t,
        }

    # ------------------------------------------------------------------
    # backwards-compat enrichment
    # ------------------------------------------------------------------
    def _enrich_issues_with_file_content(self) -> None:
        for issues in self.issues_by_workspace.values():
            for issue in issues:
                self._attach_file_content(issue)

    def _attach_file_content(self, issue: Dict[str, Any]) -> None:
        if "file_content" in issue or "file_content_error" in issue:
            return
        file_path = issue.get("file")
        workspace = issue.get("workspace")
        if not file_path:
            issue["file_content"] = None
            return
        file_path = self._resolve_path(file_path, workspace)
        issue["file"] = file_path

        if not os.path.isfile(file_path):
            issue["file_content"] = None
            issue["file_content_error"] = f"file not found: {file_path}"
            return

        try:
            with open(file_path, "r", encoding="utf-8") as f:
                content = f.read()
        except (UnicodeDecodeError, OSError) as e:
            issue["file_content"] = None
            issue["file_content_error"] = str(e)
            return

        if len(content) > _MAX_FILE_CONTENT_CHARS:
            issue["file_content"] = content[:_MAX_FILE_CONTENT_CHARS]
            issue["file_content_truncated"] = True
            issue["file_content_original_length"] = len(content)
        else:
            issue["file_content"] = content
            issue["file_content_truncated"] = False

    # ------------------------------------------------------------------
    # agent factories — never return the same Agent to two tasks
    # ------------------------------------------------------------------
    def _new_fixer_agent(self, max_iter: int) -> Agent:
        return Agent(
            config=self.agents_config["fixer"],
            tools=[IdempotentFileWriterTool()],  # fresh (stateless) instance
            mcps=self._mcps_for_fixer(),
            allow_delegation=False,
            llm=qwen38_27b,
            max_iter=max_iter,
            verbose=True,
        )

    def _template_agent(self, name: str) -> Agent:
        if name not in self._template_agents:
            is_fixer = name == "fixer"
            self._template_agents[name] = Agent(
                config=self.agents_config[name],
                tools=[IdempotentFileWriterTool()] if is_fixer else [],
                mcps=self._mcps_for_fixer() if is_fixer else [],
                allow_delegation=False,
                llm=qwen38_27b,
                max_iter=50,
                verbose=True,
            )
        return self._template_agents[name]

    @agent
    def fixer(self) -> Agent:
        return self._template_agent("fixer")

    @agent
    def aggregator(self) -> Agent:
        return self._template_agent("aggregator")

    # ------------------------------------------------------------------
    # guardrails
    # ------------------------------------------------------------------
    def _make_aggregate_guardrail(self, model, validate: Callable):
        def _check(result) -> Tuple[bool, object]:
            try:
                report = result.pydantic or model.model_validate_json(result.raw)
            except Exception as e:  # noqa: BLE001
                return False, f"Failed to parse {model.__name__}: {e}"
            return validate(report)
        return _check

    def _make_workspace_guardrail(self, has_editable_files: bool):
        def _validate(report) -> Tuple[bool, object]:
            rem = (
                getattr(report, "remaining_language_errors", None)
                or getattr(report, "remaining_module_errors", None)
                or getattr(report, "remaining_build_errors", None)
                or getattr(report, "remaining_failures", None)
                or []
            )
            if report.passed:
                return True, report
            if not has_editable_files:
                # Nothing to write — the report is legitimate as-is
                # (file:null bootstrap gap, or all target files missing).
                return True, report
            if rem:
                return False, (
                    f"Your edits are on disk — do NOT rewrite files. The "
                    f"report is invalid only because `passed=false` with "
                    f"non-empty remaining ({', '.join(str(r) for r in rem[:10])}). "
                    f"If these genuinely need a human/capability you don't "
                    f"have, still set passed=false — but this workspace task "
                    f"WILL NOT accept it. Re-read the phase rules and make "
                    f"one more attempt."
                )
            return False, (
                "Your file edits are already on disk — do NOT call "
                "file_writer_tool again. The FixWorkspaceReport says "
                "passed=false but has no remaining issues. Re-emit the "
                "report with passed=true (or populate remaining_*) without "
                "rewriting any files."
            )

        return self._make_aggregate_guardrail(self._ws_schema, _validate)

    def _wire_aggregate_guardrails(self) -> None:
        def _validate_lint(report: LintFixReport):
            if not report.passed:
                return False, "Lint errors remain. Resolve: " + ", ".join(
                    report.remaining_lint_errors[:20]
                )
            return True, report

        def _validate_typecheck(report: TypecheckFixReport):
            parts = []
            if report.remaining_language_errors:
                parts.append(
                    "Language: " + ", ".join(report.remaining_language_errors[:10])
                )
            if report.remaining_module_errors:
                parts.append(
                    "Module: " + ", ".join(report.remaining_module_errors[:10])
                )
            if parts:
                return False, "Type errors remain. " + "; ".join(parts)
            if report.duplicate_react_instances > 0:
                return False, (
                    f"{report.duplicate_react_instances} duplicate React "
                    "instance(s) remain — move react/react-dom/react-native to "
                    "peerDependencies in the shared workspace package, or add "
                    "root overrides/resolutions."
                )
            return True, report

        def _validate_build(report: BuildFixReport):
            if not report.passed:
                return False, "Build still failing. Resolve: " + ", ".join(
                    report.remaining_build_errors[:20]
                )
            if report.platforms_failed:
                return False, "RN build failed on platforms: " + ", ".join(
                    report.platforms_failed
                )
            if report.framework in ("expo", "bare") and not report.platforms_built:
                return False, (
                    "RN build passed=true but platforms_built is empty — run "
                    "bundle per platform and record."
                )
            if (
                report.framework in ("expo", "bare")
                and report.native_binary_build != "out-of-scope"
            ):
                return False, (
                    "native_binary_build must be 'out-of-scope' for RN in a "
                    "Linux sandbox."
                )
            return True, report

        def _validate_verify(report: VerifyFixReport):
            if not report.passed:
                return False, (
                    "Runtime verification failed. Fix: "
                    + ", ".join(report.remaining_failures[:20])
                )
            if (
                report.env_vars_required
                and ".env.example" not in report.modified_files
            ):
                return False, (
                    "env_vars_required is non-empty but .env.example was not "
                    "written. Add .env.example and list it in modified_files[]."
                )
            if not report.ux_conformance_passed:
                failures = report.ux_conformance_failures or []
                summary = ", ".join(
                    f"{f.kind}:{getattr(f, 'screen', getattr(f, 'component', '?'))}"
                    for f in failures[:20]
                )
                return False, "UX conformance failed. Fix: " + (summary or "<unspecified>")
            if report.verify_strategy == "device+native":
                if not report.device_id or not report.device_platform:
                    return False, (
                        "device+native requires device_id and device_platform "
                        "from mobile_list_available_devices."
                    )
                if report.screens_failed:
                    return False, (
                        "device+native left screens failing: "
                        + ", ".join(report.screens_failed[:20])
                    )
                if not report.screens_visited:
                    return False, (
                        "device+native passed=true but screens_visited is empty."
                    )
            if report.verify_strategy == "jest+bundle-server":
                if not report.bundle_urls_checked:
                    return False, (
                        "jest+bundle-server requires bundle_urls_checked entries."
                    )
            return True, report

        self._aggregate_guardrails = {
            "lint": self._make_aggregate_guardrail(LintFixReport, _validate_lint),
            "typecheck": self._make_aggregate_guardrail(
                TypecheckFixReport, _validate_typecheck
            ),
            "build": self._make_aggregate_guardrail(BuildFixReport, _validate_build),
            "verify": self._make_aggregate_guardrail(VerifyFixReport, _validate_verify),
        }

    # ------------------------------------------------------------------
    # has-editable-files check (feeds the workspace guardrail)
    # ------------------------------------------------------------------
    def _has_editable_files(
        self,
        issues: List[Dict[str, Any]],
        workspace: str,
        snapshot: Optional[Dict[str, Any]] = None,
    ) -> bool:
        for issue in issues:
            f = issue.get("file")
            synthesized = False
            if not f and issue.get("rule") in _BOOTSTRAP_TARGET_FILES:
                f = self._synthesize_target_path(issue, workspace)
                synthesized = True
            if not f:
                continue
            resolved = self._resolve_path(f, workspace)
            if snapshot is not None:
                if resolved in snapshot["file_contents"]:
                    return True
                if synthesized:
                    return True  # can create
            else:
                if os.path.isfile(resolved) or synthesized:
                    return True
        return False

    # ------------------------------------------------------------------
    # task description rendering (snapshot-aware)
    # ------------------------------------------------------------------
    def _attach_workspace_context(
        self,
        workspace: str,
        payload: Dict[str, Any],
        snapshot: Optional[Dict[str, Any]] = None,
    ) -> None:
        ws_root = (
            self.base_path
            if workspace == "."
            else os.path.join(self.base_path, workspace)
        )
        for name in CONTEXT_FILENAMES:
            path = os.path.abspath(os.path.join(ws_root, name))
            if path in payload["file_contents"]:
                continue
            if snapshot is not None:
                if path in snapshot["file_contents"]:
                    payload["file_contents"][path] = snapshot["file_contents"][path]
                    payload["file_contents_truncated"][path] = (
                        snapshot["file_contents_truncated"].get(path, False)
                    )
                elif path in snapshot["file_content_errors"]:
                    payload["file_content_errors"][path] = (
                        snapshot["file_content_errors"][path]
                    )
                continue
            if not os.path.isfile(path):
                continue
            try:
                with open(path, "r", encoding="utf-8") as f:
                    content = f.read()
            except OSError:
                continue
            if len(content) > _MAX_FILE_CONTENT_CHARS:
                payload["file_contents"][path] = content[:_MAX_FILE_CONTENT_CHARS]
                payload["file_contents_truncated"][path] = True
            else:
                payload["file_contents"][path] = content
                payload["file_contents_truncated"][path] = False

    def _render_fix_task_description(
        self,
        workspace: str,
        issues: List[Dict[str, Any]],
        snapshot: Optional[Dict[str, Any]] = None,
    ) -> str:
        template = self.tasks_config["fix_workspace_task"]
        file_contents: Dict[str, str] = {}
        file_content_errors: Dict[str, str] = {}
        file_contents_truncated: Dict[str, bool] = {}
        stripped_issues: List[Dict[str, Any]] = []
        synthesized_paths: Set[str] = set()

        def _ingest(path: str) -> None:
            if path in file_contents or path in file_content_errors:
                return
            if snapshot is not None:
                if path in snapshot["file_contents"]:
                    file_contents[path] = snapshot["file_contents"][path]
                    file_contents_truncated[path] = (
                        snapshot["file_contents_truncated"].get(path, False)
                    )
                elif path in snapshot["file_content_errors"]:
                    file_content_errors[path] = snapshot["file_content_errors"][path]
                else:
                    file_content_errors[path] = f"file not found: {path}"
                return
            if not os.path.isfile(path):
                file_content_errors[path] = f"file not found: {path}"
                return
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    content = fh.read()
            except (OSError, UnicodeDecodeError) as e:
                file_content_errors[path] = str(e)
                return
            if len(content) > _MAX_FILE_CONTENT_CHARS:
                file_contents[path] = content[:_MAX_FILE_CONTENT_CHARS]
                file_contents_truncated[path] = True
            else:
                file_contents[path] = content
                file_contents_truncated[path] = False

        for issue in issues:
            stripped = dict(issue)
            stripped.pop("file_content", None)
            stripped.pop("file_content_error", None)
            stripped.pop("file_content_truncated", None)
            stripped.pop("file_content_original_length", None)

            f = stripped.get("file")
            synthesized = False
            if not f and stripped.get("rule") in _BOOTSTRAP_TARGET_FILES:
                f = self._synthesize_target_path(stripped, workspace)
                synthesized = True
                if f:
                    synthesized_paths.add(f)
                    stripped["file"] = f
                    stripped["_synthesized_target"] = True

            if f:
                f = self._resolve_path(f, workspace)
                stripped["file"] = f
                if synthesized and f not in file_contents:
                    if snapshot is not None:
                        if f in snapshot["file_contents"]:
                            file_contents[f] = snapshot["file_contents"][f]
                            file_contents_truncated[f] = (
                                snapshot["file_contents_truncated"].get(f, False)
                            )
                        else:
                            # create-me sentinel; do NOT put it in errors
                            file_contents[f] = ""
                            file_contents_truncated[f] = False
                    else:
                        if os.path.isfile(f):
                            _ingest(f)
                        else:
                            file_contents[f] = ""
                            file_contents_truncated[f] = False
                else:
                    _ingest(f)

            resolved_related: List[str] = []
            for rel in stripped.get("related_files", []) or []:
                if not rel:
                    continue
                resolved = self._resolve_path(rel, workspace)
                resolved_related.append(resolved)
                _ingest(resolved)
            if resolved_related:
                stripped["related_files"] = resolved_related

            stripped_issues.append(stripped)

        payload = {
            "workspace": workspace,
            "base_path": self.base_path,
            "issues": stripped_issues,
            "file_contents": file_contents,
            "file_content_errors": file_content_errors,
            "file_contents_truncated": file_contents_truncated,
        }
        self._attach_workspace_context(workspace, payload, snapshot=snapshot)

        return template["description"].format(
            phase=self.phase,
            workspace=workspace,
            issues_json=json.dumps(payload, indent=2),
            base_path=self.base_path,
        )

    # ------------------------------------------------------------------
    # task builders
    # ------------------------------------------------------------------
    def _build_fix_workspace_task(
        self,
        workspace: str,
        issues: List[Dict[str, Any]],
        *,
        snapshot: Optional[Dict[str, Any]] = None,
    ) -> Task:
        template = self.tasks_config["fix_workspace_task"]
        description = self._render_fix_task_description(
            workspace, issues, snapshot=snapshot
        )
        has_editable = self._has_editable_files(issues, workspace, snapshot)
        return Task(
            description=description,
            expected_output=template["expected_output"],
            agent=self._new_fixer_agent(self._max_iter_for_batch(issues)),
            output_json=self._ws_schema,
            guardrails=[
                valid_json_syntax,
                self._make_workspace_guardrail(has_editable),
            ],
            guardrail_max_retries=5,
            async_execution=False,  # parallelism is at the orchestration layer
        )

    @task
    def fix_workspace_task(self) -> Task:
        """Stub for CrewBase introspection — real tasks are built dynamically."""
        return self._build_fix_workspace_task("_stub_", [])

    @task
    def aggregate_task(self) -> Task:
        return Task(
            config=self.tasks_config["aggregate_task"],
            agent=self.aggregator(),
            output_json=self._agg_schema,
            guardrails=[
                valid_json_syntax,
                self._aggregate_guardrails[self.phase],
            ],
            guardrail_max_retries=5,
        )

    # ------------------------------------------------------------------
    # callback: refresh *config* next-task description (serial → safe)
    # ------------------------------------------------------------------
    def _make_refresh_callback(
        self,
        next_workspace: str,
        next_issues: List[Dict[str, Any]],
        next_task: Task,
    ) -> Callable:
        def callback(output):
            try:
                next_task.description = self._render_fix_task_description(
                    next_workspace, next_issues
                )
            except Exception:
                pass
        return callback

    def _snapshot_then_render_source_callback(
        self,
        source_specs: List[Tuple[str, List[Dict[str, Any]]]],
        source_tasks: List[Task],
    ) -> Callable:
        """One-shot callback on the last config task.

        Captures the snapshot from disk *after* the serial config pass
        completed, then re-renders every source task's description from
        that snapshot. Race-free because no source task has started yet.
        """
        def callback(_output):
            try:
                paths = self._collect_source_paths(source_specs)
                snap = self._capture_snapshot(paths)
                for (ws, batch), task in zip(source_specs, source_tasks):
                    task.description = self._render_fix_task_description(
                        ws, batch, snapshot=snap
                    )
            except Exception:
                pass
        return callback

    # ------------------------------------------------------------------
    # crew construction
    # ------------------------------------------------------------------
    def _make_crew(self, agents: List[Agent], tasks: List[Task]) -> Crew:
        return Crew(
            agents=agents,
            tasks=tasks,
            process=Process.sequential,
            verbose=True,
            skills=(
                typescript_skills
                + linting_skills
                + activated_nestjs_skills
                + monorepo_skills
                + sandbox_skills
            ),
        )

    @crew
    def crew(self) -> Crew:
        """Sequential crew (backwards compatible fallback).

        All tasks are pre-built and run one-at-a-time in config → source
        → aggregate order. Source descriptions are initially rendered
        from disk, then refreshed by the snapshot callback after the last
        config task.
        """
        config_issues, source_issues = self._partition_issues(
            self.issues_by_workspace
        )

        config_specs, config_tasks = self._build_specs_and_tasks(config_issues)
        source_specs, source_tasks = self._build_specs_and_tasks(source_issues)

        # config tasks refresh each other's descriptions on completion
        for i in range(len(config_tasks) - 1):
            nws, nb = config_specs[i + 1]
            config_tasks[i].callback = self._make_refresh_callback(
                nws, nb, config_tasks[i + 1]
            )

        # after the last config task, snapshot + refresh all source tasks
        if config_tasks and source_tasks:
            config_tasks[-1].callback = (
                self._snapshot_then_render_source_callback(
                    source_specs, source_tasks
                )
            )

        agg_task = self.aggregate_task()
        all_fix_tasks = config_tasks + source_tasks
        agg_task.context = all_fix_tasks

        agents = [self.aggregator()] + [t.agent for t in all_fix_tasks]
        return self._make_crew(agents, all_fix_tasks + [agg_task])

    def _build_specs_and_tasks(
        self, issues_by_workspace: Dict[str, List[Dict[str, Any]]]
    ) -> Tuple[
        List[Tuple[str, List[Dict[str, Any]]]],
        List[Task],
    ]:
        specs: List[Tuple[str, List[Dict[str, Any]]]] = []
        tasks: List[Task] = []
        for ws, issues in issues_by_workspace.items():
            for batch in self._batch_issues(issues, self.batch_size):
                specs.append((ws, batch))
                tasks.append(self._build_fix_workspace_task(ws, batch))
        return specs, tasks

    def _run_single_task_crew(self, task: Task) -> Any:
        """Execute one fix task in its own mini-crew (safe for threads)."""
        crew = self._make_crew([task.agent], [task])
        return crew.kickoff()