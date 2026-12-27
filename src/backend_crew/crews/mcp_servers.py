# mcp_servers.py
import os

from crewai.mcp import MCPServerStdio
from crewai.mcp.filters import create_static_tool_filter

_OPENPROJECT_ENV = {
    "OPENPROJECT_URL": os.environ["OPENPROJECT_URL"],
    "OPENPROJECT_API_KEY": os.environ["OPENPROJECT_API_KEY"],
}


def openproject_mcp(tool_names: list[str]) -> MCPServerStdio:
    """Return an OpenProject MCP connection exposing only `tool_names`."""
    return MCPServerStdio(
        command="uvx",
        args=["openproject-mcp-server"],
        env=_OPENPROJECT_ENV,
        tool_filter=create_static_tool_filter(allowed_tool_names=tool_names),
        cache_tools_list=True,
    )


# Role-specific surfaces
BA_TOOLS = [
    "create_work_package",
    "update_work_package",
    "list_work_packages",
    "get_project",
    "create_project",
    "list_types",
    "list_statuses",
]

DEVELOPER_TOOLS = [
    "get_work_package",
    "update_work_package",
    "add_work_package_comment",
    "list_work_package_activities",
    "list_work_packages",
]

REVIEWER_TOOLS = [
    "get_work_package",
    "list_work_packages",
    "update_work_package",
    "add_work_package_comment",
]

READ_ONLY_TOOLS = ["get_work_package"]


EM_TOOLS = [
    "get_project",
    "list_projects",  # recovery path when get_project 404s
    "create_project",
    "list_types",
    "list_statuses",
    "list_work_packages",
    "create_work_package",
    "update_work_package",
]

