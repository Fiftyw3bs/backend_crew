import os

_script_dir = os.path.dirname(os.path.abspath(__file__))
_skills_dir = os.path.join(
    _script_dir, "..", "..", "..", "libs", "cardano-dev-skills", "skills"
)
_cardano_skills_paths = [
    os.path.join(_skills_dir, n)
    for n in (
        "write-validator",
        "optimize-validator",
        "review-contract",
        "scaffold-project",
        "setup-devnet",
    )
]

# Activate them (loads full SKILL.md body)
cardano_skills = _cardano_skills_paths
