#!/usr/bin/env python
import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, Literal

from crewai.flow import human_feedback
from crewai.flow.flow import Flow, listen, or_, start
from litellm.exceptions import APIError, InternalServerError
from pydantic import BaseModel, Field
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from backend_crew.crews.architect_crew.architect_crew import ArchitectCrew
from backend_crew.crews.developer_crew.developer_crew import DeveloperCrew
from backend_crew.crews.devops_crew.devops_crew import DevOpsCrew
from backend_crew.crews.engineering_manager.engineering_manager_crew import (
    EngineeringManagerCrew,
)
from backend_crew.crews.fixers.pipeline import run_pipeline
from backend_crew.crews.llms import qwen38_27b
from backend_crew.crews.mobile_developer_crew.mobile_developer_crew import (
    ReactNativeDeveloperCrew,
)
from backend_crew.crews.monitor_crew.monitor_crew import MonitorCrew
from backend_crew.crews.requirements_engineer.requirements_engineer_crew import (
    RequirementsEngineerCrew,
)
from backend_crew.crews.tester_crew.tester_crew import TesterCrew
from backend_crew.crews.ux_crew.ux_crew import UXCrew

_TRANSIENT = (InternalServerError, APIError)


class SoftwareDevState(BaseModel):
    project_name: str = ""
    requirements: str = ""
    base_path: str = ""

    architecture_output: Dict[str, Any] = Field(default_factory=dict)
    development_output: Dict[str, Any] = Field(default_factory=dict)
    frontend_development_output: Dict[str, Any] = Field(default_factory=dict)
    fixer_output: Dict[str, Any] = Field(default_factory=dict)
    deployment_output: Dict[str, Any] = Field(default_factory=dict)
    testing_output: Dict[str, Any] = Field(default_factory=dict)
    monitoring_output: Dict[str, Any] = Field(default_factory=dict)
    ux_output: Dict[str, Any] = Field(default_factory=dict)
    ticket_report: Dict[str, Any] = Field(default_factory=dict)
    prd: Dict[str, Any] = Field(default_factory=dict)  # validated PRD

    requirements_feedback: str = ""
    requirements_revision_count: int = 0

    # feedback channels — one per gate, so they can't overwrite each other
    architecture_feedback: str = ""
    development_feedback: str = ""

    revision_count: int = 0
    id: str = ""
    openproject_project_slug: str = ""

import sys
import termios


def long_input(prompt: str) -> str:
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    new = termios.tcgetattr(fd)
    new[3] &= ~termios.ICANON
    termios.tcsetattr(fd, termios.TCSADRAIN, new)
    try:
        return input(prompt)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)

class SoftwareDevelopmentFlow(Flow[SoftwareDevState]):
    """End-to-end SDLC Flow with two human gates and a review-driven loopback."""

    # ───────────────────────── Entry ─────────────────────────

    @start()
    def get_user_input(self):
        print("\n=== Software Development Flow ===\n")
        self.state.project_name = "banking"
        self.state.base_path = f"./projects/{self.state.project_name}"
        self.state.requirements = long_input("What would you like to have developed?: ")
        os.makedirs(self.state.base_path, exist_ok=True)

        # --- Git setup -------------------------------------------------------
        # mcp-server-git needs an ABSOLUTE path; env vars like ~ are NOT expanded
        repo_path = str(Path(self.state.base_path).resolve())

        if not (Path(repo_path) / ".git").exists():
            # -b main works on git >= 2.28; drop it on older git
            subprocess.run(
                ["git", "init", "-b", "main"],
                cwd=repo_path,
                check=True,
            )
            # Local identity so `git_commit` never fails on a fresh box/CI
            subprocess.run(
                ["git", "config", "user.email", "crew@example.com"],
                cwd=repo_path,
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "CrewAI Bot"],
                cwd=repo_path,
                check=True,
            )
            print(f"✔ Initialised empty Git repo in {repo_path}")
        else:
            print(f"✔ Git repo already exists at {repo_path}")

        # --- Codegraph setup -------------------------------------------------------
        if not (Path(repo_path) / ".codegraph").exists():
            # -b main works on git >= 2.28; drop it on older git
            subprocess.run(
                ["codegraph", "init", "--yes"],
                cwd=repo_path,
                check=True,
            )
            print(f"✔ Initialised empty Codegraph in {repo_path}")
        else:
            print(f"✔ Codegraph already exists at {repo_path}")

        print(f"\nProject directory: {self.state.base_path}\n")

    # # ───────────────────── Requirements ──────────────────────

    # @retry(
    #     stop=stop_after_attempt(3),
    #     wait=wait_exponential(multiplier=1, min=2, max=10),
    #     retry=retry_if_exception_type(_TRANSIENT),
    # )
    # @listen(get_user_input)
    # def run_requirements_task_initial(self):
    #     self._call_requirements_engineer(feedback="")

    # @retry(
    #     stop=stop_after_attempt(3),
    #     wait=wait_exponential(multiplier=1, min=2, max=10),
    #     retry=retry_if_exception_type(_TRANSIENT),
    # )
    # @listen("needs_requirements_revision")
    # def run_requirements_task_revision(self):
    #     self.state.project_name = "sample-project"
    #     self.state.base_path = f"./{self.state.project_name}"
    #     last = getattr(self, "last_human_feedback", None)
    #     # Only consume feedback that was actually produced by the requirements gate.
    #     feedback = ""
    #     if last and last.outcome == "needs_requirements_revision":
    #         feedback = (last.feedback or "").strip()

    #     self.state.requirements_revision_count += 1
    #     if self.state.requirements_revision_count > 3:
    #         raise RuntimeError(
    #             f"PRD rejected {self.state.requirements_revision_count} times. "
    #             "Manual intervention required — the request may be underspecified."
    #         )
    #     self._call_requirements_engineer(feedback=feedback)

    # def _call_requirements_engineer(self, feedback: str):
    #     req = self.state.requirements
    #     if feedback:
    #         req += f"\n\nReviewer feedback on the previous PRD:\n{feedback}"

    #     result = (
    #         RequirementsEngineerCrew(base_path=self.state.base_path)
    #         .crew()
    #         .kickoff(
    #             # inputs={"project_name": self.state.project_name, "requirements": req}
    #             inputs={"base_path": self.state.base_path, "requirements": req}
    #         )
    #     )
    #     self.state.prd = json.loads(result.raw)

    # @listen(or_(run_requirements_task_initial, run_requirements_task_revision))
    # @human_feedback(
    #     message=(
    #         "Review the PRD. Reply exactly:\n"
    #         "  'approve'         — accept and move on\n"
    #         "  'revise: <text>'  — send back with the given changes\n"
    #     ),
    #     emit=["approved_requirements", "needs_requirements_revision"],
    #     default_outcome="approved_requirements",
    #     llm=qwen38_27b,
    # )
    # def review_requirements(self):
    #     return json.dumps(self.state.prd, indent=2)

    # ───────────────────── Architecture ──────────────────────

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type(_TRANSIENT),
    )
    @listen("get_user_input")
    # @listen("approved_requirements")
    def run_architecture_task_initial(self):
        """First architecture run, triggered by PRD approval. No feedback to consume."""
        self._call_architect(feedback="")

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type(_TRANSIENT),
    )
    @listen("needs_architecture_revision")
    def run_architecture_task_revision(self):
        """Architecture revision, triggered by review_architecture rejection."""
        last = getattr(self, "last_human_feedback", None)
        feedback = ""
        if last and last.outcome == "needs_architecture_revision":
            feedback = (last.feedback or "").strip()
        self._call_architect(feedback=feedback)

    def _call_architect(self, feedback: str):
        req = self.state.requirements
        if feedback:
            req += f"\n\nRevision feedback: {feedback}"
            self.state.revision_count += 1

        result = (
            ArchitectCrew(base_path=self.state.base_path)
            .crew()
            .kickoff(
                inputs={
                    "project_name": self.state.project_name,
                    "base_path": self.state.base_path,
                    "requirements": req,
                    "prd": self.state.prd,
                    "prd_path": f"{self.state.base_path}/reports/requirements.md",
                }
            )
        )
        self.state.architecture_output = json.loads(result.raw)

    @listen(or_(run_architecture_task_initial, run_architecture_task_revision))
    @human_feedback(
        message="Please review the architecture and provide feedback:",
        emit=["approved", "needs_architecture_revision"],
        default_outcome="approved",
        llm=qwen38_27b,
    )
    def review_architecture(self):
        return json.dumps(self.state.architecture_output, indent=2)

    # # ──────────────────────── UX ────────────────────────

    # @retry(
    #     stop=stop_after_attempt(3),
    #     wait=wait_exponential(multiplier=1, min=2, max=10),
    #     retry=retry_if_exception_type(_TRANSIENT),
    # )
    # @listen("approved")
    # def run_ux_task(self):
    #     print("Running ui/ux task...")
    #     result = (
    #         UXCrew(base_path=self.state.base_path)
    #         .crew()
    #         .kickoff(
    #             inputs={
    #                 "project_name": self.state.project_name,
    #                 "base_path": self.state.base_path,
    #                 "requirements": self.state.requirements,
    #                 "architecture": self.state.architecture_output,
    #                 "development": self.state.development_output,
    #             }
    #         )
    #     )
    #     self.state.ux_output = json.loads(result.raw)

    # # ──────────────────────── Engineering Manager ────────────────────
    # @retry(
    #     stop=stop_after_attempt(3),
    #     wait=wait_exponential(multiplier=1, min=2, max=10),
    #     retry=retry_if_exception_type(_TRANSIENT),
    # )
    # @listen("get_user_input")
    # def run_engineering_manager_task(self):
    #     result = (
    #         EngineeringManagerCrew(base_path=self.state.base_path)
    #         .crew()
    #         .kickoff(
    #             inputs={
    #                 "project_name": self.state.project_name,
    #                 "base_path": self.state.base_path,
    #                 "requirements": self.state.requirements,
    #                 "architecture": self.state.architecture_output,
    #                 "openproject_project_slug": "tourism-marketplace",  # self.state.openproject_project_slug,
    #             }
    #         )
    #     )
    #     self.state.ticket_report = json.loads(result.raw)

    # # ──────────────────────── Development ────────────────────

    # @retry(
    #     stop=stop_after_attempt(3),
    #     wait=wait_exponential(multiplier=1, min=2, max=10),
    #     retry=retry_if_exception_type(_TRANSIENT),
    # )
    # @listen(or_("run_engineering_manager_task", "needs_development_revision"))
    # def run_backend_development_task(self):
    #     print("Running development task...")
    #     result = (
    #         DeveloperCrew(base_path=self.state.base_path)
    #         .crew()
    #         .kickoff(
    #             inputs={
    #                 "project_name": self.state.project_name,
    #                 "base_path": self.state.base_path,
    #                 "requirements": self.state.requirements,
    #                 "architecture": self.state.architecture_output,
    #                 "feedback": self.state.development_feedback,
    #                 "tickets": self.state.ticket_report["created"]
    #                 + self.state.ticket_report["skipped_existing"],
    #             }
    #         )
    #     )
    #     self.state.development_output = json.loads(result.raw)

    # @listen(run_backend_development_task)
    # @human_feedback(
    #     message="Please review the implementation and provide feedback:",
    #     emit=["approved_backend_development", "needs_development_revision"],
    #     default_outcome="approved_backend_development",
    #     llm=qwen38_27b,
    # )
    # def review_development(self):
    #     return json.dumps(self.state.development_output, indent=2)

    # # ──────────────────────── Mobile ─────────────────────

    # @retry(
    #     stop=stop_after_attempt(3),
    #     wait=wait_exponential(multiplier=1, min=2, max=10),
    #     retry=retry_if_exception_type(_TRANSIENT),
    # )
    # @listen("approved_backend_development")
    # def run_mobile_development_task(self):
    #     print("Running mobile development task...")
    #     result = (
    #         ReactNativeDeveloperCrew(base_path=self.state.base_path)
    #         .crew()
    #         .kickoff(
    #             inputs={
    #                 "project_name": self.state.project_name,
    #                 "base_path": self.state.base_path,
    #                 # "architecture": self.state.architecture_output,
    #                 # "development": self.state.development_output,
    #                 "tickets": [], # self.state.ticket_report["created"],
    #             }
    #         )
    #     )
    #     self.state.monitoring_output = json.loads(result.raw)

    # # ──────────────────────── Monitoring ─────────────────────

    # @retry(
    #     stop=stop_after_attempt(3),
    #     wait=wait_exponential(multiplier=1, min=2, max=10),
    #     retry=retry_if_exception_type(_TRANSIENT),
    # )
    # @listen("run_mobile_development_task")
    # def run_monitoring_task(self):
    #     print("Running monitoring task...")
    #     result = (
    #         MonitorCrew(base_path=self.state.base_path)
    #         .crew()
    #         .kickoff(
    #             inputs={
    #                 "project_name": self.state.project_name,
    #                 "base_path": self.state.base_path,
    #                 # "architecture": self.state.architecture_output,
    #                 # "development": self.state.development_output,
    #             }
    #         )
    #     )
    #     self.state.monitoring_output = json.loads(result.raw)

    # # ──────────────────────── Fixer ────────────────

    # @listen("get_user_input")
    # def run_fixer_task(self):
    #     results = run_pipeline(self.state.base_path)
    #     self.state.fixer_output = json.loads(results.raw)

    # # ──────────────────────── Testing ────────────────────────

    # @retry(
    #     stop=stop_after_attempt(3),
    #     wait=wait_exponential(multiplier=1, min=2, max=10),
    #     retry=retry_if_exception_type(_TRANSIENT),
    # )
    # @listen("run_fixer_task")
    # def run_testing_task(self):
    #     print("Running test generation task...")
    #     result = (
    #         TesterCrew(base_path=self.state.base_path)
    #         .crew()
    #         .kickoff(
    #             inputs={
    #                 "project_name": self.state.project_name,
    #                 "base_path": self.state.base_path,
    #                 # "requirements": self.state.requirements,
    #                 # "architecture": self.state.architecture_output,
    #                 # "development": self.state.development_output,
    #                 # "monitoring": self.state.monitoring_output,
    #                 # "fixer": self.state.fixer_output,
    #             }
    #         )
    #     )
    #     self.state.testing_output = json.loads(result.raw)

    # # ──────────────── Deployment Gate (mandatory) ─────────────

    # @listen("proceed_to_deployment")
    # @human_feedback(
    #     message="Deployment is irreversible. Approve?",
    #     emit=["approved_deploy", "rejected_deploy"],
    #     default_outcome="rejected_deploy",
    #     llm=qwen38_27b,
    # )
    # def confirm_deployment(self):
    #     return json.dumps(self.state.fixer_output, indent=2)

    # @listen("rejected_deploy")
    # def on_deployment_rejected(self):
    #     print("Deployment rejected by human. Halting flow.")
    #     return self.state

    # @retry(
    #     stop=stop_after_attempt(3),
    #     wait=wait_exponential(multiplier=1, min=2, max=10),
    #     retry=retry_if_exception_type(_TRANSIENT),
    # )
    # @listen("run_testing_task")
    # def run_deployment_task(self):
    #     print("Running deployment task...")
    #     self.state.project_name = "sample-project"
    #     self.state.base_path = f"./{self.state.project_name}"
    #     result = (
    #         DevOpsCrew(base_path=self.state.base_path)
    #         .crew()
    #         .kickoff(
    #             inputs={
    #                 "project_name": self.state.project_name,
    #                 "base_path": self.state.base_path,
    #                 "requirements": self.state.requirements,
    #                 "architecture": self.state.architecture_output,
    #                 "development": self.state.development_output,
    #                 "monitoring": self.state.monitoring_output,
    #                 "artifacts_dir": os.path.join(self.state.base_path, ".artifacts"),
    #                 "CRANE_ARCH": "arm64",
    #             }
    #         )
    #     )
    #     self.state.deployment_output = json.loads(result.raw)

    # ──────────────────────── Persistence ────────────────────

    def save_dict_to_file(
        self, fmt: Literal["json", "pickle", "yaml"] = "json"
    ) -> None:
        path = (
            Path(self.state.base_path)
            / f"state_output.{fmt if fmt != 'pickle' else 'pkl'}"
        )
        data = self.state.model_dump(mode="json")
        if fmt == "json":
            path.write_text(
                json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        elif fmt == "pickle":
            import pickle

            with open(path, "wb") as f:
                pickle.dump(data, f)
        elif fmt == "yaml":
            import yaml

            path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


def kickoff():
    flow = SoftwareDevelopmentFlow()
    try:
        flow.kickoff()
    finally:
        flow.save_dict_to_file()
    print("\n=== Flow Complete ===")
    print(f"Project directory: {flow.state.base_path}/")


if __name__ == "__main__":
    kickoff()
