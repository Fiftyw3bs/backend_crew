import os

_script_dir = os.path.dirname(os.path.abspath(__file__))
_skills_dir = os.path.join(
    _script_dir, "..", "..", "..", "libs", "agentic-awesome-skills", "skills"
)
_accessibility_skills_paths = [
    os.path.join(_skills_dir, n)
    for n in (
        "accessible-list-reordering",
        "accessibility-compliance-accessibility-audit",
    )
]

# Activate them (loads full SKILL.md body)
accessibility_skills = _accessibility_skills_paths
