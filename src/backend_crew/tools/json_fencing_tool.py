import json
import re
from typing import Type
from pydantic import BaseModel, Field
from crewai.tools import BaseTool

class FixJSONFencingToolInput(BaseModel):
    """Input schema for FixJSONFencingTool."""
    text: str = Field(description="Text containing possibly fenced or malformed JSON")

class FixJSONFencingTool(BaseTool):
    name: str = "Fix JSON Fencing"
    description: str = (
        "Extracts JSON from markdown fences (```json ... ```) and repairs common formatting issues "
        "like trailing commas, single quotes, or missing quotes around keys. Returns a valid JSON string."
    )
    args_schema: Type[BaseModel] = FixJSONFencingToolInput

    def _run(self, text: str) -> str:
        # 1. Remove markdown fences and extract content
        cleaned = self._extract_from_fences(text)

        # 2. Attempt to repair common JSON issues
        repaired = self._repair_json(cleaned)

        # 3. Validate and pretty-print
        try:
            obj = json.loads(repaired)
            return json.dumps(obj, indent=2, ensure_ascii=False)
        except json.JSONDecodeError as e:
            return f"Error: Could not fix JSON – {e}\nLast attempt:\n{repaired}"

    def _extract_from_fences(self, text: str) -> str:
        """Extract content from triple-backtick fences, with or without 'json' marker."""
        # Pattern for ```json ... ``` or ``` ... ```
        pattern = r"```(?:json)?\s*\n(.*?)\n```"
        matches = re.findall(pattern, text, re.DOTALL | re.IGNORECASE)
        if matches:
            # If multiple fences, take the first (or join them? Usually one)
            return matches[0].strip()
        # No fences found – return original text
        return text.strip()

    def _repair_json(self, json_str: str) -> str:
        """Attempt to fix common JSON errors."""
        # Remove trailing commas before } or ]
        json_str = re.sub(r",\s*([}\]])", r"\1", json_str)

        # Replace single quotes with double quotes (simplistic, may break embedded quotes)
        # A proper repair would be more careful, but this covers many LLM outputs
        json_str = re.sub(r"'", '"', json_str)

        # Ensure property names are double-quoted
        # This regex finds words before colon and wraps them if not already quoted
        def quote_key(match):
            key = match.group(1)
            if not (key.startswith('"') and key.endswith('"')):
                return f'"{key}":'
            return match.group(0)

        json_str = re.sub(r'([a-zA-Z_][a-zA-Z0-9_]*)\s*:', quote_key, json_str)

        # Remove BOM and other whitespace
        json_str = json_str.strip('\ufeff').strip()
        return json_str

# Example usage in a CrewAI agent:
if __name__ == "__main__":
    tool = FixJSONFencingTool()
    sample = """Here's the JSON:
    ```json
    {name: 'Alice', age: 30,}
    ```
    """