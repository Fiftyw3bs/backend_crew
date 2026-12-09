import json
import os
import re
from pathlib import Path
from sys import implementation
from typing import Any, List, Tuple

from crewai import LLM, Agent, Crew, Task, TaskOutput
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.mcp import MCPServerStdio, create_static_tool_filter
from crewai.project import CrewBase, agent, crew, task
from crewai.skills.loader import activate_skill, discover_skills
from backend_crew.skills.monorepo import monorepo_skills
from crewai_tools import DirectoryReadTool, FileReadTool, FileWriterTool
from pydantic import BaseModel

from backend_crew.crews.guardrail import valid_json_syntax
from backend_crew.crews.llms import (
    deepseek,
    deepseekv4flash,
    function_calling_llm,
    qwen38_27b,
)
from backend_crew.crews.mcp_servers import DEVELOPER_TOOLS, openproject_mcp
from backend_crew.crews.schema import DevelopmentImplementation
from backend_crew.mcps.git import developer
from backend_crew.skills.linting import linting_skills
from backend_crew.skills.nestjs import activated_nestjs_skills
from backend_crew.skills.typescript import typescript_skills
from backend_crew.tools.json_fencing_tool import FixJSONFencingTool
from backend_crew.tools.rag import rag_tool


class PackageFixReport(BaseModel):
    passed: bool
    modules_resolved: List[dict]  # list of {module, version, source}
    modified_files: List[str]
    iterations: int
    commit_id: str

class TsconfigFixReport(BaseModel):
    passed: bool
    language_errors_fixed: List[str]
    remaining_module_errors: List[str]
    modified_files: List[str]
    iterations: int
    implementation: DevelopmentImplementation
    linting: PackageFixReport

@CrewBase
class DeveloperCrew:
    """Developer crew: implements the backend based on architecture."""

    agents: List[BaseAgent]
    tasks: List[Task]
    # mcp_connect_timeout = 90

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    def __init__(
        self, correction_agent: Agent = None, base_path: str = "./sample-project"
    ):
        self.file_reader = FileReadTool(
            directory=base_path,
            description="Read the content of a file, e.g., architecture.md",
        )
        self.dir_reader = DirectoryReadTool(directory=base_path)
        self.file_writer = FileWriterTool(
            directory=base_path,
            description="Write or overwrite a file with given content",
        )
        self.correction_agent = correction_agent
        self.base_path = base_path

        # MCP sandbox server (adjust path to your binary)
        self.mcp_sandbox = MCPServerStdio(
            command=os.getenv("SANDBOX_MCP_PATH"),  # update!
            args=[],
            tool_filter=create_static_tool_filter(
                allowed_tool_names=[
                    "sandbox_initialize",
                    "sandbox_exec",
                    "copy_file",
                    "copy_project",
                    "write_file_sandbox",
                    "copy_file_from_sandbox",
                ]
            ),
            cache_tools_list=True,
        )

        def check_tsconfig_lint_errors(result: TaskOutput) -> Tuple[bool, str]:
            """
            Guardrail: Verify that the TsconfigFixReport has no unresolved_errors.
            Returns (True, 'OK') if unresolved_errors is empty, else (False, error list).
            """
            try:
                if result.pydantic:
                    report = result.pydantic
                else:
                    report = TsconfigFixReport.model_validate_json(result.raw)
                if not report.passed:
                    return (
                        False,
                        f"Kindly resolve the unresolved linting errors: {', '.join(report.remaining_module_errors)}",
                    )
                return True, report
            except Exception as e:
                return False, f"Failed to parse TsconfigFixReport: {e}"

        self.check_tsconfig_lint_errors = check_tsconfig_lint_errors

        def check_package_lint_errors(result: TaskOutput) -> Tuple[bool, str]:
            """
            Guardrail: Verify that the PackageFixReport has no unresolved_errors.
            Returns (True, 'OK') if unresolved_errors is empty, else (False, error list).
            """
            try:
                if result.pydantic:
                    report = result.pydantic
                else:
                    report = PackageFixReport.model_validate_json(result.raw)
                if not report.passed:
                    return False, f"Kindly resolve the unresolved errors (Execute )"
                return True, report
            except Exception as e:
                return False, f"Failed to parse PackageFixReport: {e}"

        self.check_package_lint_errors = check_package_lint_errors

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
    def package_fixer(self) -> Agent:
        return Agent(
            config=self.agents_config["package_fixer"],
            tools=[
                self.file_reader,
                self.file_writer,
                self.dir_reader,
            ],  # , self.rag_tool],
            mcps=[self.mcp_sandbox, developer],
            allow_delegation=False,
            llm=qwen38_27b,
            max_iter=200,
            verbose=True,
        )

    @agent
    def tsconfig_fixer(self) -> Agent:
        return Agent(
            config=self.agents_config["tsconfig_fixer"],
            tools=[
                self.file_reader,
                self.file_writer,
                self.dir_reader,
            ],  # , self.rag_tool],
            mcps=[self.mcp_sandbox, developer],
            allow_delegation=False,
            llm=qwen38_27b,
            max_iter=200,
            verbose=True,
            function_calling_llm=function_calling_llm,
        )

    @task
    def development_task(self) -> Task:
        task_config = self.tasks_config["development_task"]
        return Task(
            config=task_config,
            output_json=DevelopmentImplementation,
            agent=self.developer(),
            guardrails=[valid_json_syntax],
            guardrail_max_retries=5,
            async_execution=False,
            context=[],
        )

    @task
    def package_lint_fix_task(self) -> Task:
        task_config = self.tasks_config["package_lint_fix_task"]
        return Task(
            context=[self.development_task()],  # runs after tsconfig task
            config=task_config,
            agent=self.package_fixer(),
            output_json=PackageFixReport,
            guardrails=[valid_json_syntax, self.check_package_lint_errors],
            guardrail_max_retries=30,
        )

    @task
    def tsconfig_lint_fix_task(self) -> Task:
        task_config = self.tasks_config["tsconfig_lint_fix_task"]
        return Task(
            context=[self.package_lint_fix_task()],  # runs after tsconfig task
            config=task_config,
            agent=self.tsconfig_fixer(),
            output_json=TsconfigFixReport,
            guardrails=[valid_json_syntax, self.check_tsconfig_lint_errors],
            guardrail_max_retries=100,
        )

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            function_calling_llm=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
            verbose=True,
            skills=typescript_skills + linting_skills + activated_nestjs_skills + monorepo_skills,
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
