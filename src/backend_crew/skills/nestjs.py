import os
from pathlib import Path

from crewai.skills.loader import activate_skill, discover_skills

_script_dir = os.path.dirname(os.path.abspath(__file__))
_nestjs_skills_path = os.path.join(
    _script_dir, "..", "..", "..", "libs", "nestjs-skills", "skills"
)

# Discover all skills in a directory
_nestjs_skills = discover_skills(Path(_nestjs_skills_path))

# Activate them (loads full SKILL.md body)
activated_nestjs_skills = [activate_skill(s) for s in _nestjs_skills]
