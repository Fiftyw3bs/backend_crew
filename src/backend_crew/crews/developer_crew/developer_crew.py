"""Backend (NestJS) developer crew — implementation only.

The post-implementation pipeline (lint → tsconfig → package → build → verify)
lives in `FixerCrew`.
"""

import os
from typing import List

from crewai import Agent, Crew, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task
from backend_crew.mcps.codegraph import codegraph_mcp
from crewai_fs_plus import DirectoryReadTool
from crewai_tools import FileReadTool, FileWriterTool

from backend_crew.crews.guardrail import valid_json_syntax
from backend_crew.crews.llms import qwen38_27b
from backend_crew.crews.mcp_servers import DEVELOPER_TOOLS, openproject_mcp
from backend_crew.crews.schema import DevelopmentImplementation, FrontendImplementation
from backend_crew.mcps.git import developer
from backend_crew.skills.linting import linting_skills
from backend_crew.skills.monorepo import monorepo_skills
from backend_crew.skills.nestjs import activated_nestjs_skills
from backend_crew.skills.typescript import typescript_skills
from backend_crew.tools.rag import mk_rag_tool


@CrewBase
class DeveloperCrew:
    """Developer crew: implements the backend based on architecture."""

    agents: List[BaseAgent]
    tasks: List[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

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
            blacklist=["**/node_modules/**", ".git/**", ".nx/**", ".pnpm/**"],
        )
        self.file_writer = FileWriterTool(
            directory=base_path,
            description="Write or overwrite a file with given content",
        )
        self.correction_agent = correction_agent
        self.base_path = base_path
        self.rag_tool = mk_rag_tool(
            os.path.join(base_path, "reports", file)
            for file in ["requirements.md", "architecture.md"]
        )

    @agent
    def backend_developer(self) -> Agent:
        return Agent(
            config=self.agents_config["backend_developer"],
            tools=[self.file_reader, self.file_writer, self.dir_reader, self.rag_tool],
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

    @agent
    def frontend_developer(self) -> Agent:
        return Agent(
            config=self.agents_config["frontend_developer"],
            tools=[self.file_reader, self.file_writer, self.dir_reader, self.rag_tool],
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

    @task
    def backend_development_task(self) -> Task:
        return Task(
            config=self.tasks_config["backend_development_task"],
            agent=self.backend_developer(),
            output_json=DevelopmentImplementation,
            guardrails=[valid_json_syntax],
            guardrail_max_retries=5,
        )

    @task
    def frontend_development_task(self) -> Task:
        return Task(
            config=self.tasks_config["frontend_development_task"],
            agent=self.frontend_developer(),
            output_json=FrontendImplementation,
            guardrails=[valid_json_syntax],
            guardrail_max_retries=5,
        )

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            verbose=True,
            skills=(
                typescript_skills
                + linting_skills
                + activated_nestjs_skills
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
