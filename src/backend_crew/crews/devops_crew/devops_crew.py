
import json
import os
import subprocess
from pathlib import Path
from typing import List, Tuple

from crewai import Agent, Crew, Task, TaskOutput
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.mcp import MCPServerStdio, create_static_tool_filter
from crewai.project import CrewBase, agent, crew, task
from backend_crew.mcps.git import devops
from crewai_fs_plus import DirectoryReadTool
from crewai_tools import FileReadTool, FileWriterTool
from pydantic import BaseModel, Field

from backend_crew.crews.guardrail import valid_json_syntax
from backend_crew.crews.llms import qwen3coder, qwen38_27b
from backend_crew.skills.docker import docker_skills
from backend_crew.skills.k8s import k8s_skills


# ============================================================================
# Pydantic models
# ============================================================================
class DockerfileSpec(BaseModel):
    path: str
    context: str
    image_name: str
    tag: str = "latest"

class ArtifactGenerationReport(BaseModel):
    generated_files: List[str]
    reused_files: List[str] = Field(default_factory=list)
    dockerfiles: List[DockerfileSpec] = Field(default_factory=list)
    build_script: str = ""          # ← new: path to scripts/build-images.sh
    errors: List[str] = Field(default_factory=list)

class BuildReport(BaseModel):
    image_name: str
    tag: str
    success: bool
    log: str
    tar_path: str = ""
    loaded_on_host: bool = False
    dockerfile_path: str = ""


class DeploymentReport(BaseModel):
    success: bool
    deployed_resources: List[str]
    errors: List[str] = Field(default_factory=list)


# ============================================================================
# Crew
# ============================================================================
@CrewBase
class DevOpsCrew:
    agents: List[BaseAgent]
    tasks: List[Task]

    def __init__(self, base_path: str = "./sample-project"):
        self.base_path = base_path
        self.file_reader = FileReadTool(directory=base_path)
        self.dir_reader = DirectoryReadTool(
            directory=base_path,
            blacklist=["**/node_modules/**", ".git/**", ".nx/**", ".pnpm/**"],
        )
        self.file_writer = FileWriterTool(directory=base_path)
        self._k8s_config_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "k8s_config.toml",
        )

        self.mcp_sandbox = MCPServerStdio(  # unchanged
            command=os.getenv("SANDBOX_MCP_PATH"),
            args=[],
            tool_filter=create_static_tool_filter(
                allowed_tool_names=[
                    "sandbox_initialize", "sandbox_exec", "sandbox_stop",
                    "copy_project", "copy_file", "write_file_sandbox",
                    "copy_file_from_sandbox",
                ]
            ),
            cache_tools_list=True,
        )

        # ---- Kubernetes MCP (Docker Desktop cluster) ---------------------
        # docker-mcp is no longer needed: the build step shells out to the
        # local Docker CLI in `_run_docker_builds`.
        self.mcp_k8s = MCPServerStdio(
            command="npx",
            args=[
                "-y",
                "kubernetes-mcp-server@latest",
                "--config",
                self._k8s_config_path,
            ],
            tool_filter=create_static_tool_filter(
                allowed_tool_names=[
                    "resources_list", "resources_get",
                    "resources_create_or_update",
                    "pods_list", "pods_log", "pods_delete",
                ]
            ),
            cache_tools_list=True,
        )

    # ------------------------------------------------------------------
    # Build step (plain Python, no agent, no MCP)
    # ------------------------------------------------------------------
    def _run_docker_builds(self, specs: List[DockerfileSpec]) -> List[BuildReport]:
        """Run `docker build` + `docker push` for every Dockerfile spec.

        Always writes:
          - <project>/reports/build-report.json   (machine-readable)
          - <project>/reports/docker-build.md     (human-readable)
        """
        project_root = os.path.abspath(self.base_path)
        reports_dir = Path(project_root) / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)

        results: List[BuildReport] = []
        for spec in specs:
            dockerfile_abs = os.path.join(project_root, spec.path)
            context_abs = os.path.join(project_root, spec.context)
            image_ref = f"localhost:5000/{spec.image_name}:{spec.tag}"

            log_parts: List[str] = []
            success = False
            try:
                cmd = [
                    "docker", "build",
                    "-f", dockerfile_abs,
                    "-t", image_ref,
                    context_abs,
                ]
                log_parts.append(f"$ {' '.join(cmd)}")
                proc = subprocess.run(
                    cmd, capture_output=True, text=True, timeout=1800, check=False,
                )
                log_parts.append(proc.stdout or "")
                if proc.stderr:
                    log_parts.append(proc.stderr)
                success = proc.returncode == 0

                if success:
                    push = subprocess.run(
                        ["docker", "push", image_ref],
                        capture_output=True, text=True, timeout=600, check=False,
                    )
                    log_parts.append(f"$ docker push {image_ref}")
                    log_parts.append(push.stdout or "")
                    if push.stderr:
                        log_parts.append(push.stderr)
                    if push.returncode != 0:
                        success = False
                        log_parts.append(f"[push failed rc={push.returncode}]")
            except FileNotFoundError:
                log_parts.append("ERROR: `docker` CLI not found on PATH.")
            except subprocess.TimeoutExpired as exc:
                log_parts.append(f"ERROR: docker command timed out ({exc}).")
            except Exception as exc:  # noqa: BLE001
                log_parts.append(f"ERROR: {exc!r}")

            results.append(BuildReport(
                image_name=spec.image_name,
                tag=spec.tag,
                success=success,
                log="\n".join(p for p in log_parts if p)[-6000:],
                dockerfile_path=spec.path,
                loaded_on_host=success,
            ))

        # Persist for the deploy / summary tasks (they read via FileReadTool)
        (reports_dir / "build-report.json").write_text(
            json.dumps([r.model_dump() for r in results], indent=2)
        )
        md_lines = ["# Docker Build Report", ""]
        for r in results:
            md_lines += [
                f"## `localhost:5000/{r.image_name}:{r.tag}`",
                f"- success: **{r.success}**",
                f"- dockerfile: `{r.dockerfile_path}`",
                "- log:",
                "```",
                r.log,
                "```",
                "",
            ]
        (reports_dir / "docker-build.md").write_text("\n".join(md_lines))
        return results

    def _on_generate_complete(self, output: TaskOutput) -> None:
        """Task callback: run the build immediately after artifacts exist."""
        report: ArtifactGenerationReport | None = output.pydantic  # type: ignore[assignment]

        # CrewAI does not always surface `pydantic` on the TaskOutput handed to
        # the callback — guardrail post-processing can rebuild the TaskOutput
        # without re-attaching the parsed model (this is what your trace shows).
        # Fall back to the raw JSON the agent already produced.
        if report is None:
            try:
                if isinstance(output.json_dict, dict):
                    report = ArtifactGenerationReport.model_validate(output.json_dict)
                else:
                    report = ArtifactGenerationReport.model_validate_json(output.raw)
            except Exception as exc:
                raise RuntimeError(
                    "generate_artifacts_task produced output that could not be "
                    f"parsed as ArtifactGenerationReport: {exc}\n"
                    f"raw output (first 2000 chars):\n{output.raw[:2000]}"
                ) from exc

        if not report.dockerfiles:
            raise RuntimeError(
                "Artifact generator returned no dockerfiles — nothing to build. "
                "Check reports/artifact-generation.md."
            )

        results = self._run_docker_builds(report.dockerfiles)
        failed = [r for r in results if not r.success]
        if failed:
            names = ", ".join(f"{r.image_name}:{r.tag}" for r in failed)
            raise RuntimeError(
                f"Docker build failed for: {names}. "
                f"See {self.base_path}/reports/build-report.json."
            )

    # ---- Guardrails -------------------------------------------------------

    def check_deployment_report(self, result: TaskOutput) -> Tuple[bool, str]:
        try:
            report = result.pydantic or DeploymentReport.model_validate_json(result.raw)
        except Exception as e:
            return False, f"Failed to parse DeploymentReport: {e}"
        if not report.success:
            return False, f"Deployment failed: {report.errors}"
        return True, report

    # ---- Agents -----------------------------------------------------------

    @agent
    def devops_engineer(self) -> Agent:
        return Agent(
            config=self.agents_config["devops_engineer"],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            allow_delegation=False,
            llm=qwen38_27b,
            mcps=[devops],
            function_calling_llm=qwen3coder,
            skills=k8s_skills + docker_skills,
            max_iter=80,
            verbose=True,
        )

    @agent
    def k8s_operator(self) -> Agent:
        return Agent(
            config=self.agents_config["k8s_operator"],
            tools=[self.file_reader, self.file_writer, self.dir_reader],
            mcps=[self.mcp_k8s],
            allow_delegation=False,
            llm=qwen38_27b,
            function_calling_llm=qwen3coder,
            skills=k8s_skills,
            max_iter=80,
            verbose=True,
        )

    # ---- Tasks ------------------------------------------------------------

    @task
    def generate_artifacts_task(self) -> Task:
        return Task(
            config=self.tasks_config["generate_artifacts_task"],
            agent=self.devops_engineer(),
            output_json=ArtifactGenerationReport,
            guardrails=[valid_json_syntax],
            guardrail_max_retries=10,
            # callback=self._on_generate_complete,   # ← builds images here
            async_execution=False,
        )

    # @task
    # def deploy_to_k8s_task(self) -> Task:
    #     return Task(
    #         config=self.tasks_config["deploy_to_k8s_task"],
    #         agent=self.k8s_operator(),
    #         output_json=DeploymentReport,
    #         guardrails=[valid_json_syntax, self.check_deployment_report],
    #         guardrail_max_retries=5,
    #         context=[self.generate_artifacts_task()],
    #         async_execution=False,
    #     )

    @task
    def pipeline_summary_task(self) -> Task:
        return Task(
            config=self.tasks_config["pipeline_summary_task"],
            agent=self.devops_engineer(),
            output_json=DeploymentReport,
            guardrails=[valid_json_syntax],
            context=[
                self.generate_artifacts_task(),
                # self.deploy_to_k8s_task(),
            ],
            async_execution=False,
        )

    # ---- Crew -------------------------------------------------------------

    @crew
    def crew(self) -> Crew:
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            verbose=True,
            function_calling_llm=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
        )