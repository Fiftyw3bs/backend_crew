import os
from typing import List

from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task
from crewai_fs_plus import DirectoryReadTool
from crewai_tools import FileReadTool, FileWriterTool

from backend_crew.crews.guardrail import (
    valid_handoff_completeness,
    valid_json_syntax,
)
from backend_crew.crews.llms import deepseekv4flash, qwen38_27b
from backend_crew.crews.schema import UXDesignOutput
from backend_crew.skills.accessibility import accessibility_skills
from backend_crew.skills.design_system import design_system_skills
from backend_crew.skills.mobile import mobile_platform_skills
from backend_crew.skills.ux import ux_research_skills
from backend_crew.tools.rag import rag_tool


@CrewBase
class UXCrew:
    """UX crew: turns backend architecture into a frontend handoff package."""

    agents: List[BaseAgent]
    tasks: List[Task]

    def __init__(self, base_path: str):
        self.file_writer = FileWriterTool()
        self.file_reader = FileReadTool()
        self.dir_reader = DirectoryReadTool(
            directory=base_path,
            blacklist=["**/node_modules/**", ".git/**", ".nx/**", ".pnpm/**", "*.ts"],
        )
        self.llm = qwen38_27b

    # ---------- agents ----------

    @agent
    def ux_lead(self) -> Agent:
        return Agent(
            config=self.agents_config["ux_lead"],
            tools=[self.file_reader, self.file_writer, self.dir_reader, rag_tool],
            verbose=True,
            allow_delegation=False,
            max_iter=100,
            llm=self.llm,
            skills=ux_research_skills + mobile_platform_skills,
        )

    @agent
    def design_system_engineer(self) -> Agent:
        return Agent(
            config=self.agents_config["design_system_engineer"],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            verbose=True,
            allow_delegation=False,
            max_iter=100,
            llm=deepseekv4flash,
            skills=design_system_skills + mobile_platform_skills,
        )

    @agent
    def design_qa(self) -> Agent:
        return Agent(
            config=self.agents_config["design_qa"],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            verbose=True,
            allow_delegation=False,
            max_iter=80,
            llm=self.llm,
            skills=accessibility_skills,
        )

    # ---------- tasks ----------
    # Sequential process: output of task N is automatically available
    # to task N+1. We deliberately omit explicit `context=` to avoid
    # creating duplicate Task instances; cross-file dependencies are
    # resolved by reading artifacts from disk.

    # @task
    # def ux_foundation_task(self) -> Task:
    #     return Task(
    #         config=self.tasks_config["ux_foundation_task"],
    #         agent=self.ux_lead(),
    #     )

    # @task
    # def design_system_task(self) -> Task:
    #     return Task(
    #         config=self.tasks_config["design_system_task"],
    #         agent=self.design_system_engineer(),
    #     )

    # @task
    # def screen_specs_task(self) -> Task:
    #     return Task(
    #         config=self.tasks_config["screen_specs_task"],
    #         agent=self.ux_lead(),
    #     )

    @task
    def handoff_qa_task(self) -> Task:
        return Task(
            config=self.tasks_config["handoff_qa_task"],
            agent=self.design_qa(),
            output_json=UXDesignOutput,
            guardrails=[valid_handoff_completeness, valid_json_syntax],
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
            memory=True,
            embedder={
                "provider": "ollama",
                "config": {"model_name": "mxbai-embed-large:335m"},
            },
        )
