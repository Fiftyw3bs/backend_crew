import os
from typing import List
from crewai import LLM, Agent, Crew, Task
from crewai.project import CrewBase, agent, crew, task
from crewai_tools import FileReadTool, FileWriterTool, DirectoryReadTool
from crewai.agents.agent_builder.base_agent import BaseAgent

from backend_crew.crews.guardrail import ensure_not_empty

@CrewBase
class MonitorCrew:
    """Monitor crew: sets up observability."""

    agents: List[BaseAgent]
    tasks: List[Task]

    def __init__(self):
        self.file_reader = FileReadTool()
        self.file_writer = FileWriterTool()
        self.dir_reader = DirectoryReadTool(directory="./sample-project")
        self.llm = LLM(
            model=os.getenv("BASIC_CODING_OLLAMA_MODEL"),
            base_url="http://localhost:11434/v1",
            api_key="ollama"
        )

    @agent
    def monitor(self) -> Agent:
        return Agent(
            config=self.agents_config['monitor'],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            llm=self.llm,
            verbose=True
        )

    @task
    def monitoring_task(self) -> Task:
        return Task(config=self.tasks_config['monitoring_task'], guardrails=[ensure_not_empty], guardrail_max_retries=3, context=[])

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=[self.monitor()],
            tasks=[self.monitoring_task()],
            verbose=True,
            function_calling_llm=LLM(
                model=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
                base_url="http://localhost:11434/v1",
                api_key="ollama"
            ),
        )