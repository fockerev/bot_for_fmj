import json

import httpx
import pytest

from bot.modules.config import AppConfig
from bot.modules.repository import Repository
from bot.modules.usage_service import Usage


@pytest.mark.asyncio
async def test_t13_maf_billing(tmp_path, monkeypatch):
    from importlib.util import find_spec

    assert find_spec("bot.modules.gateway")
    from bot.modules.gateway import Gateway

    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    cfg = AppConfig.load("bot/setting.yaml")
    cfg.options["usage"].update(global_limit_usd=1, guild_limit_usd=1)
    cfg.prices = {
        "gpt-4.1": dict(
            input=1000000,
            output=2000000,
            search=100,
            max_input=10000,
            purposes=["chat", "web_search"],
        )
    }
    repo = Repository(tmp_path)

    def respond(req):
        data = json.loads(req.content)
        if "max_tool_calls" in data:
            assert data.get("tool_choice") == "required"
        assert req.url.path.endswith("responses") and data["max_output_tokens"] == 1600
        if req.url.path.endswith("responses"):
            return httpx.Response(
                200,
                json={
                    "id": "a",
                    "created_at": 1,
                    "model": "gpt-4.1",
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
        assert data["model"] == "gpt-4.1"
        return httpx.Response(
            200,
            json=dict(
                id="a",
                model="gpt-4.1",
                created=1,
                object="chat.completion",
                choices=[
                    dict(
                        index=0,
                        finish_reason="stop",
                        message=dict(role="assistant", content="ok"),
                    )
                ],
                usage=dict(prompt_tokens=10, completion_tokens=2, total_tokens=12),
            ),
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
    assert svc.spent("1") == 128
    repo.db.close()


async def test_automatic_web_is_bounded_and_does_not_forward_recall(
    tmp_path, monkeypatch
):
    from bot.modules.chat_models import ChatContentPart, ChatMessage
    from bot.modules.gateway import Gateway

    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    cfg = AppConfig.load("bot/setting.yaml")
    cfg.options["usage"].update(global_limit_usd=10, guild_limit_usd=10)
    cfg.prices = {
        "gpt-4.1": dict(
            input=1000000,
            output=2000000,
            search=100,
            max_input=10000,
            purposes=["chat", "web_search"],
        )
    }
    repo = Repository(tmp_path)
    calls = []

    def respond(req):
        data = json.loads(req.content)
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
                model="gpt-4.1",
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


async def test_deny_unpriced_before_transport(tmp_path, monkeypatch):
    from bot.modules.gateway import Gateway

    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    repo = Repository(tmp_path)
    cfg = AppConfig.load("bot/setting.yaml")
    gateway = Gateway(
        Usage(repo, cfg),
        lambda: httpx.MockTransport(lambda req: pytest.fail("unexpected API")),
    )
    with pytest.raises(PermissionError):
        await gateway("1", "r", "relevance", "hello")
    assert repo.scalar("select count(*) from token_usage") == 0
    repo.db.close()
