import os
from crewai import LLM, Agent, Crew, Task
from crewai.project import CrewBase, agent, crew, task
from crewai_tools import FileReadTool, FileWriterTool, DirectoryReadTool
from typing import List
from crewai.agents.agent_builder.base_agent import BaseAgent

from backend_crew.crews.guardrail import ensure_not_empty
from backend_crew.crews.schema import ArchitectureDesign
# from backend_crew.crews.memory import embedder


@CrewBase
class ArchitectCrew:
    """Architect crew: designs the system architecture."""

    agents: List[BaseAgent]
    tasks: List[Task]

    def __init__(self):
        # Initialize tools
        self.file_writer = FileWriterTool()
        self.file_reader = FileReadTool()
        self.dir_reader = DirectoryReadTool(
            directory="./sample-project")  # will be updated via inputs

        # LLM setup (customize as needed)
        self.llm = LLM(
            model=os.getenv("BASIC_CODING_OLLAMA_MODEL"),
            base_url="http://localhost:11434/v1",
            api_key="ollama"
        )

    @agent
    def architect(self) -> Agent:
        return Agent(
            config=self.agents_config['architect'],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            verbose=True,
            allow_delegation=True,
            llm=self.llm
        )

    @task
    def architecture_task(self) -> Task:
        return Task(config=self.tasks_config['architecture_task'], output_json=ArchitectureDesign, context=[], guardrails=[ensure_not_empty], guardrail_max_retries=3)

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=[self.architect()],
            tasks=[self.architecture_task()],
            verbose=True,
            function_calling_llm=LLM(
                model=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
                base_url="http://localhost:11434/v1",
                api_key="ollama"
            ),
            # memory=True,
            # embedder={"provider": "ollama", "config": {"model_name": "mxbai-embed-large:335m"}},
        )
