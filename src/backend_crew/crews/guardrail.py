import fnmatch
import json
import os
import re
from typing import Any, List, Tuple

from crewai import TaskOutput
from pydantic import BaseModel

from backend_crew.crews.schema import ArtifactGenerationReport

_FENCE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?```\s*$", re.DOTALL | re.IGNORECASE)


def _unwrap(raw: str) -> str:
    m = _FENCE.match(raw.strip())
    return m.group(1).strip() if m else raw.strip()


def parse_json_payload(raw: str) -> Any:
    text = _unwrap(raw)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    dec = json.JSONDecoder()
    for opener in ("{", "["):
        idx = text.find(opener)
        if idx == -1:
            continue
        try:
            data, _ = dec.raw_decode(text, idx)
            return data
        except json.JSONDecodeError:
            continue
    raise ValueError("No JSON object or array found")


def valid_json_syntax(result: TaskOutput) -> Tuple[bool, Any]:
    """Checks *only* that the payload is syntactically valid JSON. No schema assumptions."""
    try:
        return True, parse_json_payload(result.raw)
    except ValueError as e:
        return False, f"Output is not valid JSON: {e}"


def valid_architecture(result: TaskOutput) -> Tuple[bool, Any]:
    """Architect-only: enforces the services contract."""
    try:
        data = parse_json_payload(result.raw)
    except ValueError as e:
        return False, f"Not valid JSON: {e}"
    if not isinstance(data, dict) or not data.get("services"):
        return False, "Missing or empty 'services' array."
    for svc in data["services"]:
        if not svc.get("files"):
            return False, f"Service '{svc.get('name')}' has no files."
    return True, data

def report_guardrail(
    model: type[BaseModel],
    remaining_field: str,
    hint: str,
):
    """
    Returns a CrewAI guardrail that:
      - parses `result.pydantic` or `result.raw` into `model`
      - returns (True, report) when `report.passed` is True
      - returns (False, hint + remaining items) otherwise
    """

    def check(result: TaskOutput) -> Tuple[bool, Any]:
        try:
            report = (
                result.pydantic
                if result.pydantic is not None
                else model.model_validate_json(result.raw)
            )
            if not report.passed:
                remaining = getattr(report, remaining_field, []) or []
                preview = ", ".join(str(x) for x in remaining[:20]) or "(none listed)"
                return False, f"{hint}: {preview}"
            return True, report
        except Exception as e:  # noqa: BLE001
            return False, f"Failed to parse {model.__name__}: {e}"

    check.__name__ = f"check_{model.__name__}"
    return check

_LOCKFILES = ("pnpm-lock.yaml", "package-lock.json", "yarn.lock", "bun.lockb")
_WORKSPACE_PREFIXES = ("services/", "packages/", "apps/", "libs/")

def _dockerfile_copy_sources(df: str) -> List[str]:
    """Return every <src> in `COPY <src> ...` lines (skips --from=<stage>)."""
    srcs = []
    for line in df.splitlines():
        line = line.strip()
        if not line.upper().startswith("COPY "):
            continue
        if "--from=" in line:
            continue                       # copy from another stage, not the context
        parts = line.split()[1:]
        srcs.extend(parts[:-1])            # last token is the destination
    return srcs

def check_artifacts(self, result: TaskOutput) -> Tuple[bool, str]:
    try:
        report = result.pydantic or ArtifactGenerationReport.model_validate_json(result.raw)
    except Exception as e:
        return False, f"Failed to parse ArtifactGenerationReport: {e}"

    if not report.deployable_units:
        return False, "No deployable units identified — cannot deploy an empty pipeline."

    # ---- 1. Verify every claimed-generated file exists
    missing = [
        f for f in report.generated_files
        if not os.path.exists(os.path.join(self.base_path, f))
    ]
    if missing:
        return False, f"Files listed as generated but missing on disk: {missing}"

    # ---- 2. Per-unit: Dockerfile location, build context, .dockerignore
    for u in report.deployable_units:
        # 2a. build_context_abs must be the absolute of build_context
        expected_abs = os.path.abspath(os.path.join(self.base_path, u.build_context))
        if os.path.normpath(u.build_context_abs) != os.path.normpath(expected_abs):
            return (
                False,
                (f"[{u.package_name}] build_context_abs '{u.build_context_abs}' does not "
                f"match abspath('{self.base_path}/{u.build_context}') = '{expected_abs}'."),
            )
        if not os.path.isdir(u.build_context_abs):
            return False, f"[{u.package_name}] build_context_abs '{u.build_context_abs}' is not a directory."

        # 2b. Dockerfile must be inside the build context
        df_path = os.path.join(u.build_context_abs, u.dockerfile)
        if not os.path.isfile(df_path):
            return (
                False,
                (f"[{u.package_name}] Dockerfile '{u.dockerfile}' not found under "
                f"build_context_abs '{u.build_context_abs}'."),
            )
        with open(df_path, "r", encoding="utf-8") as f:
            df = f.read()

        srcs = _dockerfile_copy_sources(df)

        # 2c. If the Dockerfile COPYs a workspace lockfile or workspace paths,
        #     build_context MUST be the monorepo root.
        needs_root = False
        for s in srcs:
            if any(lk == os.path.basename(s) for lk in _LOCKFILES):
                needs_root = True
                break
            if any(s.startswith(p) for p in _WORKSPACE_PREFIXES):
                needs_root = True
                break
        if needs_root and os.path.normpath(u.build_context) != ".":
            return (
                False,
                (f"[{u.package_name}] Dockerfile COPYs a workspace lockfile or "
                f"workspace path ({srcs}), so build_context must be '.' "
                f"(monorepo root). Got '{u.build_context}'. "
                f"Either set build_context = '.' and dockerfile = "
                f"'{u.package_path}/Dockerfile', or rewrite the Dockerfile to be "
                f"fully standalone."),
            )
        if needs_root != u.workspace_aware:
            return (
                False,
                (f"[{u.package_name}] workspace_aware={u.workspace_aware} but "
                f"Dockerfile COPY analysis says {needs_root}. Fix the report."),
            )

        # 2d. Every COPY <src> (non-glob) must exist under build_context_abs
        for s in srcs:
            if "*" in s or "?" in s:
                continue                   # glob; skip static check
            if not os.path.exists(os.path.join(u.build_context_abs, s)):
                return (
                    False,
                    (f"[{u.package_name}] Dockerfile COPYs '{s}' but it does not "
                    f"exist under build_context_abs '{u.build_context_abs}'. "
                    f"Fix build_context or the Dockerfile."),
                )

        # 2e. .dockerignore at the build context must not exclude a COPY source
        di_path = os.path.join(u.build_context_abs, ".dockerignore")
        if os.path.exists(di_path):
            with open(di_path, "r", encoding="utf-8") as f:
                di_patterns = [
                    ln.strip() for ln in f
                    if ln.strip() and not ln.strip().startswith("#")
                ]
            for s in srcs:
                if "*" in s or "?" in s:
                    continue
                for pat in di_patterns:
                    if fnmatch.fnmatch(s, pat) or fnmatch.fnmatch(os.path.basename(s), pat):
                        return (
                            False,
                            (f"[{u.package_name}] .dockerignore at "
                            f"'{u.build_context_abs}' excludes '{s}' needed by the "
                            f"Dockerfile (pattern '{pat}'). Remove it."),
                        )

    return True, report


def unwrap_task_output(report):
    """Return (pydantic_model, json_dict) from a CrewAI TaskOutput.

    - When output_json is set and the LLM emitted schema-valid JSON,
      `.pydantic` is populated.
    - When output_json is set but schema validation failed, `.pydantic`
      is None but `.json_dict` may be populated if the JSON was at least
      syntactically valid.
    - When neither is populated, the output was not valid JSON at all.
    """
    return (
        getattr(report, "pydantic", None),
        getattr(report, "json_dict", None),
    )

def valid_handoff_completeness(report: TaskOutput) -> tuple[bool, any]:
    model, json_dict = unwrap_task_output(report)
    data = model.model_dump() if model is not None else (json_dict or {})
    if not data:
        return False, (
            "Final message was not parseable as UXDesignOutput. Emit ONLY a "
            "JSON object matching the schema — no prose, no markdown fences."
        )

    screens = data.get("screens", [])
    if not screens:
        return False, "No screens defined."

    for screen in screens:
        if not screen.get("data_dependencies"):
            return (
                False,
                (f"Screen '{screen.get('name')}' has no data dependencies. "
                "Every screen must map to an API endpoint/event or explicitly "
                "declare 'static'."),
            )
        if not screen.get("platforms"):
            return False, f"Screen '{screen.get('name')}' has no target platforms."

    if not data.get("design_tokens_ref"):
        return False, "No design tokens reference."
    if not data.get("handoff_index"):
        return False, "No handoff index."

    return True, report

# backend_crew/crews/guardrails.py (or inline in the crew)

def validate_paths_resolve(base_path, manifest) -> str | None:
    for key in ("handoff_index", "tokens_file", "api_screen_map",
                "platform_mapping", "breakpoints", "accessibility", "design_brief"):
        v = manifest.get(key)
        if v and not os.path.isfile(os.path.join(base_path, v)):
            return f"{key}={v!r} does not resolve under base_path"
    return None

def validate_rn_app_root(base_path: str, rn_app_root: str) -> str | None:
    if rn_app_root in ("", "."):
        return None  # single project
    pkg_path = os.path.join(base_path, rn_app_root, "package.json")
    if not os.path.isfile(pkg_path):
        return None  # proposed path, developer will scaffold — allowed

    pkg = json.load(open(pkg_path))
    deps = pkg.get("dependencies", {})
    is_rn = "expo" in deps or "react-native" in deps
    is_web_only = (
        ("next" in deps or "vite" in deps or "react-dom" in deps
         or "react-scripts" in deps)
        and "expo" not in deps
    )
    if not is_rn or is_web_only:
        return (f"rn_app_root={rn_app_root!r} is not an RN app "
                f"(deps={list(deps)[:8]}). Re-classify.")
    return None
