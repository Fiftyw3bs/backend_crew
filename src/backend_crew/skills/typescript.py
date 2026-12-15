import os

_script_dir = os.path.dirname(os.path.abspath(__file__))
_skills_dir = os.path.join(
    _script_dir, "..", "..", "..", "libs", "agentic-awesome-skills", "skills"
)
_tyscript_skills_paths = [
    os.path.join(_skills_dir, n)
    for n in (
        "typescript-pro",
        "typescript-isolated-declaration-exports",
        "typescript-expert",
        "typescript-advanced-types",
    )
]
# Activate them (loads full SKILL.md body)
typescript_skills = _tyscript_skills_paths
