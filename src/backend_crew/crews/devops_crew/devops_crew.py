import os
from typing import List
from crewai import LLM, Agent, Crew, Task
from crewai.project import CrewBase, agent, crew, task
from crewai_tools import FileReadTool, FileWriterTool, DirectoryReadTool
from crewai.agents.agent_builder.base_agent import BaseAgent

from backend_crew.crews.guardrail import ensure_not_empty
from backend_crew.crews.schema import DeploymentConfig

@CrewBase
class DevOpsCrew:
    """DevOps crew: prepares deployment artifacts."""

    agents: List[BaseAgent]
    tasks: List[Task]
    
    def __init__(self, base_path):
        self.file_reader = FileReadTool()
        self.file_writer = FileWriterTool()
        self.dir_reader = DirectoryReadTool(directory=base_path)
        self.llm = LLM(
            model="deepseek/deepseek-coder",
            base_url="https://api.deepseek.com/v1",
            api_key=os.getenv("DEEPSEEK_API_KEY"),
            temperature=0.7
        )

    @agent
    def devops(self) -> Agent:
        return Agent(
            config=self.agents_config['devops'],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            llm=self.llm,
            max_iter=100,
            # verbose=True
        )

    @task
    def deployment_task(self) -> Task:
        return Task(config=self.tasks_config['deployment_task'], output_json=DeploymentConfig, guardrails=[ensure_not_empty], guardrail_max_retries=3, context=[])

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=[self.devops()],
            tasks=[self.deployment_task()],
            verbose=True,
            function_calling_llm=LLM(
                model=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
                base_url="http://localhost:11434/v1",
                api_key="ollama"
            ),
        )