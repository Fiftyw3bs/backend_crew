from crewai.mcp import MCPServerStdio, create_static_tool_filter


def git_mcp(env: dict) -> MCPServerStdio:
    """Return an Git MCP connection exposing only `tool_names`."""
    return MCPServerStdio(
        command="uvx",  # or "python" with ["-m", "mcp_server_git"]
        args=["mcp-server-git"],  # repo_path is passed per tool call
        env=env,
        tool_filter=create_static_tool_filter(
            allowed_tool_names=[
                "git_add",
                "git_commit",
                "git_status",
                "git_diff_unstaged",
                "git_diff_staged",
            ]
        ),
        cache_tools_list=True,
    )


developer = git_mcp(
    {
        "GIT_AUTHOR_NAME": "Developer",
        "GIT_AUTHOR_EMAIL": "developer@aoaddeola.io",
        "GIT_COMMITTER_NAME": "Aoaddeola Developer",
        "GIT_COMMITTER_EMAIL": "developer@aoaddeola.io",
    }
)

tester = git_mcp(
    {
        "GIT_AUTHOR_NAME": "Tester",
        "GIT_AUTHOR_EMAIL": "Tester@aoaddeola.io",
        "GIT_COMMITTER_NAME": "Aoaddeola Tester",
        "GIT_COMMITTER_EMAIL": "Tester@aoaddeola.io",
    }
)