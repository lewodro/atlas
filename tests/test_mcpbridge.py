"""A configured MCP server exposes a real callable Atlas tool."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import mcpbridge  # noqa: E402
import providers  # noqa: E402
import registry  # noqa: E402


SERVER = '''from mcp.server.fastmcp import FastMCP
mcp = FastMCP("Atlas test")
@mcp.tool()
def echo(message: str) -> str:
    """Echo a message."""
    return "echo: " + message
if __name__ == "__main__":
    mcp.run(transport="stdio")
'''

HTTP_SERVER = '''import sys
from mcp.server.fastmcp import FastMCP
mcp = FastMCP("Atlas HTTP test", host="127.0.0.1", port=int(sys.argv[1]))
@mcp.tool()
def echo(message: str) -> str:
    """Echo a message."""
    return "http: " + message
mcp.run(transport="streamable-http")
'''


class MCPBridge(unittest.TestCase):
    def test_streamable_http_discovery_and_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "http_server.py"
            script.write_text(HTTP_SERVER)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            process = subprocess.Popen(
                [sys.executable, str(script), str(port)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            try:
                for _ in range(50):
                    with socket.socket() as sock:
                        if sock.connect_ex(("127.0.0.1", port)) == 0:
                            break
                    time.sleep(0.1)
                else:
                    self.fail("MCP HTTP test server did not start")
                with patch.object(mcpbridge, "SERVERS", root / "servers.json"), \
                     patch.object(mcpbridge, "CACHE", root / "tools.json"), \
                     patch.object(registry, "_SPECS", dict(registry._SPECS)), \
                     patch.object(registry, "ACTIVITY_FILE", root / "activity.jsonl"):
                    mcpbridge.connect("httpdemo", "http", f"http://127.0.0.1:{port}/mcp")
                    result = registry.run("mcp_httpdemo_echo", {"message": "hello"})
                    self.assertTrue(result["ok"], result)
                    self.assertIn("http: hello", result["data"])
            finally:
                process.terminate()
                process.wait(timeout=5)

    def test_http_token_is_saved_outside_mcp_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(mcpbridge, "SERVERS", root / "servers.json"), \
                 patch.object(mcpbridge, "CACHE", root / "tools.json"), \
                 patch.object(providers, "ROOT", root), \
                 patch.dict(os.environ, {}, clear=False), \
                 patch.object(mcpbridge, "_discover", new_callable=AsyncMock, return_value=[]), \
                 patch.object(registry, "_SPECS", dict(registry._SPECS)):
                mcpbridge.connect("remote", "http", "https://example.org/mcp", token="test-token")
                self.assertEqual(mcpbridge.servers()["remote"]["token_env"], "ATLAS_MCP_REMOTE_TOKEN")
                self.assertNotIn("test-token", (root / "servers.json").read_text())
                self.assertIn("ATLAS_MCP_REMOTE_TOKEN=test-token", (root / ".env").read_text())

    def test_refresh_keeps_last_schema_if_server_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(mcpbridge, "SERVERS", root / "servers.json"), \
                 patch.object(mcpbridge, "CACHE", root / "tools.json"), \
                 patch.object(mcpbridge, "_discover", new_callable=AsyncMock) as discover, \
                 patch.object(registry, "_SPECS", dict(registry._SPECS)):
                discover.return_value = [{"name": "first", "schema": {"type": "object"}}]
                mcpbridge.connect("demo", "stdio", sys.executable)
                discover.side_effect = OSError("offline")
                with self.assertRaises(OSError):
                    mcpbridge.refresh("demo")
                self.assertEqual(mcpbridge.catalog()["demo"][0]["name"], "first")
                discover.side_effect = None
                discover.return_value = [{"name": "second", "schema": {"type": "object"}}]
                mcpbridge.refresh("demo")
                self.assertIn("mcp_demo_second", registry.specs())
                self.assertNotIn("mcp_demo_first", registry.specs())

    def test_stdio_discovery_call_and_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "server.py"
            script.write_text(SERVER)
            with patch.object(mcpbridge, "SERVERS", root / "servers.json"), \
                 patch.object(mcpbridge, "CACHE", root / "tools.json"), \
                 patch.object(registry, "_SPECS", dict(registry._SPECS)), \
                 patch.object(registry, "ACTIVITY_FILE", root / "activity.jsonl"):
                tools = mcpbridge.connect("demo", "stdio", sys.executable, [str(script)])
                self.assertEqual([tool["name"] for tool in tools], ["echo"])
                tool_id = "mcp_demo_echo"
                self.assertIn(tool_id, registry.specs())
                result = registry.run(tool_id, {"message": "hello"})
                self.assertTrue(result["ok"], result)
                self.assertIn("echo: hello", result["data"])
                self.assertTrue(mcpbridge.remove("demo"))
                self.assertNotIn(tool_id, registry.specs())


if __name__ == "__main__":
    unittest.main()
