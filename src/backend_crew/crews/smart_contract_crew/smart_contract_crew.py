
import os
import shlex
import subprocess
from typing import List

from crewai import Agent, Crew, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task
from crewai.tools import BaseTool
from crewai_tools import DirectoryReadTool, FileReadTool
from pydantic import BaseModel, Field

from backend_crew.crews.guardrail import valid_json_syntax
from backend_crew.crews.llms import qwen38_27b
from backend_crew.skills.brainstorming import brainstorming_skills
from backend_crew.skills.cardano import cardano_skills


class AikenCLITool(BaseTool):
    name: str = "aiken_cli"
    description: str = (
        "Run an Aiken CLI command in the contract project directory. "
        "Allowed subcommands: build, check, test, fmt, docs, address. "
        "Input: the subcommand plus optional args, e.g. 'build' or "
        "'test -- --match foo'."
    )
    project_dir: str = "."

    def _run(self, command: str) -> str:
        allowed = {"build", "check", "test", "fmt", "docs", "address"}
        parts = shlex.split(command.strip())
        if not parts or parts[0] not in allowed:
            return f"Refused: only {sorted(allowed)} are allowed."
        if not os.path.isdir(self.project_dir):
            return (
                f"Error: contract directory '{self.project_dir}' does not "
                "exist yet. Create the project files (aiken.toml, lib/, "
                "validators/) first."
            )
        try:
            proc = subprocess.run(
                ["aiken", *parts],
                capture_output=True,
                text=True,
                cwd=self.project_dir,
                timeout=300,
            )
        except FileNotFoundError:
            return "Error: 'aiken' CLI not found on PATH. Install Aiken first."
        except subprocess.TimeoutExpired:
            return f"Error: 'aiken {command}' timed out after 300s."
        return (
            f"$ aiken {command}\n"
            f"exit_code={proc.returncode}\n"
            f"--- stdout ---\n{proc.stdout}\n"
            f"--- stderr ---\n{proc.stderr}"
        )


class ScopedFileWriterTool(BaseTool):
    name: str = "file_writer"
    description: str = (
        "Write UTF-8 text to a file inside the project directory. "
        "Input: a JSON object with 'path' (relative to project root) and "
        "'content' (full file content). Parent directories are created."
    )
    base_dir: str = "."

    def _run(self, path: str, content: str) -> str:
        root = os.path.abspath(self.base_dir)
        full = os.path.abspath(os.path.join(root, path))
        if not (full == root or full.startswith(root + os.sep)):
            return f"Refused: path '{path}' escapes project directory."
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(content)
        return f"Wrote {len(content)} chars to {path}."


class ContractFinding(BaseModel):
    severity: str = Field(description="Critical | High | Medium | Low | Info")
    title: str
    file: str = ""
    lines: str = ""
    description: str = ""
    fix: str = ""


class ContractReport(BaseModel):
    project_path: str
    validators: List[dict] = Field(default_factory=list)
    tests_total: int = 0
    tests_passed: int = 0
    tests_failed: int = 0
    build_succeeded: bool = False
    audit_findings: List[ContractFinding] = Field(default_factory=list)
    artifacts: List[str] = Field(default_factory=list)
    summary: str = ""


@CrewBase
class AikenContractCrew:
    agents: List[BaseAgent]
    tasks: List[Task]

    def __init__(self, base_path: str = "./sample-project"):
        self.base_path = base_path
        self.contract_path = os.path.join(base_path, "contract")
        self.file_reader = FileReadTool(directory=base_path)
        self.dir_reader = DirectoryReadTool(directory=base_path)
        self.file_writer = ScopedFileWriterTool(base_dir=base_path)
        self.aiken = AikenCLITool(project_dir=self.contract_path)

    @agent
    def aiken_developer(self) -> Agent:
        return Agent(
            config=self.agents_config["aiken_developer"],
            tools=[
                self.file_reader,
                self.file_writer,
                self.dir_reader,
                self.aiken,
            ],
            allow_delegation=False,
            llm=qwen38_27b,
            max_iter=30,
            verbose=True,
            skills=brainstorming_skills + cardano_skills,
        )

    @agent
    def aiken_auditor(self) -> Agent:
        return Agent(
            config=self.agents_config["aiken_auditor"],
            tools=[
                self.file_reader,
                self.file_writer,
                self.dir_reader,
                self.aiken,
            ],
            allow_delegation=False,
            llm=qwen38_27b,
            max_iter=20,
            verbose=True,
            skills=cardano_skills,
        )

    @task
    def design_contract_task(self) -> Task:
        return Task(
            config=self.tasks_config["design_contract_task"],
            agent=self.aiken_developer(),
        )

    @task
    def implement_contract_task(self) -> Task:
        return Task(
            config=self.tasks_config["implement_contract_task"],
            agent=self.aiken_developer(),
            context=[self.design_contract_task()],
        )

    @task
    def audit_contract_task(self) -> Task:
        return Task(
            config=self.tasks_config["audit_contract_task"],
            agent=self.aiken_auditor(),
            context=[self.implement_contract_task()],
            output_json=ContractReport,
            guardrails=[valid_json_syntax],
            guardrail_max_retries=3,
        )

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            verbose=True,
        )