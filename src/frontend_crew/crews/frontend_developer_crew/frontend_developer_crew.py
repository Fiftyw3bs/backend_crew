
"""Frontend (React) developer crew.

Drop-in replacement for the backend DeveloperCrew, wired with the
additional lint and verify stages required for a React pipeline.
"""
import json
import os
from typing import List, Tuple

from crewai import Agent, Crew, Task, TaskOutput
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.mcp import MCPServerStdio, create_static_tool_filter
from crewai.project import CrewBase, agent, crew, task
from crewai_fs_plus import DirectoryReadTool
from crewai_tools import FileReadTool, FileWriterTool

from backend_crew.crews.guardrail import valid_json_syntax
from backend_crew.crews.llms import (
    deepseek,  # noqa: F401  (kept available)
    deepseekv4flash,  # noqa: F401
    qwen3coder,
    qwen38_27b,
)
from backend_crew.crews.mcp_servers import DEVELOPER_TOOLS, openproject_mcp
from backend_crew.crews.schema import (
    BuildFixReport,
    FrontendImplementation,
    LintFixReport,
    PackageFixReport,
    TsconfigFixReport,
    VerifyFixReport,
)
from backend_crew.mcps.git import developer
from backend_crew.skills.linting import linting_skills
from backend_crew.skills.monorepo import monorepo_skills
from backend_crew.skills.typescript import typescript_skills
from backend_crew.tools.rag import rag_tool


@CrewBase
class FrontendDeveloperCrew:
    """Frontend crew: implements a React app from the architecture doc."""

    agents: List[BaseAgent]
    tasks: List[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    def __init__(
        self,
        correction_agent: Agent = None,
        base_path: str = "./sample-project",
    ):
        self.file_reader = FileReadTool(
            directory=base_path,
            description="Read the content of a file, e.g., architecture.md",
        )
        self.dir_reader = DirectoryReadTool(directory=base_path, blacklist=["**/node_modules/**", ".git/**", ".nx/**", ".pnpm/**"])
        self.file_writer = FileWriterTool(
            directory=base_path,
            description="Write or overwrite a file with given content",
        )
        self.correction_agent = correction_agent
        self.base_path = base_path

        self.mcp_sandbox = MCPServerStdio(
            command=os.getenv("SANDBOX_MCP_PATH"),
            args=[],
            tool_filter=create_static_tool_filter(
                allowed_tool_names=[
                    "sandbox_initialize",
                    "sandbox_exec",
                    "copy_file",
                    "copy_project",
                    "write_file_sandbox",
                    "copy_file_from_sandbox",
                    "sandbox_stop",
                ]
            ),
            cache_tools_list=True,
        )

        # ------------------------------------------------------------------
        # Guardrails
        # ------------------------------------------------------------------
        def _parse(result: TaskOutput, model):
            return result.pydantic or model.model_validate_json(result.raw)

        def check_lint_errors(result: TaskOutput) -> Tuple[bool, str]:
            try:
                report = _parse(result, LintFixReport)
                if not report.passed:
                    return (
                        False,
                        "Lint errors remain. Resolve: "
                        + ", ".join(report.remaining_lint_errors[:20]),
                    )
                return True, report
            except Exception as e:  # noqa: BLE001
                return False, f"Failed to parse LintFixReport: {e}"

        def check_tsconfig_lint_errors(result: TaskOutput) -> Tuple[bool, str]:
            try:
                report = _parse(result, TsconfigFixReport)
                if not report.passed:
                    return (
                        False,
                        "TypeScript language errors remain. Resolve: "
                        + ", ".join(report.remaining_module_errors[:20]),
                    )
                return True, report
            except Exception as e:  # noqa: BLE001
                return False, f"Failed to parse TsconfigFixReport: {e}"

        def check_package_lint_errors(result: TaskOutput) -> Tuple[bool, str]:
            try:
                report = _parse(result, PackageFixReport)
                if not report.passed:
                    return (
                        False,
                        "Module-resolution errors remain. Query the registry "
                        "and install the missing packages.",
                    )
                return True, report
            except Exception as e:  # noqa: BLE001
                return False, f"Failed to parse PackageFixReport: {e}"

        def check_build_errors(result: TaskOutput) -> Tuple[bool, str]:
            try:
                report = _parse(result, BuildFixReport)
                if not report.passed:
                    return (
                        False,
                        "Build still failing. Resolve: "
                        + ", ".join(report.remaining_build_errors[:20]),
                    )
                return True, report
            except Exception as e:  # noqa: BLE001
                return False, f"Failed to parse BuildFixReport: {e}"

        def check_development_output(result: TaskOutput) -> Tuple[bool, str]:
            try:
                impl = _parse(result, FrontendImplementation)
            except Exception as e:  # noqa: BLE001
                return False, f"Failed to parse FrontendImplementation: {e}"

            # --- UX contract (unchanged) -------------------------------------
            if impl.ux_handoff_present:
                if impl.tokens_source != "ux/04-design-tokens.json":
                    return False, (
                        "ux_handoff_present=true but tokens_source is "
                        f"{impl.tokens_source!r}. Must be 'ux/04-design-tokens.json'."
                    )
                missing = [r.path for r in impl.routes if not getattr(r, "screen_spec", None)]
                if missing:
                    return False, "Routes missing screen_spec: " + ", ".join(missing[:10])
                missing = [c.name for c in impl.components if not getattr(c, "brief", None)]
                if missing:
                    return False, "Components missing brief: " + ", ".join(missing[:10])

            # --- Layout contract (new) ---------------------------------------
            valid_layouts = {
                "single", "workspaces", "nx", "turbo",
                "lerna", "pnpm-workspaces", "project-references",
            }
            if impl.workspace_layout not in valid_layouts:
                return False, f"Unknown workspace_layout: {impl.workspace_layout!r}"

            if impl.package_manager not in {"npm", "pnpm", "yarn", "bun"}:
                return False, f"Unknown package_manager: {impl.package_manager!r}"

            app_pkg = (impl.app_package or "").strip()
            if impl.workspace_layout == "single":
                if app_pkg != ".":
                    return False, (
                        "workspace_layout='single' requires app_package='.', "
                        f"got {app_pkg!r}"
                    )
            else:
                if not app_pkg or app_pkg == ".":
                    return False, (
                        f"workspace_layout='{impl.workspace_layout}' requires "
                        "app_package to name the React app package (e.g. "
                        f"'apps/web'), got {app_pkg!r}"
                    )

            # --- Path consistency: every generated file lives inside app_package ---
            prefix = "" if app_pkg == "." else app_pkg.rstrip("/") + "/"
            offenders: List[str] = []

            for c in impl.components:
                if c.path and not c.path.startswith(prefix):
                    offenders.append(f"component {c.name}: {c.path}")
            for r in impl.routes:
                f = getattr(r, "file", None)
                if f and not f.startswith(prefix):
                    offenders.append(f"route {r.path}: {f}")
            for s in impl.state_stores:
                p = getattr(s, "path", None) if isinstance(s, dict) else getattr(s, "path", None)
                if p and not p.startswith(prefix):
                    offenders.append(f"store: {p}")
            for a in impl.api_clients:
                if a.path and not a.path.startswith(prefix):
                    offenders.append(f"api_client {a.name}: {a.path}")
            style_cfg = (impl.styles or {}).get("config")
            if style_cfg and not style_cfg.startswith(prefix):
                offenders.append(f"styles.config: {style_cfg}")
            if impl.tokens_destination and not impl.tokens_destination.startswith(prefix):
                offenders.append(f"tokens_destination: {impl.tokens_destination}")
            if offenders:
                return False, (
                    f"All file paths must be project-root-relative and inside "
                    f"app_package={app_pkg!r}. Offenders: "
                    + ", ".join(offenders[:10])
                )

            # --- Filesystem cross-check (best effort) ------------------------
            if self.base_path:
                app_dir = os.path.join(
                    self.base_path,
                    "" if app_pkg == "." else app_pkg,
                )
                pkg_path = os.path.join(app_dir, "package.json")
                if not os.path.isfile(pkg_path):
                    return False, (
                        f"app_package={app_pkg!r} has no package.json at "
                        f"{pkg_path}. Re-run layout detection."
                    )
                try:
                    with open(pkg_path) as fh:
                        pkg = json.load(fh)
                except Exception as e:  # noqa: BLE001
                    return False, f"Cannot parse {pkg_path}: {e}"

                deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
                if "react" not in deps:
                    return False, (
                        f"app_package={app_pkg!r} does not declare 'react' in "
                        "package.json. Re-check layout detection."
                    )

                # Lockfile ↔ package_manager consistency
                root = self.base_path
                detected_pm = None
                if (
                    os.path.isfile(os.path.join(root, "bun.lockb"))
                    or os.path.isfile(os.path.join(root, "bun.lock"))
                ):
                    detected_pm = "bun"
                else:
                    for pm, fname in (
                        ("pnpm", "pnpm-lock.yaml"),
                        ("yarn", "yarn.lock"),
                        ("npm", "package-lock.json"),
                    ):
                        if os.path.isfile(os.path.join(root, fname)):
                            detected_pm = pm
                            break
                if detected_pm and detected_pm != impl.package_manager:
                    return False, (
                        f"package_manager={impl.package_manager!r} does not match "
                        f"lockfile ({detected_pm}). Re-detect."
                    )

            return True, impl


        def check_verify_errors(result: TaskOutput) -> Tuple[bool, str]:
            try:
                report = _parse(result, VerifyFixReport)
                if not report.passed:
                    return (
                        False,
                        "Runtime verification failed. Fix: "
                        + ", ".join(report.remaining_failures[:20]),
                    )
                # Enforce .env.example presence when env vars are required
                if report.env_vars_required and (
                    ".env.example" not in report.modified_files
                ):
                    return (
                        False,
                        "env_vars_required is non-empty but .env.example was "
                        "not written. Add .env.example and list it in "
                        "modified_files[].",
                    )
                # UX conformance gate — new
                if not report.ux_conformance_passed:
                    failures = report.ux_conformance_failures or []
                    summary = ", ".join(
                        f"{f.kind}:{getattr(f, 'screen', getattr(f, 'component', '?'))}"
                        for f in failures[:20]
                    )
                    return (
                        False,
                        "UX conformance failed. Fix: "
                        + (summary or "<unspecified>"),
                    )
                return True, report
            except Exception as e:  # noqa: BLE001
                return False, f"Failed to parse VerifyFixReport: {e}"


        self.check_development_output = check_development_output
        self.check_verify_errors = check_verify_errors


        self.check_lint_errors = check_lint_errors
        self.check_tsconfig_lint_errors = check_tsconfig_lint_errors
        self.check_package_lint_errors = check_package_lint_errors
        self.check_build_errors = check_build_errors
        self.check_verify_errors = check_verify_errors

    # ----------------------------------------------------------------------
    # Agents
    # ----------------------------------------------------------------------
    @agent
    def developer(self) -> Agent:
        return Agent(
            config=self.agents_config["developer"],
            tools=[self.file_reader, self.file_writer, self.dir_reader, rag_tool],
            allow_delegation=False,
            llm=qwen38_27b,
            max_iter=100,
            verbose=True,
            mcps=[openproject_mcp(DEVELOPER_TOOLS), developer],
        )

    @agent
    def lint_fixer(self) -> Agent:
        return Agent(
            config=self.agents_config["lint_fixer"],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            mcps=[self.mcp_sandbox, developer],
            allow_delegation=False,
            llm=qwen38_27b,
            max_iter=150,
            verbose=True,
            function_calling_llm=qwen3coder,
        )

    @agent
    def tsconfig_fixer(self) -> Agent:
        return Agent(
            config=self.agents_config["tsconfig_fixer"],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            mcps=[self.mcp_sandbox, developer],
            allow_delegation=False,
            llm=qwen38_27b,
            max_iter=200,
            verbose=True,
            function_calling_llm=qwen3coder,
        )

    @agent
    def package_fixer(self) -> Agent:
        return Agent(
            config=self.agents_config["package_fixer"],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            mcps=[self.mcp_sandbox, developer],
            allow_delegation=False,
            llm=qwen38_27b,
            max_iter=200,
            verbose=True,
        )

    @agent
    def build_fixer(self) -> Agent:
        return Agent(
            config=self.agents_config["build_fixer"],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            mcps=[self.mcp_sandbox, developer],
            allow_delegation=False,
            llm=qwen38_27b,
            max_iter=200,
            verbose=True,
            function_calling_llm=qwen3coder,
        )

    @agent
    def verify_fixer(self) -> Agent:
        return Agent(
            config=self.agents_config["verify_fixer"],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            mcps=[self.mcp_sandbox, developer],
            allow_delegation=False,
            llm=qwen38_27b,
            max_iter=200,
            verbose=True,
            function_calling_llm=qwen3coder,
        )

    # ----------------------------------------------------------------------
    # Tasks
    # ----------------------------------------------------------------------
    # @task
    # def development_task(self) -> Task:
    #     task_config = self.tasks_config["development_task"]
    #     return Task(
    #         config=task_config,
    #         output_json=FrontendImplementation,
    #         agent=self.developer(),
    #         guardrails=[valid_json_syntax, self.check_development_output],
    #         guardrail_max_retries=5,
    #         async_execution=False,
    #         context=[],
    #     )


    @task
    def lint_fix_task(self) -> Task:
        task_config = self.tasks_config["lint_fix_task"]
        return Task(
            config=task_config,
            agent=self.lint_fixer(),
            output_json=LintFixReport,
            guardrails=[valid_json_syntax, self.check_lint_errors],
            guardrail_max_retries=20,
            # context=[self.development_task()],
        )

    @task
    def tsconfig_lint_fix_task(self) -> Task:
        task_config = self.tasks_config["tsconfig_lint_fix_task"]
        return Task(
            config=task_config,
            agent=self.tsconfig_fixer(),
            output_json=TsconfigFixReport,
            guardrails=[valid_json_syntax, self.check_tsconfig_lint_errors],
            guardrail_max_retries=100,
            context=[self.lint_fix_task()],
        )

    @task
    def package_lint_fix_task(self) -> Task:
        task_config = self.tasks_config["package_lint_fix_task"]
        return Task(
            config=task_config,
            agent=self.package_fixer(),
            output_json=PackageFixReport,
            guardrails=[valid_json_syntax, self.check_package_lint_errors],
            guardrail_max_retries=30,
            context=[self.tsconfig_lint_fix_task()],
        )

    @task
    def build_fix_task(self) -> Task:
        task_config = self.tasks_config["build_fix_task"]
        return Task(
            config=task_config,
            agent=self.build_fixer(),
            output_json=BuildFixReport,
            guardrails=[valid_json_syntax, self.check_build_errors],
            guardrail_max_retries=100,
            context=[self.package_lint_fix_task()],
        )

    @task
    def verify_fix_task(self) -> Task:
        task_config = self.tasks_config["verify_fix_task"]
        return Task(
            config=task_config,
            agent=self.verify_fixer(),
            output_json=VerifyFixReport,
            guardrails=[valid_json_syntax, self.check_verify_errors],
            guardrail_max_retries=60,   # bumped from 50 for conformance loops
            context=[self.build_fix_task()],
        )

    # ----------------------------------------------------------------------
    # Crew
    # ----------------------------------------------------------------------
    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            function_calling_llm=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
            verbose=True,
            skills=(
                typescript_skills
                + linting_skills
                + monorepo_skills
            ),
            prompt_file=os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "..",
                "..",
                "custom_prompts",
                "git.json",
            ),
            memory=True,
            embedder={
                "provider": "ollama",
                "config": {"model_name": "mxbai-embed-large:335m"},
            },
        )