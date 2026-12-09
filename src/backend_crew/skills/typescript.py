import os
from pathlib import Path

from crewai.skills.loader import activate_skill, discover_skills

_script_dir = os.path.dirname(os.path.abspath(__file__))
ts_advanced_types = os.path.join(
    _script_dir,
    "..",
    "..",
    "..",
    "libs",
    "agentic-awesome-skills",
    "skills",
    "typescript-advanced-types",
)
ts_pro = os.path.join(
    _script_dir,
    "..",
    "..",
    "..",
    "libs",
    "agentic-awesome-skills",
    "skills",
    "typescript-pro",
)
ts_expert = os.path.join(
    _script_dir,
    "..",
    "..",
    "..",
    "libs",
    "agentic-awesome-skills",
    "skills",
    "typescript-expert",
)

# Activate them (loads full SKILL.md body)
typescript_skills = [ts_advanced_types, ts_pro, ts_expert]
