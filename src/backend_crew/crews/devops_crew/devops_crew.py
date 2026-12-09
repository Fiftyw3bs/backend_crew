import json
import os
from pathlib import Path
from typing import List, Tuple

from crewai import LLM, Agent, Crew, Task, TaskOutput
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.mcp import MCPServerStdio, create_static_tool_filter
from crewai.project import CrewBase, agent, crew, task
from backend_crew.skills.docker import docker_skills
from backend_crew.skills.k8s import k8s_skills
from crewai_tools import (
    DirectoryReadTool,
    FileReadTool,
    FileWriterTool,
    MCPServerAdapter,
)
from mcp import StdioServerParameters
from pydantic import BaseModel

# Assuming these are available from your backend_crew (or you can define them locally)
from backend_crew.crews.guardrail import valid_json_syntax
from backend_crew.crews.llms import deepseek, qwen38_27b


# ============================================================================
# Pydantic models for task outputs
# ============================================================================
class ArtifactGenerationReport(BaseModel):
    generated_files: List[str]
    errors: List[str]


class BuildReport(BaseModel):
    image_name: str
    tag: str
    success: bool
    log: str


class DeploymentReport(BaseModel):
    success: bool
    deployed_resources: List[str]
    errors: List[str]


# ============================================================================
# DevOps Crew
# ============================================================================
@CrewBase
class DevOpsCrew:
    """DevOps crew: generates artifacts from architecture, builds Docker images, deploys to K8s."""

    agents: List[BaseAgent]
    tasks: List[Task]

    k8s_server_params = StdioServerParameters(
        command="/Users/pfhem/Downloads/k8s-mcp-server/k8s-mcp-server",
        args=["--mode", "stdio"],
        env={"UV_PYTHON": "3.12", **os.environ},
    )

    docker_server_params = StdioServerParameters(
        command="uvx",
        args=["mcp-server-docker"],
        env={"UV_PYTHON": "3.12", **os.environ},

    )
    mcp_server_params = [k8s_server_params, docker_server_params]

    def __init__(self, base_path: str = "./sample-project"):


        self.base_path = base_path
        self.file_reader = FileReadTool()
        self.dir_reader = DirectoryReadTool(directory=base_path)
        self.file_writer = FileWriterTool(directory=base_path)
        self._k8s_config_path = os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "k8s_config.toml",
            )

        # MCP server for Kubernetes
        # self.mcp_k8s = MCPServerStdio(
        #     command="npx",
        #     args=[
        #         "-y",
        #         "kubernetes-mcp-server@latest",
        #         "--config",
        #         self._k8s_config_path,   # your temporary TOML with validation_enabled = true
        #     ],
        #     tool_filter=create_static_tool_filter(
        #         allowed_tool_names=[
        #             "resources_list",
        #             "resources_get",
        #             "resources_create_or_update",
        #             "resources_delete",
        #             "pods_list",
        #             "pods_log",
        #         ]
        #     ),
        #     cache_tools_list=True,
        # )

        # MCP server for Docker
        self.mcp_docker = MCPServerStdio(
            command="uvx",
            args=["mcp-server-docker"],
            cache_tools_list=True,
            tool_filter=create_static_tool_filter(
                allowed_tool_names=[
                    "list_containers",
                    "create_container",
                    "run_container",
                    "recreate_container",
                    "start_container",
                    "fetch_container_logs",
                    "stop_container",
                    "remove_container",
                    "list_images",
                    "pull_image",
                    # "push_image",
                    "build_image",
                    "remove_image",
                    "list_networks",
                    "create_network",
                    "remove_network",
                    "list_volumes",
                    "create_volume",
                    "remove_volume"
                ]
            ),
        )

    # ------------------------------------------------------------------------
    # Agents
    # ------------------------------------------------------------------------
    @agent
    def devops_engineer(self) -> Agent:
        """Primary DevOps engineer – generates artifacts, then orchestrates build & deploy."""
        # with MCPServerAdapter(self._mcp_server_params, connect_timeout=120) as k8s_mcp_tools:
        #     with MCPServerAdapter(self.docker_server_params, connect_timeout=120) as docker_mcp_tools:
        return Agent(
            config=self.agents_config['devops_engineer'],
            tools=[self.file_reader, self.file_writer, self.dir_reader], # + self.get_mcp_tools(),
            # has access to both, but mainly for orchestration
            mcps=[self.mcp_k8s, self.mcp_docker],
            allow_delegation=False,
            skills=k8s_skills,
            llm=qwen38_27b,
            max_iter=50,
            verbose=True,
        )

    @agent
    def docker_builder(self) -> Agent:
        """Specialist for building Docker images."""
        # with MCPServerAdapter(self.docker_server_params, connect_timeout=120) as docker_mcp_tools:
        return Agent(
            config=self.agents_config['docker_builder'],
            tools=[self.file_reader, self.file_writer, self.dir_reader], # docker_mcp_tools],
            mcps=[self.mcp_docker],
            allow_delegation=False,
            skills=docker_skills,
            llm=qwen38_27b,
            max_iter=30,
            verbose=True,
        )

    @agent
    def k8s_operator(self) -> Agent:
        """Specialist for deploying to Kubernetes."""
        # with MCPServerAdapter(self.k8s_server_params, connect_timeout=120) as k8s_mcp_tools:
        return Agent(
            config=self.agents_config['k8s_operator'],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            mcps=[self.mcp_k8s],
            allow_delegation=False,
            llm=qwen38_27b,
            skills=k8s_skills,
            max_iter=30,
            verbose=True,
        )

    # ------------------------------------------------------------------------
    # Tasks
    # ------------------------------------------------------------------------
    # @task
    # def generate_artifacts_task(self) -> Task:
    #     """Generate Dockerfile and K8s manifests from architecture.md."""
    #     return Task(
    #         config=self.tasks_config['generate_artifacts_task'],
    #         agent=self.devops_engineer(),
    #         output_json=ArtifactGenerationReport,
    #         guardrails=[valid_json_syntax],
    #         guardrail_max_retries=20,
    #         async_execution=False,
    #     )

    # @task
    # def build_images_task(self) -> Task:
    #     """Build Docker image using the generated Dockerfile."""
    #     return Task(
    #         config=self.tasks_config['build_images_task'],
    #         agent=self.docker_builder(),
    #         output_json=BuildReport,
    #         guardrails=[valid_json_syntax],
    #         guardrail_max_retries=5,
    #         # must run after artifacts exist
    #         context=[self.generate_artifacts_task()],
    #         async_execution=False,
    #     )

    # @task
    # def deploy_to_k8s_task(self) -> Task:
    #     """Deploy to Kubernetes using generated manifests."""
    #     return Task(
    #         config=self.tasks_config['deploy_to_k8s_task'],
    #         agent=self.k8s_operator(),
    #         output_json=DeploymentReport,
    #         guardrails=[valid_json_syntax],
    #         guardrail_max_retries=5,
    #         # needs manifests, not necessarily build
    #         # context=[self.generate_artifacts_task(), self.generate_artifacts_task()],
    #         async_execution=False,
    #     )

    # @task
    # def pipeline_summary_task(self) -> Task:
    #     return Task(
    #         config=self.tasks_config["pipeline_summary_task"],   # new entry
    #         agent=self.devops_engineer(),
    #         output_json=DeploymentReport,
    #         guardrails=[valid_json_syntax],
    #         context=[
    #             self.generate_artifacts_task(),
    #             self.build_images_task(),
    #             self.deploy_to_k8s_task(),
    #         ],
    #         async_execution=False,
    #     )

    # ------------------------------------------------------------------------
    # Crew assembly
    # ------------------------------------------------------------------------
    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            verbose=True,
            function_calling_llm=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
        )
