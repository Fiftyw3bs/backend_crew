
"""
Builds Docker images by shelling out to `docker build`.

No MCP. No schema validation. The bundle directory produced by
extract_bundles already contains a `Dockerfile` and a self-contained
runtime tree, so this tool has exactly one job: run `docker build -t <tag>
<dir>` and return exit code + real stderr.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import List, Optional

from crewai.tools import BaseTool

# ---------------------------------------------------------------------------
# Pure core – testable without CrewAI
# ---------------------------------------------------------------------------

def _build_one(
    bundle: dict,
    timeout: int = 1800,
) -> dict:
    pkg = bundle.get("package_name", "<unknown>")
    bundle_dir = bundle.get("bundle_dir", "")
    image_ref = bundle.get("image_ref", "")

    if not bundle.get("success", False):
        return {
            "package_name": pkg,
            "image_ref": image_ref or "",
            "success": False,
            "exit_code": -1,
            "log_tail": f"Skipped: bundle extraction failed ({bundle.get('error', 'unknown')})",
        }

    if not bundle_dir or not os.path.isdir(bundle_dir):
        return {
            "package_name": pkg,
            "image_ref": image_ref or "",
            "success": False,
            "exit_code": -1,
            "log_tail": f"bundle_dir '{bundle_dir}' does not exist",
        }

    if not os.path.isfile(os.path.join(bundle_dir, "Dockerfile")):
        return {
            "package_name": pkg,
            "image_ref": image_ref or "",
            "success": False,
            "exit_code": -1,
            "log_tail": f"no Dockerfile in bundle_dir '{bundle_dir}'",
        }

    if not image_ref:
        return {
            "package_name": pkg,
            "image_ref": "",
            "success": False,
            "exit_code": -1,
            "log_tail": "image_ref is empty; set image_name:tag on the deployable unit",
        }

    if shutil.which("docker") is None:
        return {
            "package_name": pkg,
            "image_ref": image_ref,
            "success": False,
            "exit_code": -1,
            "log_tail": "docker binary not on PATH",
        }

    try:
        result = subprocess.run(
            ["docker", "build", "--progress=plain", "-t", image_ref, bundle_dir],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {
            "package_name": pkg,
            "image_ref": image_ref,
            "success": False,
            "exit_code": -1,
            "log_tail": f"docker build timed out after {timeout}s",
        }
    except Exception as e:  # pragma: no cover – subprocess can raise FileNotFoundError etc.
        return {
            "package_name": pkg,
            "image_ref": image_ref,
            "success": False,
            "exit_code": -1,
            "log_tail": f"docker build raised: {e}",
        }

    combined = (result.stdout or "") + "\n" + (result.stderr or "")
    return {
        "package_name": pkg,
        "image_ref": image_ref,
        "success": result.returncode == 0,
        "exit_code": result.returncode,
        "log_tail": combined[-8000:],
    }


def build_all_images_core(
    bundles: List[dict],
    timeout: int = 1800,
) -> dict:
    if not bundles:
        return {"images": [], "all_success": False, "errors": ["no bundles supplied"]}

    images = [_build_one(b, timeout=timeout) for b in bundles]
    errors = [
        f"{i['package_name']}: exit {i['exit_code']} — {i['log_tail'][-400:]}"
        for i in images
        if not i["success"]
    ]
    return {
        "images": images,
        "all_success": all(i["success"] for i in images),
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# CrewAI tool
# ---------------------------------------------------------------------------

class BuildAllImagesTool(BaseTool):
    name: str = "build_all_images"
    description: str = (
        "Build one Docker image per extracted bundle. Takes the list of "
        "bundles produced by extract_all_bundles (each with package_name, "
        "bundle_dir, image_ref, success) and returns a BuildReport JSON "
        "with one entry per image. Runs `docker build` via subprocess — "
        "no MCP, no schema validation."
    )

    def _run(self, bundles: list[dict], timeout: int = 1800) -> str:
        return json.dumps(
            build_all_images_core(bundles, timeout=timeout), indent=2
        )


build_all_images_tool = BuildAllImagesTool()