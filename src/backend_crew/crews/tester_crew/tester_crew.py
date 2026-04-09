
import os
from typing import List, Tuple

from chromadb import EmbeddingFunction
from crewai import LLM, Agent, Crew, Task, TaskOutput
from crewai.mcp import MCPServerStdio, create_static_tool_filter
from crewai.project import CrewBase, agent, task, crew
from crewai_tools import DirectoryReadTool, FileReadTool, FileWriterTool
from pydantic import BaseModel

from backend_crew.crews.guardrail import ensure_not_empty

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

class TestFixingReport(BaseModel):
    fixed_errors: List[str]
    unresolved_errors: List[str]
    modified_files: List[str]

@CrewBase
class TesterCrew:
    def __init__(self, correction_agent: Agent = None, base_path: str = "./sample-project"):
        self.file_reader = FileReadTool()
        self.dir_reader = DirectoryReadTool(directory=base_path)
        self.file_writer = FileWriterTool(directory=base_path)
        self.llm = LLM(
            model="deepseek/deepseek-coder",
            base_url="https://api.deepseek.com/v1",
            api_key=os.getenv("DEEPSEEK_API_KEY"),
            temperature=0.7,
            max_tokens=8192,
            timeout=600,               # seconds
            max_retries=3,             # auto‑retry on failure
            stream=False
        )
        self.correction_agent = correction_agent

        # MCP sandbox server (adjust path to your binary)
        self.mcp_sandbox = MCPServerStdio(
            command="/Users/pfhem/Downloads/code-sandbox-mcp-darwin-arm64",  # update!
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

    # --- New agents ---
    @agent
    def test_generator(self) -> Agent:
        return Agent(
            config=self.agents_config['test_generator'],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            llm=self.llm,
            allow_delegation=False,
            max_iter=30
        )

    @agent
    def test_runner(self) -> Agent:
        return Agent(
            config=self.agents_config['test_runner'],
            tools=[self.file_reader, self.file_writer],  # no direct file tools needed inside sandbox, but keep for config
            mcps=[self.mcp_sandbox],
            llm=self.llm,
            allow_delegation=False,
            max_iter=20
        )

    @agent
    def test_fixer(self) -> Agent:
        return Agent(
            config=self.agents_config['test_fixer'],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            llm=self.llm,
            allow_delegation=False,
            max_iter=50
        )

    # --- New tasks ---
    @task
    def test_generation_task(self) -> Task:
        task_config = self.tasks_config['test_generation_task']
        return Task(
            config=task_config,
            agent=self.test_generator(),
            output_json=TestGenerationReport,
            guardrails=[ensure_not_empty],
            guardrail_max_retries=50
        )

    @task
    def test_execution_task(self) -> Task:
        task_config = self.tasks_config['test_execution_task']
        return Task(
            config=task_config,
            agent=self.test_runner(),
            output_json=TestExecutionReport,
            guardrails=[ensure_not_empty],
            guardrail_max_retries=20
        )

    @task
    def test_fixing_task(self) -> Task:
        # Define a guardrail that checks if all tests pass
        def check_all_tests_pass(result: TaskOutput) -> Tuple[bool, str]:
            try:
                report = result.pydantic if result.pydantic else TestFixingReport.model_validate_json(result.raw)
                if report.unresolved_errors:
                    return False, f"Unresolved test failures: {report.unresolved_errors}"
            except Exception as e:
                return False, f"Error validating test fixing report: {e}"
            return True, "All tests pass after fixing."

        task_config = self.tasks_config['test_fixing_task']
        return Task(
            config=task_config,
            agent=self.test_fixer(),
            output_json=TestFixingReport,
            guardrails=[check_all_tests_pass, ensure_not_empty],
            guardrail_max_retries=100,
            context=[self.test_execution_task()]   # depends on test results
        )

    # --- Optional: final test re-run after fixes ---
    @task
    def test_final_verification_task(self) -> Task:
        """Re-run tests after fixing to confirm everything passes."""
        task_config = self.tasks_config['test_execution_task']   # reuse same config
        return Task(
            config=task_config,
            agent=self.test_runner(),
            output_json=TestExecutionReport,
            guardrails=[ensure_not_empty],
            context=[self.test_fixing_task()]
        )

    @crew
    def crew(self) -> Crew:
        # Include all new agents and tasks. Order:
        # 1. test_generation_task
        # 2. test_execution_task
        # 3. test_fixing_task (optional, loops if guardrail retries)
        # 4. test_final_verification_task (optional)
        return Crew(
            agents=self.agents,   # includes test_generator, test_runner, test_fixer
            tasks=self.tasks,     # includes the new tasks
            verbose=True,
            function_calling_llm=LLM(
                model=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
                base_url="http://localhost:11434/v1",
                api_key="ollama"
            ),
            memory=True,
            embedder={"provider": "ollama", "config": {"model_name": "mxbai-embed-large:335m"}},
        )