import os
from pathlib import Path

from crewai.skills.loader import activate_skill, discover_skills

_script_dir = os.path.dirname(os.path.abspath(__file__))
_k8s_skills_path = os.path.join(
    _script_dir, "..", "..", "..", "libs", "agentic-awesome-skills", "skills", "kubernetes-ops"
)
_k8s_hardening_skills_path = os.path.join(
    _script_dir, "..", "..", "..", "libs", "agentic-awesome-skills", "skills", "kubernetes-hardening"
)

# Activate them (loads full SKILL.md body)
k8s_skills = [_k8s_skills_path, _k8s_hardening_skills_path]
