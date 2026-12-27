
import os
from typing import List, Tuple

from crewai import Agent, Crew, Task, TaskOutput
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task
from crewai_tools import FileReadTool, FileWriterTool
from pydantic import BaseModel, Field

from backend_crew.crews.guardrail import valid_json_syntax
from backend_crew.crews.llms import qwen38_27b
from backend_crew.crews.mcp_servers import EM_TOOLS, openproject_mcp
from backend_crew.skills.brainstorming import brainstorming_skills
from backend_crew.tools.rag import mk_rag_tool


class TicketCreationReport(BaseModel):
    created: List[dict] = Field(default_factory=list)
    skipped_existing: List[dict] = Field(default_factory=list)
    failed: List[dict] = Field(default_factory=list)
    req_ids: List[str]

@CrewBase
class EngineeringManagerCrew:
    agents: List[BaseAgent]
    tasks: List[Task]

    def __init__(self, base_path: str = "./sample-project"):
        self.base_path = base_path
        self.openproject = openproject_mcp(EM_TOOLS)
        self.file_reader = FileReadTool(
            directory=base_path,
            description="Read the content of a file, e.g., architecture.md",
        )
        self.file_writer = FileWriterTool(
            directory=base_path,
            description="Write or overwrite a file with given content",
        )
        self.rag_tool = mk_rag_tool(
            os.path.join(base_path, "reports", file)
            for file in ["requirements.md", "architecture.md"]
        )

    @agent
    def engineering_manager(self) -> Agent:
        return Agent(
            config=self.agents_config["engineering_manager"],
            mcps=[self.openproject],
            tools=[self.file_reader, self.file_writer, self.rag_tool],
            allow_delegation=False,
            llm=qwen38_27b,
            max_iter=20,
            verbose=True,
            skills=brainstorming_skills,
        )

    @task
    def create_tickets_task(self) -> Task:
        def no_silent_failures(result: TaskOutput) -> Tuple[bool, str]:
            report = (
                result.pydantic
                if result.pydantic
                else TicketCreationReport.model_validate_json(result.raw)
            )
            if not report.failed:
                return True, report

            # Deterministic environment failures should abort, not retry.
            deterministic = [
                f for f in report.failed
                if f.get("subject") in {"project_not_found", "auth_error"}
            ]
            if deterministic:
                raise RuntimeError(
                    "OpenProject integration misconfigured — not retryable:\n"
                    + "\n".join(f.get("error", "") for f in deterministic)
                )

            return False, f"Ticket creation failures: {report.failed}"

        return Task(
            config=self.tasks_config["create_tickets_task"],
            agent=self.engineering_manager(),
            output_json=TicketCreationReport,
            guardrails=[valid_json_syntax, no_silent_failures],
            guardrail_max_retries=5,
        )

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            verbose=True,
        )