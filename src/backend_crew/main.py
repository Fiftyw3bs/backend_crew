#!/usr/bin/env python
import json
import os
from pathlib import Path
import re
from typing import Dict, Any
from litellm.exceptions import InternalServerError
from pydantic import BaseModel, Field
from crewai.flow.flow import Flow, listen, start
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from backend_crew.crews.architect_crew.architect_crew import ArchitectCrew
from backend_crew.crews.developer_crew.developer_crew import DeveloperCrew, FixingLintingReport
from backend_crew.crews.devops_crew.devops_crew import DevOpsCrew
from backend_crew.crews.monitor_crew.monitor_crew import MonitorCrew
from backend_crew.crews.reviewer_crew.reviewer_crew import ReviewerCrew
from backend_crew.crews.tester_crew.tester_crew import TesterCrew

class SoftwareDevState(BaseModel):
    project_name: str = ""
    requirements: str = ""
    architecture_output: Dict[str, Any] = Field(default_factory=dict)
    development_output: Dict[str, Any] = Field(default_factory=dict)
    test_exec_output: Dict[str, Any] = Field(default_factory=dict)
    deployment_output: Dict[str, Any] = Field(default_factory=dict)
    monitoring_output: Dict[str, Any] = Field(default_factory=dict)
    review_output: Dict[str, Any] = Field(default_factory=dict)
    linting_output: Dict[str, Any] = Field(default_factory=dict)


class SoftwareDevelopmentFlow(Flow[SoftwareDevState]):
    """Flow for end-to-end software development using multiple specialized agents."""

    @start()
    def get_user_input(self):
        """Get project name and requirements from the user."""
        print("\n=== Software Development Flow ===\n")
        # For testing, you can hardcode or use input()
        self.state.project_name = "sample-project"
        self.state.requirements = "I need an \"hello application\" application"

        # Create project directory
        os.makedirs(self.state.project_name, exist_ok=True)
        self.base_path = f"./{self.state.project_name}"
        print(f"\nProject directory: {self.state.project_name}/\n")
        return self.state

    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type(InternalServerError))
    @listen(get_user_input)
    def run_architecture_task(self, state):
        """Run the architecture design task."""
        print("Running architecture task...")
        inputs = {
            "project_name": self.state.project_name,
            "requirements": self.state.requirements
        }
        result = ArchitectCrew(base_path=self.base_path).crew().kickoff(inputs=inputs)
        # Parse JSON output from the agent
        self.state.architecture_output = json.loads(result.raw)
        print("Architecture task completed.")
        return self.state

    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type(InternalServerError))
    @listen(run_architecture_task)
    def run_development_task(self, state):
        """Run the development (implementation) task."""
        print("Running development task...")
        inputs = {
            "project_name": self.state.project_name,
            "requirements": self.state.requirements,
            "architecture": self.state.architecture_output
        }
        result = DeveloperCrew(base_path=self.base_path).crew().kickoff(inputs=inputs)
        self.state.development_output = json.loads(result.raw)
        if not len(self.state.development_output.get("unresolved_errors")) != 0:
            raise ValueError("Development task resulted in unresolved errors. Please check the output and fix before proceeding.")
        print("Development task completed.")
        return self.state
    
    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type(InternalServerError))
    @listen(run_development_task)
    def run_testing_task(self, state):
        """Run the test generation task (tester1)."""
        print("Running test generation task...")
        inputs = {
            "project_name": self.state.project_name,
            "requirements": self.state.requirements,
            "architecture": self.state.architecture_output,
            "development": self.state.development_output
        }
        result = TesterCrew(base_path=self.base_path).crew().kickoff(inputs=inputs)
        self.state.test_exec_output = json.loads(result.raw)
        print("Test generation completed.")
        return self.state

    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type(InternalServerError))
    @listen(run_testing_task)
    def run_deployment_task(self, state):
        """Run the deployment preparation task."""
        print("Running deployment task...")
        inputs = {
            "project_name": self.state.project_name,
            "requirements": self.state.requirements,
            "architecture": self.state.architecture_output,
            "development": self.state.development_output
        }
        result = DevOpsCrew(base_path=self.base_path).crew().kickoff(inputs=inputs)
        self.state.deployment_output = json.loads(result.raw)
        print("Deployment task completed.")
        return self.state

    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type(InternalServerError))
    @listen(run_deployment_task)
    def run_monitoring_task(self, state):
        """Run the monitoring setup task."""
        print("Running monitoring task...")
        inputs = {
            "project_name": self.state.project_name,
            "requirements": self.state.requirements,
            "architecture": self.state.architecture_output,
            "development": self.state.development_output
        }
        result = MonitorCrew(base_path=self.base_path).crew().kickoff(inputs=inputs)
        self.state.monitoring_output = json.loads(result.raw)
        print("Monitoring task completed.")
        return self.state

    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type(InternalServerError))
    @listen(run_monitoring_task)
    def run_review_task(self, state):
        """Run the final review task."""
        print("Running review task...")
        inputs = {
            "project_name": self.state.project_name,
            "architecture": self.state.architecture_output,
            "development": self.state.development_output,
            "test_exec": self.state.test_exec_output,
            "deployment": self.state.deployment_output,
            "monitoring": self.state.monitoring_output
        }
        result = ReviewerCrew(base_path=self.base_path).crew().kickoff(inputs=inputs)
        self.state.review_output = json.loads(result.raw)
        print("Review task completed.")

        # Display review summary
        status = self.state.review_output.get("approval_status", "unknown")
        print(f"\nReview status: {status}")
        if status != "approved":
            print("Changes are requested. Review the output and rerun if needed.")

        return self.state

def kickoff():
    """Run the software development flow."""
    try:
        flow = SoftwareDevelopmentFlow()
        flow.kickoff()
        print("\n=== Flow Complete ===")
        print(f"Project directory: ./{flow.state.project_name}/")
        print("See task outputs above (e.g. linting_output in state when wired).")
    except Exception as e:
        print(f"Flow execution failed: {e}")


def plot():
    """Generate a visualization of the flow."""
    flow = SoftwareDevelopmentFlow()
    flow.plot("software_dev_flow")
    print("Flow visualization saved to software_dev_flow.html")


if __name__ == "__main__":
    kickoff()
