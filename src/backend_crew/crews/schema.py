# schema.py
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any

class Event(BaseModel):
    name: str = Field(..., description="Name of the domain event")
    publisher: str = Field(..., description="Service that publishes the event")
    consumers: List[str] = Field(..., description="Services that consume the event")

class ArchitectureDesign(BaseModel):
    """Output from the Architect agent: high-level design document."""
    title: str = Field(..., description="Title of the design document")
    overview: str = Field(..., description="Summary of the architecture")
    services: List[dict] = Field(..., description="List of microservices with their responsibilities")
    events: List[Event] = Field(..., description="List of domain events with their publishers/consumers")
    data_stores: List[dict] = Field(..., description="Databases per service and their schemas")
    diagrams: Optional[List[str]] = Field(None, description="Paths to text-based architecture diagrams")
    decisions: List[str] = Field(..., description="Key architectural decisions (ADRs)")

class ServiceFile(BaseModel):
    """Represents a single file to be created for a service."""
    path: str = Field(..., description="Relative path of the file within the project")
    content: str = Field(..., description="Full content to write to the file")

class ServiceImplementation(BaseModel):
    """Output from a Developer agent: implementation details for one service."""
    service_name: str = Field(..., description="Name of the implemented service")
    files: List[ServiceFile] = Field(..., description="List of file paths for this service and their content")
    dependencies: List[str] = Field(..., description="NPM packages or other dependencies")
    rabbitmq_exchanges: List[str] = Field(..., description="Exchanges declared by this service")
    rabbitmq_queues: List[str] = Field(..., description="Queues bound by this service")
    events_published: List[str] = Field(..., description="Events this service publishes")
    events_subscribed: List[str] = Field(..., description="Events this service consumes")

class DevelopmentImplementation(BaseModel):
    """Container for all service implementations."""
    services: List[ServiceImplementation]

class DevelopmentFilesImplementation(BaseModel):
    files: List[ServiceFile]   # required
    dependencies: List[str]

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