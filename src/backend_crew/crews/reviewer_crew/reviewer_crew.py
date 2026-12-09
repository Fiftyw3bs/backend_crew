import json
import os
from typing import List, Tuple

from crewai import LLM, Agent, Crew, Task, TaskOutput
from crewai.mcp import MCPServerStdio, create_static_tool_filter
from crewai.project import CrewBase, agent, crew, task
from crewai_tools import DirectoryReadTool, FileReadTool, FileWriterTool
from pydantic import BaseModel

from backend_crew.crews.guardrail import valid_json_syntax
from backend_crew.crews.llms import deepseek, qwen38_27b
from backend_crew.crews.mcp_servers import REVIEWER_TOOLS, openproject_mcp

# Output models (unchanged)

class EnvironmentSetupReport(BaseModel):
    container_id: str   # <-- add this
    services_checked: List[str]
    services_installed: List[str]
    services_already_present: List[str]
    config_updates: List[str]
    success: bool

class ApplicationRunReport(BaseModel):
    started_successfully: bool
    error_log: str
    port_listening: bool
    exit_code: int

class IssueFixingReport(BaseModel):
    fixed_errors: List[str]
    unresolved_errors: List[str]
    modified_files: List[str]
    sandbox_commands_executed: List[str] = []  # optional


@CrewBase
class ReviewerCrew:
    mcp_connect_timeout = 90
    def __init__(self, base_path: str):
        """
        Args:
            project_name: Name of the project (subdirectory inside sandbox)
            sandbox_workdir: Base directory inside sandbox (default /tmp)
        """
        self.llm = qwen38_27b
        self.file_reader = FileReadTool()
        self.file_writer = FileWriterTool()
        self.dir_reader = DirectoryReadTool(directory=base_path)

        # MCP sandbox server – provides all execution primitives
        self.mcp_sandbox = MCPServerStdio(
            command=os.getenv("SANDBOX_MCP_PATH"),  # update path
            args=[],
            tool_filter=create_static_tool_filter(
                allowed_tool_names=[
                    "sandbox_initialize",
                    "sandbox_exec",
                    "copy_project",
                    "write_file_sandbox",
                    "copy_file_from_sandbox",
                    "sandbox_stop",
                ]
            ),
            cache_tools_list=True,
        )

    # ------------------------------------------------------------------
    # Agents – all use the MCP sandbox; no local file tools
    # ------------------------------------------------------------------
    @agent
    def env_setup_agent(self) -> Agent:
        return Agent(
            config=self.agents_config['env_setup_agent'],
            mcps=[self.mcp_sandbox],   # only sandbox tools
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            llm=self.llm,
            allow_delegation=False,
            max_iter=30,
            verbose=True
        )

    @agent
    def app_runner_agent(self) -> Agent:
        return Agent(
            config=self.agents_config['app_runner_agent'],
            mcps=[self.mcp_sandbox],
            llm=self.llm,
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            allow_delegation=False,
            max_iter=20,
            verbose=True
        )

    @agent
    def issue_fixer_agent(self) -> Agent:
        return Agent(
            config=self.agents_config['issue_fixer_agent'],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            mcps=[self.mcp_sandbox, openproject_mcp(REVIEWER_TOOLS)],
            llm=self.llm,
            allow_delegation=False,
            max_iter=50,
            verbose=True
        )

    # ------------------------------------------------------------------
    # Tasks – each receives the sandbox project path as context
    # ------------------------------------------------------------------
    @task
    def environment_setup_task(self) -> Task:
        task_config = self.tasks_config['environment_setup_task']
        # Inject sandbox project path into the description
        return Task(
            config=task_config,
            agent=self.env_setup_agent(),
            output_json=EnvironmentSetupReport,
            guardrails=[valid_json_syntax],
            guardrail_max_retries=5
        )

    @task
    def application_run_task(self) -> Task:
        task_config = self.tasks_config['application_run_task']
        return Task(
            config=task_config,
            agent=self.app_runner_agent(),
            output_json=ApplicationRunReport,
            guardrails=[valid_json_syntax],
            guardrail_max_retries=5,
            context=[self.environment_setup_task()]
        )

    @task
    def issue_fixing_task(self) -> Task:
        def all_issues_resolved(result: TaskOutput) -> Tuple[bool, str]:
            try:
                report = result.pydantic if result.pydantic else IssueFixingReport.model_validate_json(result.raw)
                if len(report.unresolved_errors) > 0:
                    return False, f"Kindly resolve the unresolved issues: {report.unresolved_errors}"
            except Exception as e:
                return False, f"Validation error: {e}"
            return True, report

        task_config = self.tasks_config['issue_fixing_task']
        return Task(
            config=task_config,
            agent=self.issue_fixer_agent(),
            output_json=IssueFixingReport,
            guardrails=[all_issues_resolved],
            guardrail_max_retries=20,
            context=[self.application_run_task()]
        )

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            verbose=False,
            function_calling_llm=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
            # memory=True,
            # embedder={"provider": "ollama", "config": {"model_name": "mxbai-embed-large:335m"}},
        )
