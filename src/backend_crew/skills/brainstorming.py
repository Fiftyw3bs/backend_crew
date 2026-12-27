import os

_script_dir = os.path.dirname(os.path.abspath(__file__))
_brainstorming_skills_path = os.path.join(
    _script_dir, "..", "..", "..", "libs", "agentic-awesome-skills", "skills", "brainstorming"
)

# Activate them (loads full SKILL.md body)
brainstorming_skills = [_brainstorming_skills_path]
