import os
from typing import Type

from crewai.tools import BaseTool
from pydantic import BaseModel, Field


class FileWriteInput(BaseModel):
    file_path: str = Field(..., description="Full path (relative or absolute) to the file, including directories.")
    content: str = Field(..., description="Content to write to the file.")
    overwrite: bool = Field(True, description="Whether to overwrite if the file exists.")

class FileWriteTool(BaseTool):
    name: str = "File Writer"
    description: str = "Writes content to a file at the given path. Creates any missing directories automatically."
    args_schema: Type[BaseModel] = FileWriteInput
    base_path: str = Field(default=".", description="Base directory to resolve relative paths against.")

    def __init__(self, base_path: str = ".", **kwargs):
        super().__init__(base_path=base_path, **kwargs)

    def _run(self, file_path: str, content: str, overwrite: bool = True) -> str:
        full_path = file_path if os.path.isabs(file_path) else os.path.join(self.base_path, file_path)
        os.makedirs(os.path.dirname(full_path) or ".", exist_ok=True)
        if not overwrite and os.path.exists(full_path):
            return f"❌ File exists, overwrite=False: {full_path}"
        with open(full_path, "w", encoding="utf-8") as f:
            f.write(content)
        return f"✅ File written: {full_path}"