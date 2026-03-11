import os
from typing import List, Optional
from crewai_tools import DirectoryReadTool, FileReadTool, FileWriterTool
from pydantic import BaseModel
from crewai import LLM, Agent, Crew, Task
from crewai.mcp import MCPServerStdio, create_static_tool_filter
from crewai.project import CrewBase, agent, crew, task
from crewai.agents.agent_builder.base_agent import BaseAgent

from backend_crew.crews.guardrail import ensure_not_empty
from backend_crew.crews.linter_crew.cached_anthropic_llm import CachedAnthropicLLM
from backend_crew.tools.linter import LintTool

# Output model for the analysis task
class AnalysisReport(BaseModel):
    file: str
    error: str
    suggestion: str

# Output model for the analysis task
class AnalysisReports(BaseModel):
    success: bool
    reports: List[AnalysisReport]

# Output model for the analysis task
class LintFixerReports(BaseModel):
    success: bool
    fix_files: List[str]
    remaining_issues: int

@CrewBase
class TypescriptAnalyzerCrew:
    """Crew for analyzing TypeScript code using an MCP-based ESLint/TypeScript server."""

    agents: List[BaseAgent]
    tasks: List[Task]

    def __init__(self, project_root: Optional[str] = None, guideline_path: str = './guideline.md', mcp_server: Optional[MCPServerStdio] = None):
        self.dir_reader = DirectoryReadTool(directory=project_root)
        self.file_reader = FileReadTool()
        self.file_writer = FileWriterTool(directory=project_root)
        self.project_root = project_root or os.getcwd()
        self.llm = LLM(
            model="qwen3-coder-next:q4_K_M", # "qwen3-coder:30b",
            base_url="http://localhost:11434/v1",
            api_key="ollama"
        )
        # Use provided server or create a new one
        # self.mcp_ts_analyzer = mcp_server or MCPServerStdio(
        #     command="node",
        #     args=["/Users/pfhem/Documents/projects/shipshift/misc/lsp-mcp-server/dist/index.js"],
        #     env={"LSP_LOG_LEVEL": "info"},
        #     cache_tools_list=True,
        # )
        self.lint_tool = LintTool()

        # system_prompt = self.agents_config['typescript_analyzer'].get(
        #     'role',
        #     'You are an expert TypeScript code analyzer.'
        # )

        # Create the cached Anthropic LLM
        self.cached_llm = CachedAnthropicLLM(
            api_key=os.environ["ANTHROPIC_API_KEY"],
            model="claude-haiku-4-5-20251001",  # Use a model that supports caching
            system_prompt="'You are an expert TypeScript code analyzer.'",
            max_tokens=4096,
        )
        
    @agent
    def typescript_analyzer(self) -> Agent:
        return Agent(
            config=self.agents_config['typescript_analyzer'],
            # tools=[self.dir_reader],
            # mcps=[self.mcp_ts_analyzer],
            # llm=self.llm,
            llm=self.cached_llm,
            verbose=True,
            allow_delegation=False,
        )
        
    @agent
    def typescript_fixer(self) -> Agent:
        return Agent(
            config=self.agents_config['typescript_fixer'],
            tools=[self.file_reader, self.file_writer],
            # mcps=[self.mcp_ts_analyzer],
            # llm=self.llm,
            llm=self.llm,
            verbose=True,
            allow_delegation=False,
        )

    @task
    def analyze_typescript_task(self) -> Task:
        task_config = self.tasks_config['analyze_typescript_task']
        return Task(
            config=task_config,
            output_json=AnalysisReports,
            guardrails=[ensure_not_empty],
            guardrail_max_retries=3,
            tools=[self.lint_tool, self.dir_reader],
            context=[],
            # async_execution=True
        )
        
    @task
    def fix_typescript_task(self) -> Task:
        task_config = self.tasks_config['fix_typescript_task']
        return Task(
            config=task_config,
            agent=self.typescript_fixer(),
            output_json=LintFixerReports,
            guardrails=[ensure_not_empty],
            guardrail_max_retries=3,
            context=[self.analyze_typescript_task()],
            # async_execution=True
        )

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=[self.typescript_analyzer(), self.typescript_fixer()],
            tasks=[self.analyze_typescript_task(), self.fix_typescript_task()],
            verbose=True,
            function_calling_llm=LLM(
                model=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
                base_url="http://localhost:11434/v1",
                api_key="ollama"
            ),
        )