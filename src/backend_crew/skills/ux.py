import os

_script_dir = os.path.dirname(os.path.abspath(__file__))
_skills_dir = os.path.join(
    _script_dir, "..", "..", "..", "libs", "agentic-awesome-skills", "skills"
)
_ux_research_skills_paths = [
    os.path.join(_skills_dir, n)
    for n in (
        "ux-persuasion-engineer",
        "ux-flow",
        "uxui-principles",
    )
]

# Activate them (loads full SKILL.md body)
ux_research_skills = _ux_research_skills_paths
