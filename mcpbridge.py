"""Connect configured MCP servers and publish their tools in Atlas's registry.

Server definitions and discovered schemas live in gitignored data/. Stdio
commands are argv, never a shell. Secrets are inherited from the environment.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

import config
import providers

SERVERS = config.ROOT_DATA / "mcp_servers.json"
CACHE = config.ROOT_DATA / "mcp_tools.json"
NAME = re.compile(r"^[a-z][a-z0-9_]{1,30}$")


def _read(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def servers() -> dict:
    return _read(SERVERS)


def catalog() -> dict:
    return _read(CACHE)


def validate(name: str, transport: str, target: str, args: list[str]) -> dict:
    name = str(name or "").strip().lower()
    transport = str(transport or "").strip().lower()
    target = str(target or "").strip()
    if not NAME.fullmatch(name):
        raise ValueError("server name must be 2-31 lowercase letters, digits or underscores")
    if transport not in {"stdio", "http"}:
        raise ValueError("transport must be stdio or http")
    if not target or any(char in target for char in "\r\n\x00"):
        raise ValueError("enter a command or URL")
    if transport == "http":
        parsed = urlparse(target)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username:
            raise ValueError("enter an http(s) MCP endpoint")
        if args:
            raise ValueError("HTTP servers do not use command arguments")
        return {"transport": transport, "url": target}
    if "/" in target and not Path(target).is_absolute():
        raise ValueError("use an executable name or absolute command path")
    if not isinstance(args, list) or any(not isinstance(arg, str) or "\x00" in arg for arg in args):
        raise ValueError("arguments must be a list of strings")
    return {"transport": transport, "command": target, "args": args}


@asynccontextmanager
async def _session(server: dict):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.client.streamable_http import streamable_http_client

    if server["transport"] == "stdio":
        params = StdioServerParameters(
            command=server["command"], args=server.get("args", []), env=dict(os.environ),
            cwd=str(config.ROOT),
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session
    else:
        import httpx

        token = os.getenv(server.get("token_env", ""), "") if server.get("token_env") else ""
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        async with httpx.AsyncClient(headers=headers) as client:
            async with streamable_http_client(server["url"], http_client=client) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session


async def _discover(server: dict) -> list[dict]:
    async with _session(server) as session:
        found = []
        cursor = None
        while True:
            page = await session.list_tools(cursor=cursor)
            for tool in page.tools:
                found.append({"name": tool.name, "description": tool.description or "",
                              "schema": tool.inputSchema})
            cursor = page.nextCursor
            if not cursor or len(found) >= 100:
                return found[:100]


async def _invoke(server: dict, tool_name: str, arguments: dict) -> dict:
    async with _session(server) as session:
        result = await session.call_tool(tool_name, arguments)
        pieces = []
        for item in result.content:
            if getattr(item, "type", "") == "text":
                pieces.append(item.text)
            elif getattr(item, "type", "") == "resource_link":
                pieces.append(item.uri)
            else:
                pieces.append(f"[{getattr(item, 'type', 'content')}]")
        if result.structuredContent:
            pieces.append(json.dumps(result.structuredContent, ensure_ascii=False))
        return {"ok": not result.isError, "data": "\n".join(pieces)[:12000],
                "error": "MCP tool reported an error" if result.isError else None}


def connect(name: str, transport: str, target: str, args: list[str] | None = None,
            token: str = "") -> list[dict]:
    server = validate(name, transport, target, args or [])
    if token and transport == "http":
        server["token_env"] = providers.save_secret(
            f"ATLAS_MCP_{name.strip().upper()}_TOKEN", token)
    elif transport == "http":
        old = servers().get(name.strip().lower(), {})
        if old.get("token_env"):
            server["token_env"] = old["token_env"]
    tools = asyncio.run(asyncio.wait_for(_discover(server), timeout=20))
    name = name.strip().lower()
    entries = servers()
    entries[name] = server
    tools_by_server = catalog()
    tools_by_server[name] = tools
    _write(SERVERS, entries)
    _write(CACHE, tools_by_server)
    register_all()
    return tools


def remove(name: str) -> bool:
    entries = servers()
    if name not in entries:
        return False
    del entries[name]
    tools_by_server = catalog()
    tools_by_server.pop(name, None)
    _write(SERVERS, entries)
    _write(CACHE, tools_by_server)
    register_all()
    return True


def refresh(name: str) -> list[dict]:
    """Rediscover a configured server without discarding its last working schema on failure."""
    server = servers().get(name)
    if not server:
        raise ValueError(f"MCP server {name} is not configured")
    tools = asyncio.run(asyncio.wait_for(_discover(server), timeout=20))
    by_server = catalog()
    by_server[name] = tools
    _write(CACHE, by_server)
    register_all()
    return tools


def call(name: str, tool_name: str, arguments: dict) -> dict:
    server = servers().get(name)
    if not server:
        raise ValueError(f"MCP server {name} is no longer configured")
    return asyncio.run(asyncio.wait_for(_invoke(server, tool_name, arguments), timeout=90))


def register_all() -> None:
    import registry

    for tool_id, spec in list(registry._SPECS.items()):
        if spec.provider.startswith("mcp:"):
            del registry._SPECS[tool_id]
    configured = servers()
    for server_name, tools in catalog().items():
        if server_name not in configured:
            continue
        for tool in tools:
            tool_name = str(tool.get("name") or "")
            if not tool_name:
                continue
            tool_id = f"mcp_{server_name}_{re.sub(r'[^a-z0-9_]', '_', tool_name.lower())}"
            if tool_id in registry._SPECS:
                continue
            registry.register(registry.ToolSpec(
                id=tool_id,
                description=str(tool.get("description") or tool_name)[:260],
                parameters=tool.get("schema") or {"type": "object", "properties": {}},
                handler=lambda arguments, n=server_name, t=tool_name: call(n, t, arguments),
                category="mcp", provider=f"mcp:{server_name}",
            ))
