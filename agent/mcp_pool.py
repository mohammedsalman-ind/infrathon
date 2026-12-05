"""Open a fresh official SDK connection to each generated server per question."""

from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
import json
import re
import sys
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .config import Settings
from .policy import Classification, cache_methods, classify, source_methods


_SCHEMA_CHILD_MAPS = {"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"}
_SCHEMA_VALUES = {"default", "const", "enum", "examples"}


def _lean_schema(schema: Any) -> Any:
    if isinstance(schema, list):
        return [_lean_schema(child) for child in schema]
    if not isinstance(schema, dict):
        return schema
    lean = {}
    for key, value in schema.items():
        if key in {"title", "$comment"}:
            continue
        if key in _SCHEMA_CHILD_MAPS:
            lean[key] = {name: _lean_schema(child) for name, child in value.items()}
        elif key in _SCHEMA_VALUES:
            lean[key] = value
        else:
            lean[key] = _lean_schema(value)
    return lean


@dataclass(frozen=True)
class Tool:
    name: str
    original_name: str
    system: str
    description: str
    schema: dict
    classification: Classification

    def llm_spec(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                # Full generated documentation remains in tools_snapshot. A
                # concise purpose plus the unchanged schema is enough per turn.
                "description": self.description.split(". ", 1)[0].rstrip(".") + ".",
                "parameters": _lean_schema(self.schema),
            },
        }


class ToolError(RuntimeError):
    """A tool was unavailable or returned an error."""


def _mcp_payload(result: Any) -> Any:
    structured = getattr(result, "structuredContent", None)
    if structured is not None:
        if isinstance(structured, dict) and set(structured) == {"result"}:
            return structured["result"]
        return structured

    content = []
    for block in result.content:
        if getattr(block, "type", None) == "text":
            try:
                content.append(json.loads(block.text))
            except ValueError:
                content.append(block.text)
    if len(content) == 1:
        return content[0]
    return content


@dataclass
class MCPPool:
    tools: dict[str, Tool] = field(default_factory=dict)
    sessions: dict[str, ClientSession] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    async def call(self, tool: Tool, arguments: dict) -> Any:
        result = await self.sessions[tool.system].call_tool(tool.original_name, arguments=arguments)
        payload = _mcp_payload(result)
        if result.isError:
            raise ToolError(str(payload))
        if isinstance(payload, dict) and tool.original_name.startswith("list_"):
            # FastMCP encodes a one-element unstructured list as one text block.
            return [payload]
        return payload


@asynccontextmanager
async def open_pool(settings: Settings):
    pool = MCPPool()
    async with AsyncExitStack() as stack:
        for backend in settings.backends:
            if not backend.server_path.is_file():
                pool.problems.append(f"{backend.system.upper()} generated MCP server is missing. Run build-mcp.")
                continue
            parameters = StdioServerParameters(
                command=sys.executable,
                args=[str(backend.server_path)],
                cwd=backend.server_path.parent,
                env={"ENDPOINT_BASE_URL": backend.url},
            )
            source = source_methods(backend.server_path)
            cache = cache_methods(backend.surface_path)
            try:
                async with AsyncExitStack() as connection:
                    read, write = await connection.enter_async_context(stdio_client(parameters))
                    session = await connection.enter_async_context(ClientSession(read, write))
                    await session.initialize()
                    cursor = None
                    tools = {}
                    while True:
                        page = await session.list_tools(cursor=cursor)
                        for item in page.tools:
                            name = f"{backend.system}__{re.sub(r'[^a-zA-Z0-9_-]', '_', item.name)}"[:64]
                            if name in tools:
                                pool.problems.append(f"Tool name collision for {name}.")
                                continue
                            policy = classify(item.name, source.get(item.name), cache.get(item.name))
                            if policy.warning:
                                pool.problems.append(policy.warning)
                            tools[name] = Tool(
                                name, item.name, backend.system, item.description or item.name,
                                item.inputSchema, policy,
                            )
                        cursor = page.nextCursor
                        if not cursor:
                            break
                    pool.tools.update(tools)
                    pool.sessions[backend.system] = session
                    stack.push_async_callback(connection.pop_all().aclose)
            except Exception as exc:
                pool.problems.append(f"{backend.system.upper()} MCP initialization failed ({type(exc).__name__}).")
        yield pool
