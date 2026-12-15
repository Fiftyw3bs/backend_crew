# schema.py
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator


class Event(BaseModel):
    name: str = Field(..., description="Name of the domain event")
    publisher: str = Field(..., description="Service that publishes the event")
    consumers: List[str] = Field(..., description="Services that consume the event")

class ServiceSpec(BaseModel):
    name: str = Field(..., description="Service name, e.g. 'order-service'")
    responsibility: str = Field(..., description="What this service owns")

class ArchitectureDesign(BaseModel):
    title: str
    overview: str
    services: List[ServiceSpec] = Field(..., min_length=1)
    events: List[Event] = Field(..., min_length=1)
    data_stores: List[dict]
    diagrams: Optional[List[str]] = None
    decisions: List[str] = Field(..., min_length=1)
    req_ids: List[str]

    @field_validator("services")
    @classmethod
    def services_have_names(cls, v):
        for s in v:
            if not s.name.strip():
                raise ValueError("Service name is empty")
        return v

class ServiceFile(BaseModel):
    """Represents a single file to be created for a service."""
    path: str = Field(..., description="Relative path of the file within the project")
    content: str = Field(..., description="Full content to write to the file")

class ServiceImplementation(BaseModel):
    """Output from a Developer agent: implementation details for one service."""
    service_name: str = Field(..., description="Name of the implemented service")
    files: List[str] = Field(..., description="List of file paths for this service")
    dependencies: List[str] = Field(..., description="NPM packages or other dependencies")
    rabbitmq_exchanges: List[str] = Field(..., description="Exchanges declared by this service")
    rabbitmq_queues: List[str] = Field(..., description="Queues bound by this service")
    events_published: List[str] = Field(..., description="Events this service publishes")
    events_subscribed: List[str] = Field(..., description="Events this service consumes")

class DevelopmentImplementation(BaseModel):
    """Container for all service implementations."""
    services: List[ServiceImplementation]

class TestReport(BaseModel):
    """Output from a Tester agent: test results and coverage."""
    service_name: str = Field(..., description="Service that was tested")
    test_suites: List[Dict[str, Any]] = Field(..., description="Details of each test suite")
    total_tests: int = Field(..., description="Number of tests run")
    passed: int = Field(..., description="Tests passed")
    failed: int = Field(..., description="Tests failed")
    coverage: float = Field(..., ge=0, le=100, description="Code coverage percentage")
    issues_found: List[str] = Field(..., description="Bugs or issues discovered")
    recommendations: List[str] = Field(..., description="Suggestions for improvement")

class Comment(BaseModel):
    line: int
    message: str
    severity: Optional[str] = "info"

class CodeReview(BaseModel):
    """Output from a Code Reviewer agent: review comments and approval status."""
    service_name: str = Field(..., description="Service reviewed")
    reviewed_files: List[str] = Field(..., description="Files that were reviewed")
    comments: List[Comment] = Field(..., description="Line-specific or general comments")
    security_concerns: List[str] = Field(..., description="Potential security issues")
    performance_concerns: List[str] = Field(..., description="Potential performance bottlenecks")
    style_violations: List[str] = Field(..., description="Coding standard violations")
    approval_status: str = Field(..., pattern="^(approved|changes_requested)$")
    summary: str = Field(..., description="Overall review summary")

class DeploymentConfig(BaseModel):
    """Output from a DevOps agent: deployment manifests and configuration."""
    service_name: str = Field(..., description="Service being deployed")
    dockerfile: str = Field(..., description="Content of Dockerfile")
    kubernetes_deployment: Dict[str, Any] = Field(..., description="K8s Deployment YAML as dict")
    kubernetes_service: Dict[str, Any] = Field(..., description="K8s Service YAML as dict")
    helm_chart: Optional[Dict[str, Any]] = Field(None, description="Helm chart values if used")
    ci_cd_pipeline: str = Field(..., description="CI/CD configuration (e.g., GitHub Actions YAML)")

class TestImplementation(BaseModel):
    """Output from a Tester agent: generated test code and test configuration for a service."""
    service_name: str = Field(..., description="Name of the service being tested")
    test_files: List[str] = Field(..., description="List of file paths within the project")
    test_frameworks: List[str] = Field(..., description="Testing frameworks used (e.g., Jest, Mocha)")
    dependencies: List[str] = Field(..., description="Test-related dependencies (e.g., jest, supertest)")
    test_commands: List[str] = Field(..., description="Commands to run the tests")
    test_suites_description: List[Dict[str, Any]] = Field(..., description="High-level description of test suites and what they cover")

class AcceptanceCriterion(BaseModel):
    """One testable criterion in Given/When/Then form."""
    given: str = Field(..., description="Precondition or context")
    when: str = Field(..., description="Action or trigger")
    then: str = Field(..., description="Expected observable outcome")

    def as_gherkin(self) -> str:
        return f"Given {self.given}, when {self.when}, then {self.then}."


class Requirement(BaseModel):
    """A single numbered requirement. The req_id is the traceability anchor."""
    req_id: str = Field(..., pattern=r"^REQ-\d{3,}$",
                        description="Stable identifier, e.g. REQ-001")
    title: str = Field(..., min_length=5, max_length=120)
    statement: str = Field(..., min_length=20,
                           description="The requirement in EARS form: "
                                       "'WHERE <context>, THE SYSTEM SHALL <response>'")
    priority: str = Field(..., pattern=r"^(P0|P1|P2|P3)$")
    acceptance_criteria: List[AcceptanceCriterion] = Field(
        ..., min_length=1, max_length=8,
        description="1-8 testable criteria. Every requirement must be verifiable.",
    )
    source: str = Field(..., description="Where this came from: 'user request', "
                                         "'architecture.md', 'existing code', etc.")

    @field_validator("statement")
    @classmethod
    def ears_form(cls, v: str) -> str:
        upper = v.upper()
        if "SHALL" not in upper:
            raise ValueError("Requirement statement must contain 'SHALL' (EARS form)")
        return v


class OutOfScopeItem(BaseModel):
    item: str = Field(..., description="What is explicitly NOT being built")
    reason: str = Field(..., description="Why it is excluded")


class ProductRequirementsDocument(BaseModel):
    """Output contract for RequirementsEngineerCrew. Consumed by Architect and EM."""
    title: str
    problem_statement: str = Field(..., min_length=30)
    target_users: List[str] = Field(..., min_length=1)
    requirements: List[Requirement] = Field(..., min_length=1)
    out_of_scope: List[OutOfScopeItem] = Field(
        ..., min_length=1,
        description="At least one explicit exclusion. This is what stops scope creep.",
    )
    constraints: List[str] = Field(default_factory=list,
                                   description="Technical, budget, timeline constraints")
    open_questions: List[str] = Field(
        default_factory=list,
        description="Unresolved questions. Non-empty means the PRD needs revision.",
    )

    @field_validator("requirements")
    @classmethod
    def unique_ids(cls, v: List[Requirement]) -> List[Requirement]:
        ids = [r.req_id for r in v]
        if len(ids) != len(set(ids)):
            raise ValueError("Requirement req_id values must be unique")
        return v


"""Pydantic schemas for the frontend developer crew."""
# ---------------------------------------------------------------------------
# Shared with backend crew
# ---------------------------------------------------------------------------
class PackageFixReport(BaseModel):
    passed: bool
    modules_resolved: List[dict]
    modified_files: List[str]
    iterations: int
    commit_id: Optional[str] = None


class TsconfigFixReport(BaseModel):
    passed: bool
    language_errors_fixed: List[str]
    remaining_module_errors: List[str]
    modified_files: List[str]
    iterations: int


class LintFixReport(BaseModel):
    passed: bool
    eslint_errors_fixed: List[str]
    remaining_lint_errors: List[str]
    modified_files: List[str]
    iterations: int


class VerifyFixReport(BaseModel):
    passed: bool
    tests_run: int = 0
    tests_fixed: List[str] = Field(default_factory=list)
    remaining_failures: List[str] = Field(default_factory=list)
    env_vars_required: List[str] = Field(default_factory=list)
    browser_strategy: Optional[str] = None  # "playwright" | "puppeteer" | "curl+jsdom"
    modified_files: List[str] = Field(default_factory=list)
    iterations: int = 0


# ---------------------------------------------------------------------------
# Frontend-specific implementation schema
# ---------------------------------------------------------------------------
class ComponentRef(BaseModel):
    name: str
    path: str
    props: List[str] = Field(default_factory=list)
    exports: List[str] = Field(default_factory=list)


class RouteRef(BaseModel):
    path: str
    component: str
    layout: Optional[str] = None
    auth_required: bool = False
    lazy: bool = True


class StateStore(BaseModel):
    name: str
    path: str
    pattern: str  # zustand | redux | context | tanstack-query | jotai
    slices: List[str] = Field(default_factory=list)


class ApiClientRef(BaseModel):
    name: str
    path: str
    endpoints: List[str] = Field(default_factory=list)


class FrontendImplementation(BaseModel):
    framework: str = Field(description="react-vite | next-app | next-pages | remix | astro-react")
    package_manager: Optional[str] = None
    components: List[ComponentRef] = Field(default_factory=list)
    routes: List[RouteRef] = Field(default_factory=list)
    state_stores: List[StateStore] = Field(default_factory=list)
    api_clients: List[ApiClientRef] = Field(default_factory=list)
    hooks: List[str] = Field(default_factory=list)
    styles: Dict[str, Any] = Field(default_factory=dict)
    dependencies: List[Dict[str, str]] = Field(default_factory=list)
    env_vars_required: List[str] = Field(default_factory=list)


class BuildFixReport(BaseModel):
    passed: bool
    package_manager: Optional[str] = None
    build_command: Optional[str] = None
    orchestrator: Optional[str] = None
    workspace_layout: Optional[str] = None
    build_errors_fixed: List[str] = Field(default_factory=list)
    remaining_build_errors: List[str] = Field(default_factory=list)
    modified_files: List[str] = Field(default_factory=list)
    iterations: int = 0
    implementation: Optional[FrontendImplementation] = None
    tsconfig_fix_report: Optional[PackageFixReport] = None
    package_fix_report: Optional[PackageFixReport] = None



# ---------------------------------------------------------------------------
# React Native-specific models
# ---------------------------------------------------------------------------
class ScreenRef(BaseModel):
    name: str
    path: str
    route_name: str                                   # navigator route name
    navigator: Optional[str] = None                   # "(tabs)", "root-stack", etc.
    params: List[str] = Field(default_factory=list)
    platform_specific: bool = False                   # has .ios.tsx/.android.tsx siblings


class NavigatorRef(BaseModel):
    name: str
    type: str                                         # native-stack | bottom-tabs | drawer | expo-router-stack
    screens: List[str] = Field(default_factory=list)


class NativeModuleRef(BaseModel):
    name: str
    purpose: str
    autolinked: bool = True


class PermissionRef(BaseModel):
    platform: str                                     # ios | android
    key: str                                          # NSCameraUsageDescription | CAMERA
    description: Optional[str] = None


class ReactNativeImplementation(BaseModel):
    framework: str                                    # "expo" | "bare-rn"
    expo_sdk_version: Optional[str] = None
    router: str                                       # "expo-router" | "react-navigation"
    platforms: List[str] = Field(default_factory=lambda: ["ios", "android"])
    entry_point: str                                  # "index.js" | "app/_layout.tsx"
    package_manager: Optional[str] = None
    screens: List[ScreenRef] = Field(default_factory=list)
    navigators: List[NavigatorRef] = Field(default_factory=list)
    components: List[dict] = Field(default_factory=list)   # same shape as web ComponentRef
    state_stores: List[dict] = Field(default_factory=list) # same shape as web StateStore
    api_clients: List[dict] = Field(default_factory=list)  # same shape as web ApiClientRef
    hooks: List[str] = Field(default_factory=list)
    styles: Dict[str, Any] = Field(default_factory=dict)
    native_modules: List[NativeModuleRef] = Field(default_factory=list)
    permissions: List[PermissionRef] = Field(default_factory=list)
    dependencies: List[Dict[str, str]] = Field(default_factory=list)
    env_vars_required: List[str] = Field(default_factory=list)


class RNBuildFixReport(BaseModel):
    passed: bool
    framework: str                                    # expo | bare-rn
    package_manager: Optional[str] = None
    build_command: Optional[str] = None
    bundle_commands: List[str] = Field(default_factory=list)   # actual commands used per platform
    platforms_built: List[str] = Field(default_factory=list)
    orchestrator: Optional[str] = None
    workspace_layout: Optional[str] = None
    build_errors_fixed: List[str] = Field(default_factory=list)
    remaining_build_errors: List[str] = Field(default_factory=list)
    modified_files: List[str] = Field(default_factory=list)
    iterations: int = 0
    implementation: Optional[ReactNativeImplementation] = None
    tsconfig_fix_report: Optional[PackageFixReport] = None
    package_fix_report: Optional[PackageFixReport] = None
    native_binary_build: str = "out-of-scope"         # never "passed" in sandbox


# backend_crew/crews/schema.py  (append / replace the existing RNVerifyFixReport)

class RNVerifyFixReport(BaseModel):
    passed: bool
    verify_strategy: str
    # one of:
    #   "device+native"       → mobile-mcp drove a simulator/emulator
    #   "device+cloud"        → mobile-mcp used a Mobile Next Cloud device
    #   "jest+bundle-server"  → fallback (no device reachable)
    #   "bundle-only"         → last resort
    #   "web-proxy"           → react-native-web via Playwright (optional additive)

    # --- native-device fields (populated only when verify_strategy starts with "device") ---
    device_id: Optional[str] = None
    device_platform: Optional[str] = None          # "ios" | "android"
    device_model: Optional[str] = None
    app_launched: bool = False
    screens_visited: List[str] = Field(default_factory=list)
    screens_failed: List[str] = Field(default_factory=list)
    elements_interacted: int = 0
    console_errors: List[str] = Field(default_factory=list)
    crash_reports: List[str] = Field(default_factory=list)
    screenshots_saved: List[str] = Field(default_factory=list)

    # --- existing fallback fields (still populated when falling back) ---
    jest_tests_run: int = 0
    jest_tests_passed: int = 0
    bundle_urls_checked: List[str] = Field(default_factory=list)
    env_vars_required: List[str] = Field(default_factory=list)
    remaining_failures: List[str] = Field(default_factory=list)
    modified_files: List[str] = Field(default_factory=list)
    iterations: int = 0


# ============================================================================
# Devops models
# ============================================================================

class DeployableUnit(BaseModel):
    package_name: str
    package_path: str                    # monorepo-relative, e.g. "services/gateway"
    dockerfile: str                      # relative to build_context_abs
    build_context: str                   # monorepo-relative, "." or "services/gateway"
    build_context_abs: str               # ABSOLUTE path on host; verified by guardrail
    image_name: str
    tag: str
    is_new: bool
    manifest_paths: List[str] = Field(default_factory=list)
    service_port: Optional[int] = None
    workspace_aware: bool = False        # True if Dockerfile COPYs workspace lockfile/paths


class ArtifactGenerationReport(BaseModel):
    deployable_units: List[DeployableUnit]
    generated_files: List[str] = Field(default_factory=list)
    reused_files: List[str] = Field(default_factory=list)
    errors: List[str] = Field(default_factory=list)


class BuiltImage(BaseModel):
    package_name: str
    image_ref: str                         # "name:tag"
    success: bool
    log: str = ""


class BuildReport(BaseModel):
    images: List[BuiltImage]
    all_success: bool
    errors: List[str] = Field(default_factory=list)


class DeployedResource(BaseModel):
    package_name: str
    kind: str
    name: str
    namespace: str


class DeploymentReport(BaseModel):
    success: bool
    deployed_resources: List[DeployedResource] = Field(default_factory=list)
    namespaces: List[str] = Field(default_factory=list)
    errors: List[str] = Field(default_factory=list)


# ============================================================================
# UX models
# ============================================================================

class ScreenSpec(BaseModel):
    name: str
    route: str
    platforms: List[Literal["web", "ios", "android"]]
    purpose: str
    req_id: str
    data_dependencies: List[str] = Field(
        description="API endpoints or domain events this screen consumes"
    )
    components: List[str]


class UXDesignOutput(BaseModel):
    title: str
    overview: str
    design_principles: List[str]
    screens: List[ScreenSpec]
    design_tokens_ref: str
    component_groups: List[str]
    accessibility_target: Literal["WCAG 2.2 AA", "WCAG 2.2 AAA"]
    platform_targets: List[Literal["web", "ios", "android"]]
    handoff_index: str
    open_questions: List[str] = []
    decisions: List[str] = []


# ============================================================================
# Frontend developer models
# ============================================================================


class ComponentSpec(BaseModel):
    name: str
    path: str
    props: List[str] = []
    exports: List[str] = []
    # NEW:
    brief: Optional[str] = None          # e.g. "ux/05-components/button.md"
    states: List[str] = []               # rest/hover/active/focus-visible/disabled/loading/error

class RouteSpec(BaseModel):
    path: str                                   # URL route
    component: str
    file: Optional[str] = None                  # e.g. "apps/web/src/pages/DashboardPage.tsx"
    layout: Optional[str] = None
    auth_required: bool = False
    lazy: bool = False
    screen_spec: Optional[str] = None           # e.g. "ux/07-screens/dashboard.md"

class OpenQuestion(BaseModel):
    kind: str                                   # multiple_react_apps | no_react_app_detected | shared_package_strategy | ...
    detail: str

class APIClientSpec(BaseModel):
    name: str
    path: str
    endpoints: List[str] = []
    # NEW:
    screen_bindings: List[str] = []      # routes whose data-binding table uses this client

class ArchitectureGap(BaseModel):
    screen: str
    endpoint: str
    reason: str

class FrontendImplementation(BaseModel):
    framework: str
    package_manager: str                        # npm | pnpm | yarn | bun
    # NEW — layout contract:
    workspace_layout: str                       # single | workspaces | nx | turbo | lerna | pnpm-workspaces | project-references
    app_package: str = "."                      # "." for single; e.g. "apps/web" for monorepo
    tokens_destination: Optional[str] = None    # e.g. "apps/web/tailwind.config.ts"

    components: List[ComponentSpec] = []
    routes: List[RouteSpec] = []
    state_stores: List[Any] = []
    api_clients: List[APIClientSpec] = []
    hooks: List[str] = []
    styles: Dict[str, Any] = {}
    dependencies: List[Dict[str, str]] = []
    env_vars_required: List[str] = []

    # UX contract (from prior refactor):
    ux_handoff_present: bool = False
    tokens_source: Optional[str] = None
    breakpoints: Optional[Dict[str, str]] = None
    accessibility_fixes_applied: List[str] = []
    architecture_gaps: List[ArchitectureGap] = []

    # NEW:
    open_questions: List[OpenQuestion] = []

class UXConformanceFailure(BaseModel):
    kind: str            # missing_route | missing_state | token_drift | missing_binding | a11y_violation | orphaned_gap
    screen: Optional[str] = None
    component: Optional[str] = None
    endpoint: Optional[str] = None
    value: Optional[str] = None
    file: Optional[str] = None
    issue: Optional[str] = None

class VerifyFixReport(BaseModel):
    passed: bool
    tests_run: int = 0
    tests_fixed: List[str] = []
    remaining_failures: List[str] = []
    env_vars_required: List[str] = []
    browser_strategy: Optional[str] = None
    modified_files: List[str] = []
    iterations: int = 0
    # NEW:
    ux_conformance_passed: bool = True
    ux_conformance_fixed: List[str] = []
    ux_conformance_failures: List[UXConformanceFailure] = []