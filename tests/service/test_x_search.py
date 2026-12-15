import sys
from types import SimpleNamespace

from bot.modules.agent_service import MicrosoftAgentService
from bot.modules.config import MCPConfig, MCPServerConfig
from bot.modules.gateway import Gateway


async def test_x_search_initializes_mcp_and_calls_local_tool():
    # Exercise the framework's real subscription setup without an X token or network.
    script = """
from mcp.server.mcpserver import MCPServer

server = MCPServer("test")

@server.tool()
def search_posts(query: str, max_results: int) -> str:
    return f"found:{query}:{max_results}"

server.run()
"""
    server = MCPServerConfig(
        name="xapi", transport="stdio", command=sys.executable, args=["-c", script], request_timeout=15
    )
    config = SimpleNamespace(mcp=MCPConfig(enabled=True, servers=[server], search_result_limit=15))
    gateway = Gateway(SimpleNamespace(config=config))

    result = await gateway.x_search(MicrosoftAgentService(), "Japan")

    assert "found:Japan:15" in result
