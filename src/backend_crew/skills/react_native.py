import os

_script_dir = os.path.dirname(os.path.abspath(__file__))
_skills_dir = os.path.join(
    _script_dir, "..", "..", "..", "libs", "agentic-awesome-skills", "skills"
)
_react_native_design_skills_paths = [
    os.path.join(_skills_dir, n)
    for n in (
        "react-native-architecture",
        "react-native-skills",
    )
]

# Activate them (loads full SKILL.md body)
react_native_skills = _react_native_design_skills_paths
