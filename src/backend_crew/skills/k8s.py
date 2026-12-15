import os

_script_dir = os.path.dirname(os.path.abspath(__file__))
_skills_dir = os.path.join(
    _script_dir, "..", "..", "..", "libs", "agentic-awesome-skills", "skills"
)
_k8s_skills_paths = [
    os.path.join(_skills_dir, n)
    for n in (
        "kubernetes-hardening",
        "kubernetes-ops",
        "mobile-design",
    )
]
# Activate them (loads full SKILL.md body)
k8s_skills = _k8s_skills_paths