import os
from crewai import LLM, Agent, Crew, Task
from crewai.mcp import MCPServerStdio
from crewai.project import CrewBase, agent, crew, task
from crewai_tools import FileReadTool, FileWriterTool, DirectoryReadTool
from typing import List
from crewai.agents.agent_builder.base_agent import BaseAgent

from backend_crew.crews.guardrail import ensure_not_empty
from backend_crew.crews.schema import TestImplementation

@CrewBase
class Tester1Crew:
    """Tester1 crew: generates test suites."""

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
        self.mcp_deepseek = MCPServerStdio(
            command="npx",  # update!
            args=["-y", "deepseek-mcp-server"],
            env={"DEEPSEEK_API_KEY": os.getenv("DEEPSEEK_API_KEY")},
            cache_tools_list=True,
        )

    @agent
    def tester1(self) -> Agent:
        return Agent(
            config=self.agents_config['tester1'],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            llm=self.llm,
            max_iter=30,
            verbose=True,
        )

    @task
    def test_generation_task(self) -> Task:
        # Enhance description to encourage using the debugger during test creation/validation
        task_config = self.tasks_config['test_generation_task']
        return Task(config=task_config, output_json=TestImplementation, guardrails=[ensure_not_empty], guardrail_max_retries=3, context=[])

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=[self.tester1()],
            tasks=[self.test_generation_task()],
            verbose=True,
            function_calling_llm=LLM(
                model=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
                base_url="http://localhost:11434/v1",
                api_key="ollama"
            ),
        )