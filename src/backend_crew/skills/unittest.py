import os

_script_dir = os.path.dirname(os.path.abspath(__file__))
_unittest_skills_path = os.path.join(
    _script_dir,
    "..",
    "..",
    "..",
    "libs",
    "agentic-awesome-skills",
    "skills",
    "unit-testing-test-generate",
)

# Activate them (loads full SKILL.md body)
unittest_skills = [_unittest_skills_path]
