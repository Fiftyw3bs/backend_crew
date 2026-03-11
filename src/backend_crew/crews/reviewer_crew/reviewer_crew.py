from crewai import LLM, Agent, Task, Crew
from typing import List
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai_tools import DirectoryReadTool, FileReadTool, FileWriterTool

from backend_crew.crews.guardrail import ensure_not_empty
from backend_crew.crews.schema import CodeReview

class ReviewerCrew:
    agents: List[BaseAgent]
    tasks: List[Task]

    def __init__(self):
        # Initialize shared tools
        self.file_reader = FileReadTool()
        self.file_writer = FileWriterTool()
        self.dir_reader = DirectoryReadTool(
            directory="./taskmanager-backend")
        
    def agent(self):
        return Agent(
            config=self.agents_config['reviewer'],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            llm=self.llm,
            allow_delegation=True,
            verbose=True
        )

    def task(self):
        return Task(config=self.tasks_config['review_task'], output_json=CodeReview, guardrails=[ensure_not_empty], guardrail_max_retries=3, context=[])

    def crew(self):
        return Crew(
            agents=[self.agent()],
            tasks=[self.task()],
            function_calling_llm=LLM(
                model=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
                base_url="http://localhost:11434/v1",
                api_key="ollama"
            ),
            verbose=True
        )