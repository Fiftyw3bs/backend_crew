import os

_script_dir = os.path.dirname(os.path.abspath(__file__))
_skills_dir = os.path.join(
    _script_dir, "..", "..", "..", "libs", "agentic-awesome-skills", "skills"
)
_design_system_skills_paths = [
    os.path.join(_skills_dir, n)
    for n in (
        "design-ux",
        "design-thinking",
        "design-theme-guide",
        "design-taste-frontend",
        "design-system",
        "design-spells",
        "design-philosophy",
        "design-how-make-logo",
        "design-token-contrast",
        "frontend-mobile-development-component-scaffold",
    )
]

# Activate them (loads full SKILL.md body)
design_system_skills = _design_system_skills_paths
