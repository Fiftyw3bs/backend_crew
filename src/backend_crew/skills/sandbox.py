import os

"""Path references to the shared sandbox skills.

Consumed by `Crew(..., skills=...)` which expects paths, matching the
convention of `linting_skills`, `typescript_skills`, etc.
"""

_script_dir = os.path.dirname(os.path.abspath(__file__))
_skills_dir = os.path.join(_script_dir, "sandbox")
_sanbox_skills_paths = [
    os.path.join(_skills_dir, n)
    for n in (
        "copy_back",
        "install",
        "preamble",
        "recon",
    )
]

sandbox_skills = _sanbox_skills_paths