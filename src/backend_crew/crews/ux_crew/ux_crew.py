import hashlib
import json
import os
from pathlib import Path
from typing import List

from crewai import Agent, Crew, Process, Task, mcp
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task
from crewai.tools import BaseTool
from crewai_fs_plus import DirectoryReadTool
from crewai_tools import FileReadTool, FileWriterTool

from backend_crew.crews.guardrail import (
    unwrap_task_output,
    valid_handoff_completeness,
    valid_json_syntax,
)
from backend_crew.crews.llms import qwen38_27b
from backend_crew.crews.schema import DesignSystemOutput, UXDesignOutput
from backend_crew.mcps.git import ux
from backend_crew.skills.accessibility import accessibility_skills
from backend_crew.skills.design_system import design_system_skills
from backend_crew.skills.mobile import mobile_platform_skills
from backend_crew.skills.ux import ux_research_skills
from backend_crew.tools.rag import rag_tool

# Module-level state: persists across tool calls and guardrail checks within
# the same crew run. Guards against context truncation forgetting the freeze.
_FROZEN_FILE_HASHES: dict[str, str] = {}
_TASK_COMPLETE_FLAGS: dict[str, bool] = {}


class TaskCompleteTool(BaseTool):
    """Explicit completion signal — replaces prose 'STOP' instructions."""

    name: str = "task_complete"
    description: str = (
        "Call this EXACTLY ONCE as the final action of a task to signal that "
        "all artifacts have been written. Do not call it before all files are "
        "saved. After calling, emit the required manifest (or JSON schema) "
        "and stop. Do not read any file to compose the manifest."
    )

    def _run(self, task_name: str) -> str:
        _TASK_COMPLETE_FLAGS[task_name] = True
        return (
            f"Task '{task_name}' marked complete. "
            "Emit the manifest now and stop. Do not read any file."
        )


class FreezeFileTool(BaseTool):
    """Records a SHA-256 hash of a file that must not be modified afterwards."""

    name: str = "freeze_file"
    description: str = (
        "Record the content hash of a file that must not be modified after "
        "this point. Call immediately after writing a frozen artifact "
        "(e.g. 04-design-tokens.json). A guardrail verifies the hash is "
        "unchanged at the end of the next task."
    )

    def _run(self, file_path: str) -> str:
        p = Path(file_path).resolve()
        if not p.exists():
            return f"ERROR: {file_path} does not exist; cannot freeze."
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        _FROZEN_FILE_HASHES[str(p)] = digest
        return f"Frozen {p} (sha256:{digest[:12]}…). Do not modify this file."


def _verify_file_not_modified(file_path: Path) -> tuple[bool, str]:
    key = str(file_path.resolve())
    expected = _FROZEN_FILE_HASHES.get(key)
    if expected is None:
        return False, (
            f"{file_path} was never frozen. Call freeze_file with its path "
            "in the same task that wrote it."
        )
    if not file_path.exists():
        return False, f"{file_path} was frozen but no longer exists."
    actual = hashlib.sha256(file_path.read_bytes()).hexdigest()
    if actual != expected:
        return False, (
            f"{file_path} was modified after being frozen "
            f"(expected sha256:{expected[:12]}…, got sha256:{actual[:12]}…). "
            "The token file is FROZEN — regenerate from scratch."
        )
    return True, ""

@CrewBase
class UXCrew:
    """UX crew: turns backend architecture into a frontend handoff package."""

    agents: List[BaseAgent]
    tasks: List[Task]

    def __init__(self, base_path: str):
        self.base_path = Path(base_path).resolve()
        self.file_writer = FileWriterTool()
        self.file_reader = FileReadTool()
        self.dir_reader = DirectoryReadTool(
            directory=str(self.base_path),
            blacklist=["**/node_modules/**", ".git/**", ".nx/**", ".pnpm/**", "*.ts"],
        )
        self.llm = qwen38_27b

    # ---------- guardrails ----------

    def _validate_tokens_task(self, report) -> tuple[bool, str]:
        """Token file exists, was frozen, and task_complete was called."""
        tokens_path = self.base_path / "ux" / "04-design-tokens.json"
        if not tokens_path.exists():
            return False, (
                "04-design-tokens.json was not written. Use FileWriterTool to "
                "create it before calling task_complete."
            )
        if str(tokens_path.resolve()) not in _FROZEN_FILE_HASHES:
            return False, (
                "Token file was written but never frozen. Call the "
                "`freeze_file` tool with the token file path immediately "
                "after writing it, then call `task_complete`."
            )
        if not _TASK_COMPLETE_FLAGS.get("design_tokens_task"):
            return False, (
                "task_complete was not called. Call `task_complete` with "
                "task_name='design_tokens_task' after freezing the file."
            )
        try:
            json.loads(tokens_path.read_text())
        except Exception as exc:
            return False, f"04-design-tokens.json is not valid JSON: {exc}"
        return True, ""

    def _validate_artifacts_task(self, report) -> tuple[bool, str]:
        """All artifacts written, token file unchanged, task_complete called."""
        ux = self.base_path / "ux"

        for name in ("06-platform-mapping.md", "06a-breakpoints.md"):
            if not (ux / name).exists():
                return False, f"{name} was not written."

        components_dir = ux / "05-components"
        if not components_dir.exists():
            return False, "05-components/ directory was not created."
        briefs = list(components_dir.glob("*.md"))
        if not 8 <= len(briefs) <= 15:
            return False, (
                f"05-components/ must contain 8–15 briefs; found {len(briefs)}. "
                "Add or consolidate briefs, then call task_complete."
            )

        ok, err = _verify_file_not_modified(ux / "04-design-tokens.json")
        if not ok:
            return False, err

        if not _TASK_COMPLETE_FLAGS.get("design_system_artifacts_task"):
            return False, (
                "task_complete was not called for "
                "design_system_artifacts_task. Call it after all files are "
                "written, then emit the JSON manifest."
            )
        return True, ""

    def _validate_design_system_output(self, report) -> tuple[bool, str]:
        model, json_dict = unwrap_task_output(report)

        if model is not None:
            artifacts = getattr(model, "artifacts", None) or []
            frozen_ack = getattr(model, "frozen_acknowledged", None)
        elif json_dict is not None:
            artifacts = json_dict.get("artifacts") or []
            frozen_ack = json_dict.get("frozen_acknowledged")
        else:
            return False, (
                "Final message was not parseable as DesignSystemOutput. Emit "
                "ONLY a JSON object matching the schema — no prose, no markdown "
                'fences. Example: {"artifacts": ["ux/06-platform-mapping.md", '
                '"ux/06a-breakpoints.md", "ux/05-components/button.md"], '
                '"frozen_acknowledged": true}'
            )

        if not artifacts:
            return False, (
                "artifacts is empty — must list ux/06-platform-mapping.md, "
                "ux/06a-breakpoints.md, and every ux/05-components/*.md path."
            )
        if not frozen_ack:
            return False, (
                "frozen_acknowledged must be true — the token file is FROZEN."
            )
        return True, ""

    # ---------- agents ----------

    @agent
    def ux_lead(self) -> Agent:
        return Agent(
            config=self.agents_config["ux_lead"],
            tools=[self.file_reader, self.file_writer, self.dir_reader, rag_tool],
            verbose=True,
            mcp=[ux],
            allow_delegation=False,
            max_iter=100,
            llm=self.llm,
            skills=ux_research_skills + mobile_platform_skills,
        )

    @agent
    def design_system_engineer(self) -> Agent:
        return Agent(
            config=self.agents_config["design_system_engineer"],
            tools=[
                self.file_reader,
                self.file_writer,
                self.dir_reader,
                TaskCompleteTool(),
                FreezeFileTool(),
            ],
            verbose=True,
            mcp=[ux],
            allow_delegation=False,
            max_iter=100,
            llm=self.llm,
            skills=design_system_skills + mobile_platform_skills,
        )

    @agent
    def design_qa(self) -> Agent:
        return Agent(
            config=self.agents_config["design_qa"],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            verbose=True,
            mcp=[ux],
            allow_delegation=False,
            max_iter=80,
            llm=self.llm,
            skills=accessibility_skills,
        )

    # ---------- tasks ----------

    @task
    def ux_foundation_task(self) -> Task:
        return Task(
            config=self.tasks_config["ux_foundation_task"],
            agent=self.ux_lead(),
        )

    @task
    def design_tokens_task(self) -> Task:
        return Task(
            config=self.tasks_config["design_tokens_task"],
            agent=self.design_system_engineer(),
            guardrails=[self._validate_tokens_task],
            guardrail_max_retries=3,
        )

    @task
    def design_system_artifacts_task(self) -> Task:
        return Task(
            config=self.tasks_config["design_system_artifacts_task"],
            agent=self.design_system_engineer(),
            output_json=DesignSystemOutput,
            guardrails=[
                valid_json_syntax,
                self._validate_artifacts_task,
                self._validate_design_system_output,
            ],
            guardrail_max_retries=3,
        )

    @task
    def screen_specs_task(self) -> Task:
        return Task(
            config=self.tasks_config["screen_specs_task"],
            agent=self.ux_lead(),
        )

    @task
    def handoff_qa_task(self) -> Task:
        return Task(
            config=self.tasks_config["handoff_qa_task"],
            agent=self.design_qa(),
            output_json=UXDesignOutput,
            guardrails=[valid_json_syntax, valid_handoff_completeness],
            guardrail_max_retries=2,
        )

    # ---------- crew ----------

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            process=Process.sequential,
            verbose=True,
            function_calling_llm=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
            prompt_file=os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "..",
                "..",
                "custom_prompts",
                "git.json",
            ),
        )