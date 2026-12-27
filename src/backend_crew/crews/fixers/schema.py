"""Fixer pipeline — shared schemas for collector / fixer / aggregate.

Three report families:

  *_CollectReport          — one per phase, produced by the collector crew.
                             Lists every issue grouped by workspace.
  *_FixWorkspaceReport     — one per workspace, produced by a dynamic
                             *_fix_workspace_task. Scoped to that workspace.
  *_FixReport (aggregate)  — one per phase, produced by the aggregate task.
                             Same shape as the original single-crew report.

`CleanupReport` is unchanged.
"""
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Shared building blocks
# ---------------------------------------------------------------------------

class WorkspaceIssue(BaseModel):
    """A single issue attributed to a workspace (or project root = '.')."""
    workspace: str
    file: Optional[str] = None
    rule: Optional[str] = None
    message: str
    severity: Literal["error", "warning"] = "error"
    line: Optional[int] = None
    column: Optional[int] = None
    kind: Optional[str] = None        # e.g. "missing_route", "token_drift"
    endpoint: Optional[str] = None    # for verify / api contract issues
    spec: Optional[str] = None        # UX spec path, when applicable
    related_files: list[str] = Field(default_factory=list)


class UXConformanceFailure(BaseModel):
    """Mirrors the verify guardrail's expected shape."""
    kind: str
    screen: Optional[str] = None
    component: Optional[str] = None
    endpoint: Optional[str] = None
    value: Optional[str] = None
    file: Optional[str] = None
    issue: Optional[str] = None


# ---------------------------------------------------------------------------
# Lint
# ---------------------------------------------------------------------------

class LintCollectReport(BaseModel):
    passed: bool = False
    issues: List[WorkspaceIssue] = Field(default_factory=list)
    workspaces_with_issues: List[str] = Field(default_factory=list)
    workspaces_clean: List[str] = Field(default_factory=list)
    iterations: int = 0
    note: Optional[str] = None


class LintFixWorkspaceReport(BaseModel):
    workspace: str
    passed: bool
    errors_fixed: List[str] = Field(default_factory=list)
    remaining_errors: List[str] = Field(default_factory=list)
    modified_files: List[str] = Field(default_factory=list)
    iterations: int = 0


class LintFixReport(BaseModel):
    """Aggregate — same shape as the original single-crew report."""
    passed: bool = False
    eslint_errors_fixed: List[str] = Field(default_factory=list)
    remaining_lint_errors: List[str] = Field(default_factory=list)
    modified_files: List[str] = Field(default_factory=list)
    iterations: int = 0
    note: Optional[str] = None


# ---------------------------------------------------------------------------
# Typecheck
# ---------------------------------------------------------------------------

class TypecheckCollectReport(BaseModel):
    passed: bool = False
    issues: List[WorkspaceIssue] = Field(default_factory=list)
    workspaces_with_issues: List[str] = Field(default_factory=list)
    workspaces_clean: List[str] = Field(default_factory=list)
    strategy: Optional[str] = None       # single | solution-refs | per-workspace
    iterations: int = 0
    note: Optional[str] = None


class TypecheckFixWorkspaceReport(BaseModel):
    workspace: str
    passed: bool
    language_errors_fixed: List[str] = Field(default_factory=list)
    module_errors_fixed: List[Dict[str, Any]] = Field(default_factory=list)
    peer_dep_fixes: List[Dict[str, Any]] = Field(default_factory=list)
    remaining_language_errors: List[str] = Field(default_factory=list)
    remaining_module_errors: List[str] = Field(default_factory=list)
    modified_files: List[str] = Field(default_factory=list)
    iterations: int = 0


class TypecheckFixReport(BaseModel):
    passed: bool = False
    language_errors_fixed: List[str] = Field(default_factory=list)
    remaining_language_errors: List[str] = Field(default_factory=list)
    modules_resolved: List[Dict[str, Any]] = Field(default_factory=list)
    remaining_module_errors: List[str] = Field(default_factory=list)
    peer_dep_fixes: List[Dict[str, Any]] = Field(default_factory=list)
    duplicate_react_instances: int = 0
    modified_files: List[str] = Field(default_factory=list)
    iterations: int = 0
    note: Optional[str] = None


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

class BuildCollectReport(BaseModel):
    passed: bool = False
    issues: List[WorkspaceIssue] = Field(default_factory=list)
    workspaces_with_issues: List[str] = Field(default_factory=list)
    workspaces_clean: List[str] = Field(default_factory=list)
    package_manager: Optional[str] = None
    build_command: Optional[str] = None
    orchestrator: Optional[str] = None
    workspace_layout: Optional[str] = None
    iterations: int = 0
    note: Optional[str] = None


class BuildFixWorkspaceReport(BaseModel):
    workspace: str
    passed: bool
    build_errors_fixed: List[str] = Field(default_factory=list)
    remaining_build_errors: List[str] = Field(default_factory=list)
    modified_files: List[str] = Field(default_factory=list)
    iterations: int = 0


class BuildFixReport(BaseModel):
    passed: bool = False
    package_manager: Optional[str] = None
    build_command: Optional[str] = None
    orchestrator: Optional[str] = None
    workspace_layout: Optional[str] = None
    framework: Optional[str] = None
    expo_sdk_version: Optional[str] = None
    platforms_built: List[str] = Field(default_factory=list)
    platforms_failed: List[str] = Field(default_factory=list)
    native_binary_build: Optional[str] = None
    build_errors_fixed: List[str] = Field(default_factory=list)
    remaining_build_errors: List[str] = Field(default_factory=list)
    modified_files: List[str] = Field(default_factory=list)
    iterations: int = 0
    note: Optional[str] = None


# ---------------------------------------------------------------------------
# Verify
# ---------------------------------------------------------------------------

class VerifyCollectReport(BaseModel):
    passed: bool = False
    issues: List[WorkspaceIssue] = Field(default_factory=list)
    workspaces_with_issues: List[str] = Field(default_factory=list)
    workspaces_clean: List[str] = Field(default_factory=list)
    browser_strategy: Optional[str] = None
    backend_strategy: Optional[str] = None
    iterations: int = 0
    note: Optional[str] = None


class VerifyFixWorkspaceReport(BaseModel):
    workspace: str
    passed: bool
    tests_fixed: List[str] = Field(default_factory=list)
    remaining_failures: List[str] = Field(default_factory=list)
    ux_conformance_fixed: List[str] = Field(default_factory=list)
    ux_conformance_failures: List[UXConformanceFailure] = Field(default_factory=list)
    env_vars_required: List[str] = Field(default_factory=list)
    modified_files: List[str] = Field(default_factory=list)
    iterations: int = 0


class VerifyFixReport(BaseModel):
    passed: bool = False
    ux_conformance_passed: bool = False
    tests_run: int = 0
    iterations: int = 0
    verify_strategy: Optional[str] = None
    browser_strategy: Optional[str] = None
    backend_strategy: Optional[str] = None
    backend_routes_tested: int = 0
    device_platform: Optional[str] = None
    device_model: Optional[str] = None
    screens_visited: int = 0
    screens_failed: int = 0
    tests_fixed: List[str] = Field(default_factory=list)
    remaining_failures: List[str] = Field(default_factory=list)
    ux_conformance_fixed: List[str] = Field(default_factory=list)
    ux_conformance_failures: List[UXConformanceFailure] = Field(default_factory=list)
    env_vars_required: List[str] = Field(default_factory=list)
    modified_files: List[str] = Field(default_factory=list)
    note: Optional[str] = None


# ---------------------------------------------------------------------------
# Cleanup
# ---------------------------------------------------------------------------

class CleanupReport(BaseModel):
    stopped: bool
    container_id: Optional[str] = None
    note: Optional[str] = None
