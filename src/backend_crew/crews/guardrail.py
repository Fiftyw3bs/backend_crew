import json
import re
from typing import Any, Tuple

from crewai import TaskOutput

_FENCE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?```\s*$", re.DOTALL | re.IGNORECASE)


def _unwrap(raw: str) -> str:
    m = _FENCE.match(raw.strip())
    return m.group(1).strip() if m else raw.strip()


def parse_json_payload(raw: str) -> Any:
    text = _unwrap(raw)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    dec = json.JSONDecoder()
    for opener in ("{", "["):
        idx = text.find(opener)
        if idx == -1:
            continue
        try:
            data, _ = dec.raw_decode(text, idx)
            return data
        except json.JSONDecodeError:
            continue
    raise ValueError("No JSON object or array found")


def valid_json_syntax(result: TaskOutput) -> Tuple[bool, Any]:
    """Checks *only* that the payload is syntactically valid JSON. No schema assumptions."""
    try:
        return True, parse_json_payload(result.raw)
    except ValueError as e:
        return False, f"Output is not valid JSON: {e}"


def valid_architecture(result: TaskOutput) -> Tuple[bool, Any]:
    """Architect-only: enforces the services contract."""
    try:
        data = parse_json_payload(result.raw)
    except ValueError as e:
        return False, f"Not valid JSON: {e}"
    if not isinstance(data, dict) or not data.get("services"):
        return False, "Missing or empty 'services' array."
    for svc in data["services"]:
        if not svc.get("files"):
            return False, f"Service '{svc.get('name')}' has no files."
    return True, data