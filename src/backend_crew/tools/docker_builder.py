import subprocess

from crewai.tools import BaseTool


class LoadImageOnHostTool(BaseTool):
    name: str = "load_image_on_host"
    description: str = (
        "Load a Docker image tar archive that was copied from the sandbox "
        "into the host Docker daemon. Provide the absolute path to the tar "
        "file on the host."
    )

    def _run(self, tar_path: str) -> str:
        try:
            r = subprocess.run(
                ["docker", "load", "-i", tar_path],
                capture_output=True, text=True, timeout=600,
            )
            if r.returncode != 0:
                return f"FAILED: {r.stderr[-500:]}"
            return f"OK: {r.stdout[-500:]}"
        except Exception as e:
            return f"FAILED: {e}"


load_image_on_host_tool = LoadImageOnHostTool()