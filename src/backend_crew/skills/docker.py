import os
from pathlib import Path

from crewai.skills.loader import activate_skill, discover_skills

_script_dir = os.path.dirname(os.path.abspath(__file__))
_docker_skills_path = os.path.join(
    _script_dir, "..", "..", "..", "libs", "agentic-awesome-skills", "skills", "docker-management"
)

# Activate them (loads full SKILL.md body)
docker_skills = [_docker_skills_path]
