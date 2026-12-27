from crewai.mcp import MCPServerStdio, create_static_tool_filter


def codegraph_mcp(path: str) -> MCPServerStdio:
    return MCPServerStdio(
        command="codegraph",  # or "python" with ["-m", "mcp_server_git"]
        args=["serve", "--mcp", "--path", path],  # repo_path is passed per tool call
        tool_filter=create_static_tool_filter(
            allowed_tool_names=[
                "codegraph_explore",
            ]
        ),
        cache_tools_list=True,
    )
