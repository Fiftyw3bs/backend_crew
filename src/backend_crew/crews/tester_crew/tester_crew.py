import os
from typing import List, Tuple

from chromadb import EmbeddingFunction
from crewai import LLM, Agent, Crew, Task, TaskOutput
from crewai.mcp import MCPServerStdio, create_static_tool_filter
from crewai.project import CrewBase, agent, crew, task
from crewai_tools import DirectoryReadTool, FileReadTool, FileWriterTool
from pydantic import BaseModel

from backend_crew.crews.guardrail import valid_json_syntax
from backend_crew.crews.llms import (
    deepseek,
    function_calling_llm,
    qwen38_27b,
)
from backend_crew.mcps.git import tester
from backend_crew.skills.nodejs import nodejs_skills
from backend_crew.skills.typescript import typescript_skills
from backend_crew.skills.unittest import unittest_skills


class TestGenerationReport(BaseModel):
    generated_tests: List[dict]   # [{source_file, test_file}]
    skipped_existing: List[str]


class TestExecutionReport(BaseModel):
    passed: bool
    num_total_tests: int
    num_passed: int
    num_failed: int
    failures: List[dict]   # {title, message, stack, file}
    coverage: dict         # {lines, branches, functions}
    command_executed: str
    exit_code: int
    fixed_errors: List[str]
    unresolved_errors: List[str]
    modified_files: List[str]


@CrewBase
class TesterCrew:
    def __init__(self, correction_agent: Agent = None, base_path: str = "./sample-project"):
        self.file_reader = FileReadTool()
        self.dir_reader = DirectoryReadTool(directory=base_path)
        self.file_writer = FileWriterTool(directory=base_path)
        self.correction_agent = correction_agent

        # MCP sandbox server (adjust path to your binary)
        self.mcp_sandbox = MCPServerStdio(
            command=os.getenv("SANDBOX_MCP_PATH"),  # update!
            args=[],
            tool_filter=create_static_tool_filter(
                allowed_tool_names=[
                    "sandbox_initialize",
                    "sandbox_exec",
                    "copy_file",
                    "sandbox_stop",
                    "copy_project",
                    "write_file_sandbox",
                    "copy_file_from_sandbox",
                ]
            ),
            cache_tools_list=True,
        )

    # ------------------------------------------------------------------
    # Agents
    # ------------------------------------------------------------------
    @agent
    def test_strategist(self) -> Agent:
        return Agent(
            config=self.agents_config['test_strategist'],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            llm=qwen38_27b,          # strong reasoning for architecture analysis
            allow_delegation=False,
            max_iter=30
        )

    @agent
    def test_generator(self) -> Agent:
        return Agent(
            config=self.agents_config['test_generator'],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            llm=qwen38_27b,
            allow_delegation=False,
            mcps=[tester],
            max_iter=30
        )

    @agent
    def test_runner(self) -> Agent:
        return Agent(
            config=self.agents_config['test_runner'],
            tools=[self.file_reader, self.file_writer],
            mcps=[self.mcp_sandbox, tester],
            llm=qwen38_27b,
            allow_delegation=False,
            max_iter=20
        )

    # ------------------------------------------------------------------
    # Tasks
    # ------------------------------------------------------------------
    @task
    def test_strategy_task(self) -> Task:
        task_config = self.tasks_config['test_strategy_task']
        return Task(
            config=task_config,
            agent=self.test_strategist(),
            # No JSON guardrail – output is Markdown, not JSON
            guardrail_max_retries=30
        )

    @task
    def test_generation_task(self) -> Task:
        task_config = self.tasks_config['test_generation_task']
        return Task(
            config=task_config,
            agent=self.test_generator(),
            allow_delegation=False,
            max_iter=20,
            context=[self.test_strategy_task()],   # ← depends on strategy
            # guardrails=[valid_json_syntax],
            # guardrail_max_retries=50
        )

    @task
    def test_execution_and_fixing_task(self) -> Task:
        def check_all_tests_pass(result: TaskOutput) -> Tuple[bool, str]:
            try:
                report = result.pydantic if result.pydantic else TestExecutionReport.model_validate_json(result.raw)
                if report.unresolved_errors:
                    return False, f"Unresolved test failures: {report.unresolved_errors}"
            except Exception as e:
                return False, f"Error validating test fixing report: {e}"
            return True, result

        task_config = self.tasks_config['test_execution_and_fixing_task']
        return Task(
            config=task_config,
            agent=self.test_runner(),
            context=[self.test_generation_task()],
            guardrails=[check_all_tests_pass],
            guardrail_max_retries=5,
            output_json=TestExecutionReport,
        )

    # ------------------------------------------------------------------
    # Crew assembly
    # ------------------------------------------------------------------
    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            verbose=True,
            function_calling_llm=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
            skills=typescript_skills + unittest_skills + nodejs_skills,
            prompt_file=os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "..",
                "..",
                "custom_prompts",
                "git.json",
            ),
            # memory=True,
            # embedder={"provider": "ollama", "config": {"model_name": "mxbai-embed-large:335m"}},
        )