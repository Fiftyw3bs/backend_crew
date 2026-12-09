import os

_script_dir = os.path.dirname(os.path.abspath(__file__))
_monorepo_skills_path = os.path.join(
    _script_dir, "..", "..", "..", "libs", "agentic-awesome-skills", "skills", "monorepo-management"
)

# Activate them (loads full SKILL.md body)
monorepo_skills = [_monorepo_skills_path]
