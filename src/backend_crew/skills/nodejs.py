import os

_script_dir = os.path.dirname(os.path.abspath(__file__))
_nodejs_bestpractices_skills_path = os.path.join(
    _script_dir,
    "..",
    "..",
    "..",
    "libs",
    "agentic-awesome-skills",
    "skills",
    "nodejs-best-practices",
)
_nodejs_backend_patterns_skills_path = os.path.join(
    _script_dir,
    "..",
    "..",
    "..",
    "libs",
    "agentic-awesome-skills",
    "skills",
    "nodejs-backend-patterns",
)

# Activate them (loads full SKILL.md body)
nodejs_skills = [_nodejs_bestpractices_skills_path, _nodejs_backend_patterns_skills_path]
