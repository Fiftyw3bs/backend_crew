import json
import subprocess
from typing import Any, Dict, List, Optional, Type
from crewai.tools import BaseTool
from pydantic import BaseModel, Field

class LintToolInput(BaseModel):
    file_path: str = Field(description="Path to the TypeScript file to lint")
    project_root: str = Field(description="Root directory of the TypeScript project")

class LintTool(BaseTool):
    name: str = "run_eslint_and_tsc"
    description: str = "Run ESLint and TypeScript compiler on a file and return diagnostics"
    args_schema: Type[BaseModel] = LintToolInput

    def _run(self, file_path: str, project_root: str) -> str:
        # Run TypeScript compiler for type checking
        # eslint_result = subprocess.run(
        #     ["npx", "eslint", "-f", "json", file_path],
        #     cwd=project_root,
        #     capture_output=True,
        #     text=True,
        # )
        # eslint_output = []
        # print(eslint_result)
        # if eslint_result.stdout:
        #     try:
        #         eslint_output = json.loads(eslint_result.stdout)
        #     except json.JSONDecodeError:
        #         eslint_output = [{"error": "Failed to parse ESLint output"}]

        tsc_result = subprocess.run(
            ["npx", "tsc", "--noEmit", file_path],
            # cwd=project_root,
            capture_output=True,
            text=True,
        )
        tsc_errors = []
        if tsc_result.stdout:
            print(tsc_result)
            # Parse tsc error format (simplified)
            for line in tsc_result.stdout.split('\n'):
                if "error" in line.lower():
                    tsc_errors.append({"file": project_root + "/" + line.split(":")[0]
                                       , "error": line.split(": error")[1]
                                       , "suggestion": line.split(": error")[1].split(".")[1] 
                                            if len(line.split(": error")[1].split(".")) > 1 
                                            else ""})

        # Combine results
        combined = {
            # "eslint": eslint_output,
            "tsc_errors": tsc_errors,
            # "eslint_returncode": eslint_result.returncode,
            "tsc_returncode": tsc_result.returncode,
        }
        return json.dumps(combined, indent=2)

if __name__ == "__main__":
    hi = LintTool()
    print(hi._run('./hello-world/test/unit/domain/order.aggregate.spec.ts', './hello-world'))