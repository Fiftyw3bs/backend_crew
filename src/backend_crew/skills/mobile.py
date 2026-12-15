import os

_script_dir = os.path.dirname(os.path.abspath(__file__))
_skills_dir = os.path.join(
    _script_dir, "..", "..", "..", "libs", "agentic-awesome-skills", "skills"
)
_mobile_design_skills_paths = [
    os.path.join(_skills_dir, n)
    for n in (
        "ios-flows",
        "ios-screens",
        "mobile-design",
    )
]

# Activate them (loads full SKILL.md body)
mobile_platform_skills = _mobile_design_skills_paths
