
import json
from typing import Any, Tuple

from crewai import TaskOutput
import re

_FENCE_PATTERN = re.compile(
    r"^\s*```(?:json)?\s*\n?(.*?)\n?```\s*$",
    re.DOTALL | re.IGNORECASE,
)


def _normalize_json_text(raw: str) -> str:
    """Strip a single surrounding markdown code fence if present; otherwise return stripped raw."""
    text = raw.strip()
    m = _FENCE_PATTERN.match(text)
    if m:
        return m.group(1).strip()
    return text


def _parse_json_payload(text: str) -> Any:
    """Parse JSON, accepting optional fences and leading/trailing non-JSON prose."""
    normalized = _normalize_json_text(text)
    try:
        return json.loads(normalized)
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for opener in ("{", "["):
        idx = normalized.find(opener)
        if idx == -1:
            continue
        try:
            data, _end = decoder.raw_decode(normalized, idx)
            return data
        except json.JSONDecodeError:
            continue
    raise ValueError("No JSON object or array found")


def ensure_not_empty(result: TaskOutput) -> Tuple[bool, Any]:
    raw = result.raw.strip()

    # Remove optional markdown code fence that wraps the entire string
    if raw.startswith("```") and raw.endswith("```"):
        # Remove the first and last triple backticks
        lines = raw.splitlines()
        if lines[0].startswith("```"):
            lines.pop(0)
        if lines and lines[-1].startswith("```"):
            lines.pop()
        raw = "\n".join(lines).strip()

    # Only consider the string as JSON if it starts with { or [
    if not (raw.startswith("{") or raw.startswith("[")):
        return (False, "Invalid JSON format. Emit a single JSON object (optional ```json fence is stripped).")

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return (False, "Invalid JSON format. Emit a single JSON object (optional ```json fence is stripped).")

    try:
        if isinstance(data, dict) and not data:
            return (False, "Guardrail failed: The JSON object is an empty dictionary '{}'.")

        if isinstance(data, dict):
            if not data.values():
                return (False, "Guardrail failed: The JSON dictionary contains no values.")
            for key, value in data.items():
                if isinstance(value, dict) and not value:
                    return (False, f"Guardrail failed: The mapping for key '{key}' is an empty dictionary {{}}.")

                if isinstance(value, list) and not value and key not in ("reports",):
                    if key == "fix_files" and data.get("success") is False:
                        continue
                    return (False, f"Guardrail failed: The list for key '{key}' is empty [].")
        return (True, json.dumps(data))
    except Exception:
        return (False, "Error during check")
