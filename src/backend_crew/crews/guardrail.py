
import json
from pathlib import Path
from typing import Any, List, Tuple

from crewai import TaskOutput
import re

def ensure_not_empty(result: TaskOutput) -> Tuple[bool, Any]:
    raw_output = result.raw.strip()

    try:
        data = json.loads(result.raw)

    except json.JSONDecodeError as e:
        return (False, "Invalid JSON format. Do not use Json fencing")

    match = re.search(r"```json\s*\n?(.*?)\n?```", raw_output, re.DOTALL)

    if match:
        return (False, f"Guardrail failed: Json fencing in the output: {raw_output}.")
    try:
        data = json.loads(raw_output)

        if isinstance(data, dict) and not data:
            return (False, "Guardrail failed: The JSON object is an empty dictionary '{}'.")

        if isinstance(data, dict):
            if not data.values():
                return (False, "Guardrail failed: The JSON dictionary contains no values.")
            for key, value in data.items():
                if isinstance(value, dict) and not value:
                    return (False, f"Guardrail failed: The mapping for key '{key}' is an empty dictionary {{}}.")

                if isinstance(value, list) and not value:
                    return (False, f"Guardrail failed: The list for key '{key}' is empty [].")

    except Exception as e:
        return (False, f"Error during check")
    return (True, result.raw.strip())
