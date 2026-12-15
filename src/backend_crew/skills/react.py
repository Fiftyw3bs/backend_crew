import os

_script_dir = os.path.dirname(os.path.abspath(__file__))
_skills_dir = os.path.join(
    _script_dir, "..", "..", "..", "libs", "agentic-awesome-skills", "skills"
)
_react_skills_paths = [
    os.path.join(_skills_dir, n)
    for n in (
        "react-best-practices",
        "react-component-performance",
        "react-doctor-verified-cleanup",
        "react-flow-architect",
        "react-flow-node-ts",
        "react-modernization",
        "react-nextjs-development",
        "react-patterns",
        "react-state-management",
        "react-ui-patterns",
    )
]
# Activate them (loads full SKILL.md body)
react_skills = _react_skills_paths
