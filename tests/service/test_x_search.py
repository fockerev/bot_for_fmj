import sys
from types import SimpleNamespace

import pytest

from bot.modules.agent_service import MicrosoftAgentService
from bot.modules.config import MCPConfig, MCPServerConfig
from bot.modules.gateway import Gateway
from bot.modules.x_tools import select_tool, tool_arguments


async def test_x_search_initializes_mcp_and_calls_local_tool():
    # Exercise the framework's real subscription setup without an X token or network.
    script = """
from mcp.server.mcpserver import MCPServer

server = MCPServer("test")

@server.tool()
def search_communities(query: str, max_results: int) -> str:
    return "wrong tool"

@server.tool()
def search_posts_all(query: str, max_results: int) -> str:
    return f"found:{query}:{max_results}"

server.run()
"""
    server = MCPServerConfig(
        name="xapi",
        transport="stdio",
        command=sys.executable,
        args=["-c", script],
        request_timeout=15,
    )
    config = SimpleNamespace(
        mcp=MCPConfig(enabled=True, servers=[server], search_result_limit=15)
    )
    gateway = Gateway(SimpleNamespace(config=config))

    result = await gateway.x_search(MicrosoftAgentService(), "Japan")

    assert "found:Japan:15" in result


def test_post_search_prefers_recent_and_respects_allowlist():
    tools = {"search_posts_all", "search_posts_recent", "search_posts"}
    assert select_tool("posts", tools, []) == "search_posts_recent"
    assert select_tool("posts", tools, ["search_posts"]) == "search_posts"


def test_post_search_rejects_unrelated_search_tools():
    tools = {"search_communities", "search_users", "search_news", "search_spaces"}
    with pytest.raises(ValueError, match="No permitted"):
        select_tool("posts", tools, [])
    with pytest.raises(ValueError, match="No permitted"):
        select_tool("posts", tools | {"search_posts_all"}, ["search_news"])


@pytest.mark.parametrize(
    "category,name,query,expected",
    [
        ("news", "search_news", "ゲーム", {"query": "ゲーム"}),
        ("spaces", "search_spaces", "ゲーム", {"query": "ゲーム"}),
        ("users", "search_users", "ゲーム", {"query": "ゲーム"}),
        ("profile", "get_users_by_username", "@example", {"username": "example"}),
        ("author_posts", "search_posts_all", "@example", {"query": "from:example"}),
        ("trends", "get_trends_by_woeid", "ゲーム", {"woeid": 23424856}),
    ],
)
def test_route_x_request(category, name, query, expected):
    tools = {
        "search_communities",
        "search_posts_all",
        "search_news",
        "create_posts",
        name,
    }
    assert select_tool(category, tools, []) == name
    schema = {"properties": {k: {} for k in expected}, "required": list(expected)}
    assert tool_arguments(category, query, schema, 20) == expected


def test_profile_and_limits():
    props = {
        "username": {},
        "user.fields": {"items": {"enum": ["description", "public_metrics"]}},
    }
    args = tool_arguments("profile", "@example", {"properties": props}, 20)
    assert args["user.fields"] == ["description", "public_metrics"]
    with pytest.raises(ValueError):
        tool_arguments(
            "author_posts", "example OR other", {"properties": {"query": {}}}, 20
        )
    props = {"woeid": {"type": "string"}, "max_trends": {"maximum": 10}}
    assert tool_arguments("trends", "日本", {"properties": props}, 20) == {
        "woeid": "23424856",
        "max_trends": 10,
    }
