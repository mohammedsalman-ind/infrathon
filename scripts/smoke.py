"""Exercise each CLI-generated server as a real MCP client."""

import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from scripts.workflow import expected_tools, server_path, service_url


async def smoke(live: bool = False) -> None:
    checks = {
        "hrms": ("list_exits", {"days_back": 30}, "employee_id"),
        "itdesk": ("list_assets", {"status": "assigned", "limit": 1}, "asset_tag"),
    }
    for project, (read_name, args, key) in checks.items():
        path = server_path(project)
        if not path.is_file():
            raise RuntimeError(f"Generate {project} MCP before the smoke test.")
        params = StdioServerParameters(
            command=sys.executable, args=[str(path)],
            env={**os.environ, "ENDPOINT_BASE_URL": service_url(project).rstrip("/")},
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                inventory = await session.list_tools()
                tools = {tool.name: tool for tool in inventory.tools}
                expected = set(expected_tools(project, live).values())
                if set(tools) != expected:
                    raise RuntimeError(f"{project} MCP inventory {sorted(tools)} did not match {sorted(expected)}.")
                actual_args = set(tools[read_name].inputSchema.get("properties", {}))
                if not set(args) <= actual_args:
                    raise RuntimeError(f"{project} read tool {read_name} is missing its filters.")
                result = await session.call_tool(read_name, args)
                texts = [item.text for item in result.content if item.type == "text"]
                if result.isError or key not in "\n".join(texts) + str(result.structuredContent):
                    raise RuntimeError(f"{project} MCP read {read_name} did not return {key}.")
                print(f"{project.upper()} stdio smoke passed, {len(tools)} tools, {read_name} returned {key}.")
