import os

_script_dir = os.path.dirname(os.path.abspath(__file__))
_skills_dir = os.path.join(
    _script_dir, "..", "..", "..", "libs", "agentic-awesome-skills", "skills"
)
_nodejs_skills_paths = [
    os.path.join(_skills_dir, n)
    for n in (
        "nodejs-best-practices",
        "nodejs-backend-patterns",
    )
]
# Activate them (loads full SKILL.md body)
nodejs_skills = _nodejs_skills_paths
