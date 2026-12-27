import os
from typing import List

from crewai import LLM, Agent, Crew, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task
from crewai_fs_plus import DirectoryReadTool
from crewai_tools import FileReadTool, FileWriterTool

from backend_crew.crews.guardrail import valid_architecture, valid_json_syntax
from backend_crew.crews.llms import deepseek, qwen38_27b
from backend_crew.crews.schema import ArchitectureDesign
from backend_crew.mcps.git import architect
from backend_crew.skills.brainstorming import brainstorming_skills
from backend_crew.skills.nestjs import activated_nestjs_skills
from backend_crew.skills.nodejs import nodejs_skills
from backend_crew.tools.rag import rag_tool

# from backend_crew.crews.memory import embedder


@CrewBase
class ArchitectCrew:
    """Architect crew: designs the system architecture."""

    agents: List[BaseAgent]
    tasks: List[Task]

    def __init__(self, base_path: str):
        # Initialize tools
        self.file_writer = FileWriterTool()
        self.file_reader = FileReadTool()
        self.dir_reader = DirectoryReadTool(
            directory=base_path,
            blacklist=["**/node_modules/**", ".git/**", ".nx/**", ".pnpm/**"],
        )  # will be updated via inputs

        # LLM setup (customize as needed)
        self.llm = qwen38_27b

    @agent
    def architect(self) -> Agent:
        return Agent(
            config=self.agents_config["architect"],
            tools=[self.file_reader, self.file_writer, self.dir_reader],  # , rag_tool],
            verbose=True,
            allow_delegation=False,
            mcps=[architect],
            max_iter=100,
            llm=self.llm,
            skills=brainstorming_skills + nodejs_skills + activated_nestjs_skills,
        )

    @task
    def architecture_task(self) -> Task:
        return Task(
            config=self.tasks_config["architecture_task"],
            agent=self.architect(),
            output_json=ArchitectureDesign,  # this already enforces the schema
            guardrails=[valid_json_syntax],  # ← delete: redundant + wrong
            guardrail_max_retries=0,
        )

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=[self.architect()],
            tasks=[self.architecture_task()],
            verbose=True,
            function_calling_llm=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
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
