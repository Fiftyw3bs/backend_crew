import os
from crewai import LLM, Agent, Crew, Task
from crewai.mcp import MCPServerStdio, create_static_tool_filter
from crewai.project import CrewBase, agent, crew, task
from crewai_tools import FileReadTool, FileWriterTool, DirectoryReadTool
from typing import List
from crewai.agents.agent_builder.base_agent import BaseAgent

from backend_crew.crews.guardrail import ensure_not_empty
from backend_crew.crews.schema import TestReport

@CrewBase
class Tester2Crew:
    """Tester2 crew: executes tests inside a sandbox."""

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

        # MCP sandbox server (adjust path to your binary)
        self.mcp_sandbox = MCPServerStdio(
            command="/Users/pfhem/Downloads/code-sandbox-mcp-darwin-arm64",  # update!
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

    @agent
    def tester2(self) -> Agent:
        return Agent(
            config=self.agents_config['tester2'],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            max_iter=3,
            allow_delegation=False,
            mcps=[self.mcp_sandbox],
            llm=self.llm,
            verbose=True,
        )

    @task
    def test_execution_task(self) -> Task:
        # Enhance description to encourage using the debugger during test creation/validation
        task_config = self.tasks_config['test_execution_task']
        return Task(config=task_config, output_json=TestReport, guardrails=[ensure_not_empty], guardrail_max_retries=3, context=[])

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=[self.tester2()],
            tasks=[self.test_execution_task()],
            verbose=True,
            function_calling_llm=LLM(
                model=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
                base_url="http://localhost:11434/v1",
                api_key="ollama"
            ),
        )