import json
import os
from pathlib import Path
import re
from typing import Any, List, Tuple
from crewai import LLM, Agent, Crew, Task, TaskOutput
from crewai.mcp import MCPServerStdio
from crewai.project import CrewBase, agent, crew, task
from crewai_tools import FileReadTool, DirectoryReadTool, FileWriterTool
from crewai.agents.agent_builder.base_agent import BaseAgent

from backend_crew.crews.guardrail import ensure_not_empty
from backend_crew.crews.schema import DevelopmentImplementation
from backend_crew.tools.json_fencing_tool import FixJSONFencingTool
from crewai.mcp import MCPServerStdio, create_static_tool_filter
from pydantic import BaseModel

class LintingReport(BaseModel):
    passed: bool
    exit_code: int
    command: str = "npx tsc --project tsconfig.json --noEmit"
    errors: List[str]
    error_summary: str

class FixingLintingReport(BaseModel):
    fixed_errors: List[str]
    unresolved_errors: List[str]
    modified_files: List[str]

@CrewBase
class DeveloperCrew:
    """Developer crew: implements the backend based on architecture."""

    agents: List[BaseAgent]
    tasks: List[Task]

    def __init__(self, correction_agent: Agent = None, base_path: str = "./sample-project"):
        self.file_reader = FileReadTool()
        self.dir_reader = DirectoryReadTool(directory=base_path)
        self.file_writer = FileWriterTool(directory=base_path)
        self.llm = LLM(
            model="deepseek/deepseek-coder",
            base_url="https://api.deepseek.com/v1",
            api_key=os.getenv("DEEPSEEK_API_KEY"),
            temperature=0.7,
            timeout=100,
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
        def check_no_lint_errors(result: TaskOutput) -> Tuple[bool, str]:
            """
            Guardrail: Verify that the FixingLintingReport has no unresolved_errors.
            Returns (True, 'OK') if unresolved_errors is empty, else (False, error list).
            """
            try:
                # If the task uses output_json, result.pydantic will contain the model
                if result.pydantic:
                    report = result.pydantic
                else:
                    # Fallback: parse raw JSON string
                    report = FixingLintingReport.model_validate_json(result.raw)
                
                if len(report.unresolved_errors) > 0:
                    return False, f"Unresolved linting errors: {', '.join(report.unresolved_errors)}"
                else:
                    return True, "All linting errors resolved."
            except Exception as e:
                return False, f"Failed to parse FixingLintingReport: {e}"
        self.check_no_lint_errors = check_no_lint_errors

    # @agent
    # def developer(self) -> Agent:
    #     return Agent(config=self.agents_config['developer'],
    #                  tools=[
    #         self.file_reader,
    #         self.file_writer,
    #         self.dir_reader,
    #     ],
    #         # verbose=True,
    #         allow_delegation=False,
    #         llm=self.llm,
    #         max_retries=100,
    #         max_iter=100,
    #         # mcps=[self.mcp_deepseek]
    #     )

    @agent
    def lint_tester(self) -> Agent:
        return Agent(
            config=self.agents_config['lint_tester'],
            tools=[self.file_reader, self.file_writer],
            max_iter=30,
            allow_delegation=False,
            mcps=[self.mcp_sandbox],
            llm=self.llm,
            # verbose=True,
        )

    @agent
    def lint_fixer(self) -> Agent:
        return Agent(
            config=self.agents_config['lint_fixer'],
            tools=[
                self.file_reader,          # to read tsc-output.txt and source files
                self.file_writer,  # to fix files
                self.dir_reader # to explore structure if needed
            ],
            allow_delegation=False,
            llm=self.llm,               # reuse the same DeepSeek LLM
            max_retries=50,
            max_iter=50
        )

    # @task
    # def development_task(self) -> Task:
    #     task_config = self.tasks_config['development_task']
    #     return Task(config=task_config, output_json=DevelopmentImplementation
    #                 , agent=self.developer()
    #                 , guardrails=[ensure_not_empty]
    #                 , guardrail_max_retries=50
    #                 , async_execution=True
    #             , context=[])

    @task
    def lint_testing_task(self) -> Task:
        # Enhance description to encourage using the debugger during test creation/validation
        task_config = self.tasks_config['lint_testing_task']
        return Task(config=task_config, output_json=LintingReport, guardrails=[ensure_not_empty], guardrail_max_retries=50, context=[])

    @task
    def lint_fixing_task(self) -> Task:
        task_config = self.tasks_config['lint_fixing_task']
        return Task(
            config=task_config,
            agent=self.lint_fixer(),
            context=[self.lint_testing_task()],   # runs after development_task
            output_json=FixingLintingReport,                    # or define a Pydantic model if you prefer
            guardrails=[ensure_not_empty, self.check_no_lint_errors],
            guardrail_max_retries=100
        )

    @task
    def lint_final_testing_task(self) -> Task:
        # Enhance description to encourage using the debugger during test creation/validation
        task_config = self.tasks_config['lint_testing_task']
        return Task(config=task_config, output_json=LintingReport, guardrails=[ensure_not_empty], guardrail_max_retries=50, context=[self.lint_fixing_task()])  # runs after lint_fixing_task

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            verbose=True,
            function_calling_llm=LLM(
                model=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
                base_url="http://localhost:11434/v1",
                api_key="ollama"
            ),
            # planning=True,
            # planning_llm=self.llm,
            memory=True,
            embedder={"provider": "ollama", "config": {"model_name": "mxbai-embed-large:335m"}},
        )
