import os
from typing import List

from crewai import LLM, Agent, Crew, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task
from crewai_tools import DirectoryReadTool, FileReadTool, FileWriterTool

from backend_crew.crews.guardrail import valid_json_syntax
from backend_crew.crews.llms import function_calling_llm, qwen38_27b


@CrewBase
class MonitorCrew:
    """Monitor crew: sets up observability."""

    agents: List[BaseAgent]
    tasks: List[Task]

    def __init__(self, base_path):
        self.file_reader = FileReadTool()
        self.file_writer = FileWriterTool()
        self.dir_reader = DirectoryReadTool(directory=base_path)

    @agent
    def monitor(self) -> Agent:
        return Agent(
            config=self.agents_config["monitor"],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            llm=qwen38_27b,
            max_iter=10,
            # verbose=True
        )

    @task
    def monitoring_task(self) -> Task:
        return Task(
            config=self.tasks_config["monitoring_task"],
            # guardrails=[valid_json_syntax],
            # guardrail_max_retries=3,
            context=[],
        )

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=[self.monitor()],
            tasks=[self.monitoring_task()],
            verbose=True,
            function_calling_llm=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
        )
