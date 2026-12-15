import json

import httpx
import pytest

from bot.modules.config import AppConfig
from bot.modules.repository import Repository
from bot.modules.usage_service import Usage


@pytest.mark.asyncio
async def test_t13_maf_tokens(tmp_path, monkeypatch):
    from importlib.util import find_spec

    assert find_spec("bot.modules.gateway")
    from bot.modules.gateway import Gateway

    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    cfg = AppConfig.load("bot/setting.yaml")
    repo = Repository(tmp_path)

    def respond(req):
        data = json.loads(req.content)
        assert data["model"] == "gpt-6.2-sol"
        assert "temperature" not in data
        if "max_tool_calls" in data:
            assert data.get("tool_choice") == "required"
        assert req.url.path.endswith("responses") and data["max_output_tokens"] == 4096
        if req.url.path.endswith("responses"):
            return httpx.Response(
                200,
                json={
                    "id": "a",
                    "created_at": 1,
                    "model": "gpt-6.2-sol",
                    "status": "completed",
                    "output": [
                        {
                            "type": "web_search_call",
                            "id": "ws_1",
                            "status": "completed",
                        },
                        {
                            "type": "message",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": "found"
                                    if "max_tool_calls" in data
                                    else "ok",
                                    "annotations": [
                                        {
                                            "type": "url_citation",
                                            "url": "https://example.org",
                                        }
                                    ],
                                }
                            ],
                        },
                    ],
                    "usage": {"input_tokens": 10, "output_tokens": 2},
                },
            )

    svc = Usage(repo, cfg)
    ai = Gateway(svc, lambda: httpx.MockTransport(respond))
    from bot.modules.chat_models import ChatContentPart, ChatMessage

    answer, tools = await ai.chat(
        "1", "r", [ChatMessage("user", [ChatContentPart("text", "検索して weather")])]
    )
    assert (
        answer.startswith("ok")
        and "https://example.org" in answer
        and tools == ["web_search"]
    )
    assert svc.totals("1") == (20, 4)
    repo.db.close()


async def test_automatic_web_is_bounded_and_does_not_forward_recall(
    tmp_path, monkeypatch
):
    from bot.modules.chat_models import ChatContentPart, ChatMessage
    from bot.modules.gateway import Gateway

    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    cfg = AppConfig.load("bot/setting.yaml")
    repo = Repository(tmp_path)
    calls = []

    def respond(req):
        data = json.loads(req.content)
        assert data["model"] == "gpt-6.2-sol"
        assert "temperature" not in data
        search = "max_tool_calls" in data
        calls.append(search)
        i = len(calls)
        if search:
            assert data["input"] == "weather"
            output = [
                dict(type="web_search_call", status="completed", id="ws"),
                dict(
                    type="message",
                    content=[
                        dict(
                            type="output_text",
                            text="ok",
                            annotations=[
                                dict(type="url_citation", url="https://example.org")
                            ],
                        )
                    ],
                ),
            ]
        else:
            output = [
                dict(
                    type="function_call",
                    name="web_search",
                    id=f"fc_{i}",
                    call_id=f"c{i}",
                    arguments=json.dumps({"query": "private" if i == 1 else "weather"}),
                )
            ]
        return httpx.Response(
            200,
            json=dict(
                id=f"r{i}",
                created_at=1,
                model="gpt-6.2-sol",
                status="completed",
                output=output,
                usage=dict(input_tokens=5, output_tokens=6, total_tokens=11),
            ),
        )

    ai = Gateway(Usage(repo, cfg), lambda: httpx.MockTransport(respond))
    answer, used = await ai.chat(
        "1", "1", [ChatMessage("user", [ChatContentPart("text", "weather")])]
    )
    assert calls.count(True) == 1 and calls.count(False) <= 5
    assert "Function invocation" not in answer
    repo.db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload,expected",
    [
        ({"usage": {"prompt_tokens": 8}}, (8, 0)),
        ({}, (0, 0)),
    ],
)
async def test_embedding_meter(tmp_path, payload, expected):
    from bot.modules.gateway import Meter

    repo = Repository(tmp_path)
    svc = Usage(repo, AppConfig.load("bot/setting.yaml"))
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=payload))
    async with httpx.AsyncClient(
        transport=Meter(transport, svc, "1", "r", "embedding")
    ) as client:
        response = await client.post("https://example.org", json={"model": "test"})
        assert response.json() == payload
    assert svc.totals("1") == expected
    repo.db.close()


@pytest.mark.asyncio
async def test_rejected_explicit_search_stops_before_generation(tmp_path, monkeypatch):
    from bot.modules.chat_models import ChatContentPart, ChatMessage
    from bot.modules.gateway import Gateway

    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    repo = Repository(tmp_path)
    ai = Gateway(
        Usage(repo, AppConfig.load("bot/setting.yaml")),
        lambda: httpx.MockTransport(lambda req: pytest.fail("unexpected request")),
    )
    answer, tools = await ai.chat(
        "1",
        "r",
        [ChatMessage("user", [ChatContentPart("text", "123456789012345678")])],
        force=True,
    )
    assert "検索できません" in answer and tools == []
    repo.db.close()


@pytest.mark.asyncio
async def test_bad_usage_metadata_does_not_break_successful_response(tmp_path):
    from bot.modules.gateway import Meter

    repo = Repository(tmp_path)
    svc = Usage(repo, AppConfig.load("bot/setting.yaml"))
    payload = {"usage": "unknown", "output": "ok"}
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=payload))
    async with httpx.AsyncClient(
        transport=Meter(transport, svc, "1", "r", "chat")
    ) as client:
        response = await client.post("https://example.org", json={"model": "test"})
        assert response.json() == payload
    assert svc.totals("1") == (0, 0)
    repo.db.close()


@pytest.mark.parametrize(
    "purpose,limit",
    [
        ("vision", 4096),
        ("memory_extraction", 2048),
        ("summarization", 2048),
        ("relevance", 512),
    ],
)
@pytest.mark.asyncio
async def test_auxiliary_output_limit(tmp_path, monkeypatch, purpose, limit):
    from bot.modules.gateway import Gateway

    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    repo = Repository(tmp_path)
    cfg = AppConfig.load("bot/setting.yaml")

    def respond(req):
        assert json.loads(req.content)["max_completion_tokens"] == limit
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ]
            },
        )

    ai = Gateway(Usage(repo, cfg), lambda: httpx.MockTransport(respond))
    assert await ai("1", "r", purpose, "test") == "ok"
    repo.db.close()


async def test_x_news_and_posts_use_independent_results(tmp_path, monkeypatch):
    from bot.modules.chat_models import ChatContentPart, ChatMessage
    from bot.modules.gateway import Gateway

    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    cfg = AppConfig.load("bot/setting.yaml")
    cfg.mcp.enabled = True
    repo = Repository(tmp_path)
    calls = []

    def respond(req):
        data = json.loads(req.content)
        assert "max_tool_calls" not in data
        i = len(calls)
        if i < 2:
            args = {"query": "ゲーム", "category": ("news", "posts")[i]}
            output = [
                {
                    "type": "function_call",
                    "name": "x_search",
                    "id": f"fc_{i}",
                    "call_id": f"c{i}",
                    "arguments": json.dumps(args),
                }
            ]
        else:
            output = [
                {
                    "type": "message",
                    "content": [
                        {"type": "output_text", "text": "ok", "annotations": []}
                    ],
                }
            ]
        return httpx.Response(
            200,
            json={
                "id": f"r{i}",
                "created_at": 1,
                "model": "gpt-6.2-sol",
                "status": "completed",
                "output": output,
                "usage": {"input_tokens": 5, "output_tokens": 6, "total_tokens": 11},
            },
        )

    async def search(adapter, query, category):
        calls.append((query, category))
        return category

    ai = Gateway(Usage(repo, cfg), lambda: httpx.MockTransport(respond))
    monkeypatch.setattr(ai, "x_search", search)
    msg = ChatMessage(
        "user", [ChatContentPart("text", "Xでゲームのニュースと投稿を検索して")]
    )
    answer, used = await ai.chat("1", "1", [msg])
    assert answer == "ok" and used == ["x_search", "x_search"]
    assert calls == [("ゲーム", "news"), ("ゲーム", "posts")]
    repo.db.close()


async def test_guild_generation_settings_reach_openai(tmp_path, monkeypatch):
    from bot.modules.context_builder import msg
    from bot.modules.gateway import Gateway

    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    cfg = AppConfig.load("bot/setting.yaml")
    cfg.mcp.enabled = True
    repo = Repository(tmp_path)
    cfg.save_guild(
        repo,
        "1",
        {
            "models.chat": "gpt-4.1",
            "agent.temperature": 0.4,
            "output_limits.chat": 876,
            "tools.web_search": False,
            "x_mcp": False,
        },
    )

    def respond(req):
        data = json.loads(req.content)
        assert data["model"] == "gpt-4.1" and data["temperature"] == 0.4
        assert data["max_output_tokens"] == 876 and not data.get("tools")
        return httpx.Response(
            200,
            json={
                "id": "r1",
                "created_at": 1,
                "model": "gpt-4.1",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {"type": "output_text", "text": "ok", "annotations": []}
                        ],
                    }
                ],
            },
        )

    ai = Gateway(Usage(repo, cfg), lambda: httpx.MockTransport(respond))
    assert await ai.chat("1", "r", [msg("user", "hello")]) == ("ok", [])
    repo.db.close()
