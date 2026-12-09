import os

_script_dir = os.path.dirname(os.path.abspath(__file__))
_linting_skills_path = os.path.join(
    _script_dir,
    "..",
    "..",
    "..",
    "libs",
    "agentic-awesome-skills",
    "skills",
    "lint-and-validate",
)

# Activate them (loads full SKILL.md body)
linting_skills = [_linting_skills_path]
