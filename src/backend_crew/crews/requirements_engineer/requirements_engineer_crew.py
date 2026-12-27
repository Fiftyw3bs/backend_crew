
import os
from typing import List, Tuple

from crewai import Agent, Crew, Task, TaskOutput
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task
from crewai_fs_plus import DirectoryReadTool
from crewai_tools import FileReadTool, FileWriterTool

from backend_crew.crews.guardrail import valid_json_syntax
from backend_crew.crews.llms import qwen38_27b
from backend_crew.crews.schema import ProductRequirementsDocument
from backend_crew.mcps.git import requirements
from backend_crew.tools.rag import cbn_rag_tool


@CrewBase
class RequirementsEngineerCrew:
    agents: List[BaseAgent]
    tasks: List[Task]

    def __init__(self, base_path: str = "./sample-project"):
        self.base_path = base_path
        self.file_reader = FileReadTool(base_path=base_path)
        self.dir_reader = DirectoryReadTool(directory=base_path, blacklist=["**/node_modules/**", ".git/**", ".nx/**", ".pnpm/**"])
        self.file_writer = FileWriterTool(base_path=base_path)

    @agent
    def requirements_engineer(self) -> Agent:
        return Agent(
            config=self.agents_config["requirements_engineer"],
            tools=[self.file_reader, self.dir_reader, self.file_writer, cbn_rag_tool],
            allow_delegation=False,
            llm=qwen38_27b,          # strongest reasoning model for elicitation
            max_iter=30,
            mcps=[requirements],
            respect_context_window=True,  # key: automatic context overflow handling
            verbose=True,
        )

    @task
    def requirements_task(self) -> Task:
        def open_questions_are_empty_or_flagged(result: TaskOutput) -> Tuple[bool, str]:
            prd = (
                result.pydantic
                if result.pydantic
                else ProductRequirementsDocument.model_validate_json(result.raw)
            )
            # Open questions are allowed — the HITL gate will surface them.
            # But a PRD with zero requirements is not a PRD.
            if not prd.requirements:
                return False, "PRD has no requirements."
            if not prd.out_of_scope:
                return False, "PRD has no out-of-scope items. At least one is required."
            return True, prd

        return Task(
            config=self.tasks_config["requirements_task"],
            agent=self.requirements_engineer(),
            output_json=ProductRequirementsDocument,
            guardrails=[valid_json_syntax, open_questions_are_empty_or_flagged],
            guardrail_max_retries=5,
        )

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            verbose=True,
            prompt_file=os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "..",
                "..",
                "custom_prompts",
                "git.json",
            ),
        )