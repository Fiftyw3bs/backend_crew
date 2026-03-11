import json
import os
from pathlib import Path
import re
from typing import Any, List, Tuple
from crewai import LLM, Agent, Crew, Task, TaskOutput
from crewai.mcp import MCPServerStdio
from crewai.project import CrewBase, agent, crew, task
from crewai_tools import FileReadTool, DirectoryReadTool, FileWriterTool
from crewai.agents.agent_builder.base_agent import BaseAgent

from backend_crew.crews.guardrail import ensure_not_empty
from backend_crew.crews.schema import DevelopmentImplementation
# from backend_crew.tools.file_writer_tool import FileWriteTool
from backend_crew.tools.json_fencing_tool import FixJSONFencingTool
# from backend_crew.crews.memory import embedder

# def FileNotFoundFixer(path: str):
#     return Agent(
#         role="File Not Found Fixer",
#         llm=LLM(
#             model=os.getenv("BASIC_CODING_OLLAMA_MODEL"),
#             base_url="http://localhost:11434/v1",
#             api_key="ollama",
#         ),
#         goal="Ensure all files referenced in the development output exist on disk.",
#         backstory="Expert in verifying and fixing missing file issues in development outputs.",
#         tools=[FileWriteTool(), DirectoryReadTool(path)],
#         verbose=False
#     )
    
def JsonFixerAgent():
    return Agent(
        role="JSON Formatting Specialist",
        llm=LLM(
            model="qwen3-coder-next:q4_K_M",
            base_url="http://localhost:11434/v1",
            api_key="ollama",
        ),
        goal="Ensure all JSON outputs are properly formatted and fix any fencing issues.",
        backstory="Expert in parsing and repairing JSON structures, especially when they contain markdown code fences or malformed syntax.",
        tools=[FixJSONFencingTool()],
        verbose=False
    )

@CrewBase
class DeveloperCrew:
    """Developer crew: implements the backend based on architecture."""

    agents: List[BaseAgent]
    tasks: List[Task]

    def __init__(self, correction_agent: Agent = None, base_path: str = "./sample-project"):
        self.file_reader = FileReadTool()
        self.dir_reader = DirectoryReadTool(directory=base_path)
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
        self.correction_agent = correction_agent
        self.file_writer = FileWriterTool(directory=base_path)


        def check_files_exist(result: TaskOutput) -> Tuple[bool, List[str]]:
            """
            Verify that every file listed in the DevelopmentImplementation exists on disk.

            Args:
                implementation: The DevelopmentImplementation object containing services.
                base_path: The root directory where files should be located.

            Returns:
                A tuple (all_exist, missing_files):
                    all_exist: True if all files exist, False otherwise.
                    missing_files: List of relative file paths that are missing.
            """
            missing = []
            implementation = DevelopmentImplementation.model_validate_json(result.raw)
            base = Path(base_path).resolve()

            for service in implementation.services:
                for file_obj in service.files:                     # file_obj is a ServiceFile
                    full_path = base / file_obj.path               # use .path attribute
                    if not full_path.exists():
                        missing.append(str(file_obj.path))         # also use .path here

            all_exist = len(missing) == 0
            return all_exist, f"Missing files. Please create them: {', '.join(missing)}"
        self.check_files_exist = check_files_exist

    @agent
    def developer(self) -> Agent:
        return Agent(config=self.agents_config['developer'],
                     tools=[
            self.file_reader,
            self.file_writer,
            self.dir_reader,
        ],
            verbose=True,
            allow_delegation=False,
            llm=self.llm,
            max_retries=100,
            mcps=[self.mcp_deepseek]
        )

    @agent
    def file_not_found_fixer(self) -> Agent:
        return Agent(config=self.agents_config['file_not_found_fixer'],
                     tools=[
            self.file_writer, self.dir_reader
        ],
            allow_delegation=True,
            llm=self.llm,
            verbose=True,
            max_retries=100
        )

    @task
    def development_task(self) -> Task:
        task_config = self.tasks_config['development_task']
        return Task(config=task_config, output_json=DevelopmentImplementation
                    , agent=self.developer()
                    , guardrails=[ensure_not_empty]
                    , guardrail_max_retries=3
                , context=[])

    @task
    def file_not_found_fixing_task(self) -> Task:
        task_config = self.tasks_config['file_not_found_fixing_task']
        return Task(config=task_config, output_json=DevelopmentImplementation
                    , agent=self.file_not_found_fixer()
                    , guardrails=[self.check_files_exist, ensure_not_empty]
                    , guardrail_max_retries=10
                , context=[self.development_task()])

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=[self.developer(), self.file_not_found_fixer()],
            tasks=[self.development_task(), self.file_not_found_fixing_task()],
            verbose=True,
            function_calling_llm=LLM(
                model=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
                base_url="http://localhost:11434/v1",
                api_key="ollama"
            ),
            # planning=True,
            # planning_llm=self.llm,
            # memory=True,
            # embedder={"provider": "ollama", "config": {"model_name": "mxbai-embed-large:335m"}},
        )
