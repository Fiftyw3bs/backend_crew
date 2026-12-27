"""CollectorCrew — runs the collect task for a single phase.

Instantiate with `phase in {"lint", "typecheck", "build", "verify"}`.
Each instantiation holds exactly ONE collector agent + ONE collect task
for that phase.

Why all four @agent / @task methods are defined even though only one is
used per run: CrewBase's `map_all_task_variables` iterates every entry in
`tasks.yaml` and looks up `agents[agent_name]()` by the `@agent`-decorated
method name. If any agent referenced in `tasks.yaml` has no matching
method, initialisation crashes with `KeyError`. We therefore declare all
four method names and have each one return a **cached** phase-specific
agent / task, so only one real instance is ever constructed.
"""
from __future__ import annotations

import os
from typing import List, Tuple

from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.mcp import MCPServerStdio, create_static_tool_filter
from crewai.project import CrewBase, agent, crew, task
from crewai_fs_plus import DirectoryReadTool
from crewai_tools import FileReadTool, FileWriterTool

from backend_crew.crews.fixers.schema import (
    BuildCollectReport,
    LintCollectReport,
    TypecheckCollectReport,
    VerifyCollectReport,
)
from backend_crew.crews.llms import qwen3coder, qwen38_27b
from backend_crew.mcps.git import linter
from backend_crew.skills.linting import linting_skills
from backend_crew.skills.monorepo import monorepo_skills
from backend_crew.skills.nestjs import activated_nestjs_skills
from backend_crew.skills.sandbox import sandbox_skills
from backend_crew.skills.typescript import typescript_skills

PHASE_SCHEMA = {
    "lint": LintCollectReport,
    "typecheck": TypecheckCollectReport,
    "build": BuildCollectReport,
    "verify": VerifyCollectReport,
}

@CrewBase
class CollectorCrew:
    """Single-phase collector crew."""

    agents: List[BaseAgent]
    tasks: List[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    def _wire_file_guardrail(self) -> None:
        """Validate the on-disk collected report; return a compact status."""
        base_path = self.base_path
        phase = self.phase
        schema = self._schema

        def _check(result) -> Tuple[bool, object]:
            path = os.path.join(base_path, "reports", f"{phase}-collected.json")
            if not os.path.exists(path):
                return False, (
                    f"Collector did not write {path}. Write the CollectReport "
                    f"JSON to that path via FileWriterTool before finishing, "
                    f"then emit a one-line status."
                )
            try:
                with open(path, "r", encoding="utf-8") as f:
                    report = schema.model_validate_json(f.read())
            except Exception as e:  # noqa: BLE001
                return False, f"Report at {path} is invalid: {e}"
            # Return a compact status object — not the full report — so the
            # TaskOutput (and any downstream flow state) stays small.
            return True, {"path": path, "issue_count": len(report.issues)}

        self._file_guardrail = _check


    def _get_task(self) -> Task:
        if self._task_cache is None:
            self._task_cache = Task(
                config=self.tasks_config[f"{self.phase}_collect_task"],
                agent=self._get_agent(),
                # No output_json — the collector writes reports/<phase>-collected.json
                # via FileWriterTool and emits a one-line status. The guardrail
                # validates the file, so TaskOutput stays small.
                guardrails=[self._file_guardrail],
                guardrail_max_retries=5,
            )
        return self._task_cache

    def __init__(self, base_path: str = "./sample-project", phase: str = "lint"):
        if phase not in PHASE_SCHEMA:
            raise ValueError(f"Unknown phase: {phase}")
            
        base_path = os.path.abspath(base_path)
        if not os.path.isdir(base_path):
            raise ValueError(
                f"CollectorCrew base_path does not exist or is not a "
                f"directory: {base_path}"
            )

        self.base_path = base_path
        self.phase = phase
        self._schema = PHASE_SCHEMA[phase]
        self._wire_file_guardrail()

        # cache — populated lazily by the @agent / @task methods
        self._agent_cache: Agent | None = None
        self._task_cache: Task | None = None

        self.file_reader = FileReadTool(
            directory=base_path,
            description="Read a file, e.g. reports/build-output.txt",
        )
        self.dir_reader = DirectoryReadTool(
            directory=base_path,
            blacklist=[
                "**/node_modules/**", ".git/**", ".nx/**", ".codegraph/**",
                ".pnpm/**", "**/dist/**", "**/.next/**", "ux/**", "reports/*-collected.json"
            ],
        )
        self.file_writer = FileWriterTool(
            directory=base_path,
            description="Write or overwrite a file with given content",
        )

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

        self._mcps = [self.mcp_sandbox, linter]
        if phase == "verify":
            self.mcp_mobile = MCPServerStdio(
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
            self._mcps.append(self.mcp_mobile)

    # ------------------------------------------------------------------
    # cached phase-specific agent + task
    # ------------------------------------------------------------------
    def _get_agent(self) -> Agent:
        if self._agent_cache is None:
            self._agent_cache = Agent(
                config=self.agents_config[f"{self.phase}_collector"],
                tools=[self.file_reader, self.file_writer, self.dir_reader],
                mcps=self._mcps,
                allow_delegation=False,
                llm=qwen38_27b,
                max_iter=200,
                verbose=True,
                # function_calling_llm=qwen3coder,
            )
        return self._agent_cache

    # ------------------------------------------------------------------
    # @agent methods — one per name referenced in tasks.yaml
    # all return the same cached phase-specific agent
    # ------------------------------------------------------------------
    @agent
    def lint_collector(self) -> Agent:
        return self._get_agent()

    @agent
    def typecheck_collector(self) -> Agent:
        return self._get_agent()

    @agent
    def build_collector(self) -> Agent:
        return self._get_agent()

    @agent
    def verify_collector(self) -> Agent:
        return self._get_agent()

    # ------------------------------------------------------------------
    # @task methods — one per name referenced in tasks.yaml
    # all return the same cached phase-specific task
    # ------------------------------------------------------------------
    @task
    def lint_collect_task(self) -> Task:
        return self._get_task()

    @task
    def typecheck_collect_task(self) -> Task:
        return self._get_task()

    @task
    def build_collect_task(self) -> Task:
        return self._get_task()

    @task
    def verify_collect_task(self) -> Task:
        return self._get_task()

    # ------------------------------------------------------------------
    # crew
    # ------------------------------------------------------------------
    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=[self._get_agent()],
            tasks=[self._get_task()],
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
