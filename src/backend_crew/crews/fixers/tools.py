from __future__ import annotations

import os
from typing import Type

from crewai.tools import BaseTool
from pydantic import BaseModel, ConfigDict, Field


class FileWriterSchema(BaseModel):
    """LLM-facing input shape for the fixer's file writer.

    `extra="ignore"` swallows legacy fields the LLM might pass out of
    habit (e.g. `directory` from the previous FileWriterTool's
    description) so we never fail on a stray kwarg.
    """
    model_config = ConfigDict(extra="ignore")

    content: str = Field(
        ...,
        description="The full new contents of the file.",
    )
    file_path: str = Field(
        ...,
        description="Absolute path of the file to write.",
    )


class IdempotentFileWriterTool(BaseTool):
    """File writer for the fixer. Becomes a no-op when the target file
    already holds byte-identical content — the second call returns a
    `[noop]` message the LLM can act on.

    Implemented as a direct `BaseTool` subclass, NOT a subclass of
    `crewai_tools.FileWriterTool`. Subclassing is a footgun:
    `CrewStructuredTool`'s validator checks that every required
    parameter in `_run` appears in `args_schema.model_fields`, and
    inheriting `FileWriterTool`'s schema does not reliably expose
    `file_path` across crewai_tools versions — yielding
    "Required function parameter 'file_path' not found in args_schema".

    By pinning the schema ourselves we guarantee the validator passes.
    """
    name: str = "file_writer_tool"
    description: str = (
        "Write content to a file at the given absolute path. "
        "Returns '[noop]' when the file already contains this exact "
        "content — in that case do NOT call this tool again for that "
        "path; instead, emit the FixWorkspaceReport JSON."
    )
    args_schema: Type[BaseModel] = FileWriterSchema

    # `**kwargs` catches any stray arg CrewAI hands us; the schema's
    # extra="ignore" means only content/file_path are forwarded anyway.
    def _run(self, content: str, file_path: str, **kwargs) -> str:
        abs_path = os.path.abspath(file_path)

        if os.path.isfile(abs_path):
            try:
                with open(abs_path, "r", encoding="utf-8") as f:
                    current = f.read()
                if current == content:
                    return (
                        f"[noop] {file_path} already has this exact content. "
                        f"Your fix is already on disk — do NOT write this "
                        f"path again. If every file in `issues` has been "
                        f"written, emit the FixWorkspaceReport JSON now."
                    )
            except (UnicodeDecodeError, OSError):
                pass  # fall through to the real write

        parent = os.path.dirname(abs_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        try:
            with open(abs_path, "w", encoding="utf-8") as f:
                f.write(content)
        except OSError as e:
            return f"Error writing {file_path}: {e}"

        return f"Content successfully written to {os.path.basename(abs_path)}"