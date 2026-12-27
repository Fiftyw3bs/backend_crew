"""React Native developer crew.

Implements an Expo or bare React Native app from the architecture doc.
Pipeline: development → lint → tsconfig → package → build → verify.
"""

import json
import os
from typing import List

from crewai import Agent, Crew, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.mcp import MCPServerStdio, create_static_tool_filter
from crewai.project import CrewBase, agent, crew, task
from crewai_fs_plus import DirectoryReadTool
from crewai_tools import DirectoryReadTool as DRT
from crewai_tools import FileReadTool, FileWriterTool

from backend_crew.crews.guardrail import (
    valid_json_syntax,
    validate_paths_resolve,
    validate_rn_app_root,
)
from backend_crew.crews.llms import qwen38_27b
from backend_crew.crews.mcp_servers import DEVELOPER_TOOLS, openproject_mcp
from backend_crew.crews.schema import (
    ReactNativeImplementation,
    UXManifest,
)
from backend_crew.mcps.codegraph import codegraph_mcp
from backend_crew.mcps.git import developer
from backend_crew.skills.linting import linting_skills
from backend_crew.skills.mobile import mobile_platform_skills
from backend_crew.skills.monorepo import monorepo_skills
from backend_crew.skills.react_native import react_native_skills
from backend_crew.skills.typescript import typescript_skills
from backend_crew.tools.rag import mk_rag_tool


class ScopedFileReadTool(FileReadTool):
    """FileReadTool that enforces an allowlist derived from ux-manifest.json.

    Before the manifest exists (during ux_discovery_task) the tool is
    permissive — discovery has to explore. Once reports/ux-manifest.json
    is written, every subsequent read is checked against allowed_read_roots
    from that manifest. Denied reads return a short string rather than
    raising, so the agent can recover by following the manifest.
    """

    def __init__(self, base_path: str, **kwargs):
        super().__init__(directory=base_path, **kwargs)
        self._base_path = os.path.realpath(base_path)
        self._allowed: list[str] | None = None
        self._loaded = False

    def _load_allowlist(self) -> list[str] | None:
        path = os.path.join(self._base_path, "reports", "ux-manifest.json")
        if not os.path.isfile(path):
            return None
        m = json.load(open(path))

        roots = [os.path.join(self._base_path, "reports")]
        rn = m.get("rn_app_root") or ""
        # single-project: rn_app_root may be "" or "." — treat as base_path itself
        roots.append(
            os.path.join(self._base_path, rn)
            if rn not in ("", ".")
            else self._base_path
        )

        if m.get("ux_present"):
            anchor = next(
                (
                    m.get(k)
                    for k in ("handoff_index", "tokens_file", "api_screen_map")
                    if m.get(k)
                ),
                None,
            )
            if anchor:
                ux_root = os.path.dirname(os.path.join(self._base_path, anchor))
                roots.append(ux_root)

        return [os.path.realpath(r) for r in roots]

    def _is_allowed(self, file_path: str) -> bool:
        candidates = []
        if os.path.isabs(file_path):
            candidates.append(os.path.realpath(file_path))
        else:
            candidates.append(os.path.realpath(file_path))                    # relative to cwd
            candidates.append(os.path.realpath(os.path.join(self._base_path, file_path)))
        return any(
            c == r or c.startswith(r + os.sep)
            for c in candidates for r in self._allowed
        )

    def _run(self, file_path: str, **kwargs):
        if not self._loaded:
            self._allowed = self._load_allowlist()
            self._loaded = (
                self._allowed is not None
            )  # keep trying until manifest exists
        if self._allowed is not None and not self._is_allowed(file_path):
            rel = [os.path.relpath(r, self._base_path) for r in self._allowed]
            return (
                f"Access denied: {file_path} is outside the RN app scope "
                f"(allowed: {rel}). Follow the manifest's read_order and "
                f"per-screen file lists."
            )
        return super()._run(file_path=file_path, **kwargs)


class ScopedDirectoryReadTool(DirectoryReadTool):
    """Same allowlist, applied to directory listings."""

    def __init__(self, base_path: str, **kwargs):
        super().__init__(directory=base_path, **kwargs)
        self._base_path = os.path.realpath(base_path)
        self._allowed: list[str] | None = None
        self._loaded = False

    def _is_allowed(self, file_path: str) -> bool:
        candidates = []
        if os.path.isabs(file_path):
            candidates.append(os.path.realpath(file_path))
        else:
            candidates.append(os.path.realpath(file_path))                    # relative to cwd
            candidates.append(os.path.realpath(os.path.join(self._base_path, file_path)))
        return any(
            c == r or c.startswith(r + os.sep)
            for c in candidates for r in self._allowed
        )

    def _load_allowlist(self) -> list[str] | None:
        path = os.path.join(self._base_path, "reports", "ux-manifest.json")
        if not os.path.isfile(path):
            return None
        m = json.load(open(path))

        roots = [os.path.join(self._base_path, "reports")]
        rn = m.get("rn_app_root") or ""
        # single-project: rn_app_root may be "" or "." — treat as base_path itself
        roots.append(
            os.path.join(self._base_path, rn)
            if rn not in ("", ".")
            else self._base_path
        )

        if m.get("ux_present"):
            anchor = next(
                (
                    m.get(k)
                    for k in ("handoff_index", "tokens_file", "api_screen_map")
                    if m.get(k)
                ),
                None,
            )
            if anchor:
                ux_root = os.path.dirname(os.path.join(self._base_path, anchor))
                roots.append(ux_root)

        return [os.path.realpath(r) for r in roots]

    def _run(self, directory: str, **kwargs):
        if not self._loaded:
            self._allowed = self._load_allowlist()
            self._loaded = self._allowed is not None
        if self._allowed is not None and not self._is_allowed(directory):
            return f"Access denied: {directory} is outside the RN app scope."
        return super()._run(directory=directory, **kwargs)


def make_manifest_guardrail(base_path: str):
    """Factory: returns a guardrail bound to base_path.

    Runs after valid_json_syntax, so task_output is already a UXManifest
    (CrewAI passes the validated model when output_json is set; string
    versions are handled for safety).
    """

    def _guard(task_output: UXManifest):
        manifest = task_output
        if isinstance(manifest, str):
            try:
                manifest = UXManifest.model_validate_json(manifest)
            except Exception as e:
                return False, f"manifest not parseable as UXManifest: {e}"

        err = validate_rn_app_root(base_path, manifest.rn_app_root)
        if err:
            return False, err

        err = validate_paths_resolve(base_path, manifest)
        if err:
            return False, err

        return True, task_output

    return _guard


@CrewBase
class ReactNativeDeveloperCrew:
    """Frontend crew specialized for React Native (Expo and bare RN)."""

    agents: List[BaseAgent]
    tasks: List[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    def _load_allowlist(self) -> list[str] | None:
        path = os.path.join(self.base_path, "reports", "ux-manifest.json")
        if not os.path.isfile(path):
            return None
        m = json.load(open(path))

        roots = [os.path.join(self.base_path, "reports")]
        rn = m.get("rn_app_root") or ""
        # single-project: rn_app_root may be "" or "." — treat as base_path itself
        roots.append(
            os.path.join(self.base_path, rn) if rn not in ("", ".") else self.base_path
        )

        if m.get("ux_present"):
            anchor = next(
                (
                    m.get(k)
                    for k in ("handoff_index", "tokens_file", "api_screen_map")
                    if m.get(k)
                ),
                None,
            )
            if anchor:
                ux_root = os.path.dirname(os.path.join(self.base_path, anchor))
                roots.append(ux_root)

        return [os.path.relpath(r, self.base_path) + '/**' for r in roots]

    def __init__(
        self,
        correction_agent: Agent = None,
        base_path: str = "./sample-project",
    ):

        self.file_reader = FileReadTool(
            directory=base_path,
            description="Read the content of a file, e.g., architecture.md",
        )
        self.dir_reader = DirectoryReadTool(
            directory=base_path,
            # whitelist=["reports/**", "*.csv", "ux/**"],
            # whitelist=["ux-manifest.json", "*.csv", "**/ux/**"],
            blacklist=["**/node_modules/**", ".git/**", ".nx/**", ".pnpm/**"],
        )
        self.file_writer = FileWriterTool(
            directory=base_path,
            description="Write or overwrite a file with given content",
        )
        self.correction_agent = correction_agent
        self.base_path = base_path

        # --- Sandbox MCP (identical to web/backend crews) -----------------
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

        self.dev_file_reader = ScopedFileReadTool(base_path=base_path)  # lazy-scoped
        print('self._load_allowlist()', self._load_allowlist())
        self.dev_dir_reader = DirectoryReadTool(
            directory=base_path, whitelist=self._load_allowlist()
        )  # lazy-scoped
        self.rag_tool = mk_rag_tool(
            os.path.join(base_path, "reports", file)
            for file in ["requirements.md", "architecture.md"]
        )

    # ------------------------------------------------------------------
    # Agents
    # ------------------------------------------------------------------
    @agent
    def ux_reader(self) -> Agent:
        return Agent(
            config=self.agents_config["ux_reader"],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            allow_delegation=False,
            llm=qwen38_27b,
            max_iter=60,
            verbose=True,
        )

    @agent
    def developer(self) -> Agent:
        return Agent(
            config=self.agents_config["developer"],
            tools=[
                self.dev_file_reader,
                self.file_writer,
                self.dev_dir_reader,
                self.rag_tool,
            ],
            allow_delegation=False,
            llm=qwen38_27b,
            max_iter=100,
            verbose=True,
            mcps=[
                openproject_mcp(DEVELOPER_TOOLS),
                developer,
                codegraph_mcp(self.base_path),
            ],
        )

    # ------------------------------------------------------------------
    # Tasks (order enforces the pipeline via context=[...])
    # ------------------------------------------------------------------

    # @task
    # def ux_discovery_task(self) -> Task:
    #     return Task(
    #         config=self.tasks_config["ux_discovery_task"],
    #         agent=self.ux_reader(),
    #         output_json=UXManifest,
    #         guardrails=[valid_json_syntax, make_manifest_guardrail(self.base_path)],
    #         guardrail_max_retries=3,
    #         async_execution=False,
    #     )

    @task
    def development_task(self) -> Task:
        return Task(
            config=self.tasks_config["development_task"],
            output_json=ReactNativeImplementation,
            agent=self.developer(),
            guardrails=[valid_json_syntax],
            guardrail_max_retries=5,
            async_execution=False,
            # context=[self.ux_discovery_task()],
        )

    # ------------------------------------------------------------------
    # Crew
    # ------------------------------------------------------------------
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
                + react_native_skills
                + mobile_platform_skills
                + monorepo_skills
            ),
            prompt_file=os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "..",
                "..",
                "custom_prompts",
                "git.json",
            ),
        )
