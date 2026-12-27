import os
from typing import List, Tuple

from crewai import Agent, Crew, Task, TaskOutput
from crewai.mcp import MCPServerStdio, create_static_tool_filter
from crewai.project import CrewBase, agent, crew, task
from backend_crew.tools.rag import mk_rag_tool
from crewai_fs_plus import DirectoryReadTool
from crewai_tools import FileReadTool, FileWriterTool
from pydantic import BaseModel, Field

from backend_crew.crews.guardrail import valid_json_syntax
from backend_crew.crews.llms import (
    qwen3coder,
    qwen38_27b,
)
from backend_crew.mcps.codegraph import codegraph_mcp
from backend_crew.mcps.git import tester
from backend_crew.skills.monorepo import monorepo_skills
from backend_crew.skills.nodejs import nodejs_skills
from backend_crew.skills.typescript import typescript_skills
from backend_crew.skills.unittest import unittest_skills

# ---------------------------------------------------------------------------
# Structured reports
# ---------------------------------------------------------------------------


class PackageInfo(BaseModel):
    """Per-package entry of reports/packages.json."""

    name: str
    path: str  # monorepo-relative
    framework: str  # nestjs | react | types-only | docs | ...
    testRunner: str  # jest | vitest | mocha | node:test | ava | none
    hasOwnJestConfig: bool = False
    hasOwnTestScript: bool = False
    testTargets: List[str] = Field(default_factory=list)  # ["test", "test:e2e"]
    existingTests: List[str] = Field(default_factory=list)
    sourceFiles: List[str] = Field(default_factory=list)
    skip: bool = False  # true for types-only / docs / no-tests-needed


class PackagesManifest(BaseModel):
    """Machine-readable monorepo test strategy."""

    tool: str  # nx | turbo | pnpm | yarn | npm | none
    rootTestCommand: str = ""
    packages: List[PackageInfo]


class GeneratedTest(BaseModel):
    package: str
    source_file: str  # monorepo-relative
    test_file: str  # monorepo-relative


class TestGenerationReport(BaseModel):
    packages_processed: List[str] = Field(default_factory=list)
    generated_tests: List[GeneratedTest] = Field(default_factory=list)
    skipped_existing: List[str] = Field(default_factory=list)


class TestFailure(BaseModel):
    package: str
    test_name: str
    error: str


class TestExecutionReport(BaseModel):
    passed: bool
    num_total_tests: int
    num_passed: int
    num_failed: int
    failures: List[TestFailure] = Field(default_factory=list)
    coverage: dict = Field(default_factory=dict)  # { pkg: {...}, "__total__": {...} }
    command_executed: str
    exit_code: int
    fixed_errors: List[str] = Field(default_factory=list)
    unresolved_errors: List[str] = Field(default_factory=list)
    modified_files: List[str] = Field(default_factory=list)
    packages_tested: List[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Crew
# ---------------------------------------------------------------------------


@CrewBase
class TesterCrew:
    def __init__(
        self, correction_agent: Agent = None, base_path: str = "./sample-project"
    ):
        self.base_path = base_path
        self.file_reader = FileReadTool(directory=base_path)  # (11) scoped
        self.dir_reader = DirectoryReadTool(
            directory=base_path,
            blacklist=["**/node_modules/**", ".git/**", ".nx/**", ".pnpm/**"],
        )
        self.file_writer = FileWriterTool(directory=base_path)
        self.correction_agent = correction_agent

        self.mcp_sandbox = MCPServerStdio(
            command=os.getenv("SANDBOX_MCP_PATH"),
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
        self.rag_tool = mk_rag_tool(
            os.path.join(base_path, "reports", file)
            for file in ["requirements.md", "architecture.md"]
        )

    # ---- Guardrails -------------------------------------------------------

    def check_packages_manifest(self, result: TaskOutput) -> Tuple[bool, str]:  # (16)
        try:
            manifest = result.pydantic or PackagesManifest.model_validate_json(
                result.raw
            )
        except Exception as e:
            return False, f"Failed to parse PackagesManifest: {e}"

        missing = []
        for pkg in manifest.packages:
            full = os.path.join(self.base_path, pkg.path)
            if not os.path.isdir(full):
                missing.append(pkg.path)

        if missing:
            return (
                False,
                "Packages with paths that do not exist on disk: "
                + ", ".join(missing)
                + ". Re-scan the filesystem and correct the manifest.",
            )

        return True, manifest

    def check_all_tests_pass(self, result: TaskOutput) -> Tuple[bool, str]:  # (4)
        try:
            report = result.pydantic or TestExecutionReport.model_validate_json(
                result.raw
            )
        except Exception as e:
            return False, f"Error validating test fixing report: {e}"

        problems = []
        if not report.passed:
            problems.append("report.passed is false")
        if report.exit_code != 0:
            problems.append(f"exit_code={report.exit_code}")
        if report.num_failed != 0:
            problems.append(f"num_failed={report.num_failed}")
        if report.unresolved_errors:
            problems.append(f"{len(report.unresolved_errors)} unresolved errors")
        if report.num_total_tests == 0:
            problems.append("0 tests were executed (did tests get deleted?)")
        if not report.packages_tested:
            problems.append("no packages reported as tested")

        if problems:
            return False, "Tests are not green: " + "; ".join(problems)
        return True, report

    # ---- Agents -----------------------------------------------------------

    @agent
    def test_strategist(self) -> Agent:
        return Agent(
            config=self.agents_config["test_strategist"],
            tools=[self.file_reader, self.file_writer, self.dir_reader, self.rag_tool],
            llm=qwen38_27b,
            function_calling_llm=qwen3coder,  # (12)
            allow_delegation=False,
            mcps=[codegraph_mcp(self.base_path)],
            max_iter=80,  # (13)
            verbose=True,
        )

    @agent
    def test_generator(self) -> Agent:
        return Agent(
            config=self.agents_config["test_generator"],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            llm=qwen38_27b,
            function_calling_llm=qwen3coder,  # (12)
            allow_delegation=False,
            mcps=[tester, codegraph_mcp(self.base_path)],
            max_iter=150,  # (14)
            verbose=True,
        )

    @agent
    def test_runner(self) -> Agent:
        return Agent(
            config=self.agents_config["test_runner"],
            tools=[self.file_reader, self.file_writer],
            mcps=[self.mcp_sandbox, tester],
            llm=qwen38_27b,
            function_calling_llm=qwen3coder,  # (12)
            allow_delegation=False,
            max_iter=150,  # (13)
            verbose=True,
        )

    # ---- Tasks ------------------------------------------------------------

    @task
    def test_strategy_task(self) -> Task:
        return Task(
            config=self.tasks_config["test_strategy_task"],
            agent=self.test_strategist(),
            output_json=PackagesManifest,  # (1, 5, 16)
            guardrails=[valid_json_syntax, self.check_packages_manifest],
            guardrail_max_retries=5,
        )

    @task
    def test_generation_task(self) -> Task:
        return Task(
            config=self.tasks_config["test_generation_task"],
            agent=self.test_generator(),
            context=[self.test_strategy_task()],
            output_json=TestGenerationReport,  # (1)
            guardrails=[valid_json_syntax],
            guardrail_max_retries=5,
        )

    @task
    def test_execution_and_fixing_task(self) -> Task:
        return Task(
            config=self.tasks_config["test_execution_and_fixing_task"],
            agent=self.test_runner(),
            context=[self.test_generation_task()],
            output_json=TestExecutionReport,
            guardrails=[valid_json_syntax, self.check_all_tests_pass],
            guardrail_max_retries=5,
        )

    # ---- Crew -------------------------------------------------------------

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            verbose=True,
            function_calling_llm=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
            skills=(
                typescript_skills
                + unittest_skills
                + nodejs_skills
                + monorepo_skills  # (8)
            ),
            prompt_file=os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "..",
                "..",
                "custom_prompts",
                "git.json",
            ),
        )
