import os
from crewai.tools import BaseTool
from typing import Type
from pydantic import BaseModel, Field

class FileWriteInput(BaseModel):
    file_path: str = Field(..., description="Full path (relative or absolute) to the file, including directories.")
    content: str = Field(..., description="Content to write to the file.")
    overwrite: bool = Field(True, description="Whether to overwrite if the file exists.")

class FileWriteTool(BaseTool):
    name: str = "File Writer"
    description: str = "Writes content to a file at the given path. Creates any missing directories automatically."
    args_schema: Type[BaseModel] = FileWriteInput
    base_path: str = Field(".", description="Base directory to resolve relative file paths against.")

    def __init__(self, _base_path: str = "."):
        super().__init__()
        self.base_path = _base_path
        FileWriteTool.base_path = _base_path

    def _run(self, file_path: str, content: str, overwrite: bool = True) -> str:
        # If the file_path is absolute, use it as is; otherwise join with base_path
        if os.path.isabs(file_path):
            full_path = file_path
        else:
            full_path = os.path.join(self.base_path, file_path)

        # Create parent directories if they don't exist
        os.makedirs(os.path.dirname(full_path), exist_ok=True)

        # Write the file
        mode = 'w' if overwrite else 'x'  # 'x' raises error if file exists
        try:
            with open(full_path, mode, encoding='utf-8') as f:
                f.write(content)
            return f"✅ File written: {full_path}"
        except FileExistsError:
            return f"❌ File already exists and overwrite=False: {full_path}"
        except Exception as e:
            return f"❌ Error writing file {full_path}: {str(e)}"