# schema.py
from typing import Any, Dict, List, Optional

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