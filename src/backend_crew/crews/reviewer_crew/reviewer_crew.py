from crewai import LLM, Agent, Task, Crew
from typing import List

from backend_crew.crews.guardrail import ensure_not_empty

import os
from typing import List, Tuple

from crewai import LLM, Agent, Crew, Task, TaskOutput
from crewai.mcp import MCPServerStdio, create_static_tool_filter
from crewai.project import CrewBase, agent, task, crew
from crewai_tools import DirectoryReadTool, FileReadTool, FileWriterTool
from pydantic import BaseModel

# --- Output models ---
class EnvironmentSetupReport(BaseModel):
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

@CrewBase
class ReviewerCrew:
    def __init__(self, base_path: str = "./sample-project", arch_doc_path: str = None):
        self.file_reader = FileReadTool()
        self.dir_reader = DirectoryReadTool(directory=base_path)
        self.file_writer = FileWriterTool(directory=base_path)
        self.arch_doc_path = arch_doc_path or os.path.join(base_path, "architecture.md")
        self.llm = LLM(
            model="deepseek/deepseek-coder",
            base_url="https://api.deepseek.com/v1",
            api_key=os.getenv("DEEPSEEK_API_KEY"),
            temperature=0.7,
            max_tokens=8192,
            timeout=600,
            max_retries=3,
            stream=False
        )

        # Reuse the same MCP sandbox server (adjust path to your binary)
        self.mcp_sandbox = MCPServerStdio(
            command="/Users/pfhem/Downloads/code-sandbox-mcp-darwin-arm64",  # update as needed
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

    # --- Agents ---
    @agent
    def env_setup_agent(self) -> Agent:
        return Agent(
            config=self.agents_config['env_setup_agent'],  # loaded from reviewer_agents.yaml
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            llm=self.llm,
            allow_delegation=False,
            max_iter=30
        )

    @agent
    def app_runner_agent(self) -> Agent:
        return Agent(
            config=self.agents_config['app_runner_agent'],
            tools=[self.file_reader, self.file_writer],
            mcps=[self.mcp_sandbox],
            llm=self.llm,
            allow_delegation=False,
            max_iter=20
        )

    @agent
    def issue_fixer_agent(self) -> Agent:
        return Agent(
            config=self.agents_config['issue_fixer_agent'],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            llm=self.llm,
            allow_delegation=False,
            max_iter=50
        )

    # --- Tasks ---
    @task
    def environment_setup_task(self) -> Task:
        task_config = self.tasks_config['environment_setup_task']
        # Inject architecture document path into description
        # task_config.description = task_config.description.format(
        #     project_name="{project_name}",  # will be formatted later
        #     arch_doc=self.arch_doc_path
        # )
        return Task(
            config=task_config,
            agent=self.env_setup_agent(),
            output_json=EnvironmentSetupReport,
            guardrails=[ensure_not_empty],
            guardrail_max_retries=20
        )

    @task
    def application_run_task(self) -> Task:
        task_config = self.tasks_config['application_run_task']
        return Task(
            config=task_config,
            agent=self.app_runner_agent(),
            output_json=ApplicationRunReport,
            guardrails=[ensure_not_empty],
            guardrail_max_retries=20,
            context=[self.environment_setup_task()]
        )

    @task
    def issue_fixing_task(self) -> Task:
        def all_issues_resolved(result: TaskOutput) -> Tuple[bool, str]:
            try:
                report = result.pydantic if result.pydantic else IssueFixingReport.model_validate_json(result.raw)
                if report.unresolved_errors:
                    return False, f"Unresolved issues: {report.unresolved_errors}"
                # Also verify that the app actually runs after fixes
                # (The task will re-run application_run_task internally)
            except Exception as e:
                return False, f"Validation error: {e}"
            return True, "All issues fixed, application runs correctly."

        task_config = self.tasks_config['issue_fixing_task']
        return Task(
            config=task_config,
            agent=self.issue_fixer_agent(),
            output_json=IssueFixingReport,
            guardrails=[all_issues_resolved, ensure_not_empty],
            guardrail_max_retries=100,
            context=[self.application_run_task()]
        )

    @task
    def final_verification_task(self) -> Task:
        """Re‑run the application after fixes to confirm stability."""
        task_config = self.tasks_config['application_run_task']
        return Task(
            config=task_config,
            agent=self.app_runner_agent(),
            output_json=ApplicationRunReport,
            guardrails=[ensure_not_empty],
            context=[self.issue_fixing_task()]
        )

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=self.agents,   # env_setup_agent, app_runner_agent, issue_fixer_agent
            tasks=self.tasks,     # environment_setup_task, application_run_task, issue_fixing_task, final_verification_task
            verbose=True,
            function_calling_llm=LLM(
                model=os.getenv("TOOL_CALLING_OLLAMA_MODEL", "llama3.2"),
                base_url="http://localhost:11434/v1",
                api_key="ollama"
            ),
            memory=True,
            embedder={"provider": "ollama", "config": {"model_name": "mxbai-embed-large:335m"}},
        )