import contextlib
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import openai
import pytest
from agent_framework.exceptions import ChatClientException, ToolExecutionException

from bot.cogs.chat import ChatCog
from bot.modules.config import AppConfig
from bot.modules.conversation_service import ConversationService
from bot.modules.error_info import describe_error
from bot.modules.gateway import Gateway
from bot.modules.memory_service import MemoryService
from bot.modules.repository import Repository
from bot.modules.usage_service import Usage
from bot.monitor.errors import ErrorLog

SECRET = "sk-private-post-@everyone"


def test_error_chain():
    req = httpx.Request("POST", "https://example.org")
    cause = openai.RateLimitError(
        SECRET,
        response=httpx.Response(429, request=req),
        body={"code": "insufficient_quota"},
    )
    info = describe_error(ChatClientException(SECRET, inner_exception=cause))
    assert info.status == 429 and info.code == "insufficient_quota"
    assert "利用枠" in info.message and SECRET not in str(info)
    unknown = openai.BadRequestError(
        SECRET,
        response=httpx.Response(400, request=req),
        body={"code": SECRET, "param": SECRET},
    )
    assert SECRET not in str(describe_error(unknown))
    cyclic = RuntimeError(SECRET)
    cyclic.__cause__ = cyclic
    assert describe_error(cyclic).code == "INTERNAL_ERROR"
    assert describe_error(openai.APITimeoutError(request=req)).code == "TIMEOUT"


def test_x_error():
    problem = {
        "type": "https://api.x.com/2/problems/unsupported-authentication",
        "status": 403,
        "detail": SECRET,
    }
    info = describe_error(ToolExecutionException(json.dumps(problem)))
    assert info.status == 403 and info.code == "unsupported-authentication"
    assert SECRET not in str(info)


@pytest.mark.parametrize("search", [False, True])
async def test_openai_error_in_discord_and_monitor(tmp_path, monkeypatch, search):
    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    cfg = AppConfig.load("bot/setting.yaml")
    repo = Repository(tmp_path)
    logger = logging.getLogger("bot_for_fmj")
    errors = ErrorLog(10)
    logger.addHandler(errors)

    def respond(req):
        return httpx.Response(
            400,
            json={
                "error": {
                    "message": SECRET,
                    "param": "temperature",
                    "code": "unsupported_parameter",
                    "type": "invalid_request_error",
                }
            },
        )

    ai = Gateway(Usage(repo, cfg), lambda: httpx.MockTransport(respond))
    memory = MemoryService(repo, cfg, ai)
    bot = SimpleNamespace(
        repo=repo,
        app_logger=logger,
        user=SimpleNamespace(id=9),
        command_prefix="!",
        app_config=cfg,
        conversation=ConversationService(repo, cfg, memory, ai),
    )
    cog = ChatCog(bot)
    sent = AsyncMock(return_value=SimpleNamespace(id=13))
    channel = SimpleNamespace(
        id=2,
        typing=contextlib.nullcontext,
        permissions_for=lambda _: SimpleNamespace(
            view_channel=True, send_messages=True, read_message_history=False
        ),
    )
    message = SimpleNamespace(
        guild=SimpleNamespace(id=1, me=None),
        id=11,
        content="<@9> hello",
        author=SimpleNamespace(id=3, display_name="Tom", bot=False),
        channel=channel,
        webhook_id=None,
        is_system=lambda: False,
        attachments=[],
        reference=None,
        reply=sent,
        send=sent,
        defer=AsyncMock(),
        interaction=SimpleNamespace(id=4),
    )
    try:
        if search:
            await cog.search(message, "hello")
        else:
            await cog.on_message(message)
        sent.assert_awaited_once()
        answer = sent.await_args.args[0]
        (row,) = errors.recent("1")
        assert (
            row["http_status"] == 400 and row["error_code"] == "unsupported_parameter"
        )
        assert row["cause"] in answer and "temperature" in answer
        assert "HTTP 400" in answer and row["error_code"] in answer
        assert SECRET not in answer and SECRET not in json.dumps(row)
        assert not errors.recent("2")
        if not search:
            assert row["type"] == "ChatClientException" and row["stack"]
    finally:
        logger.removeHandler(errors)
        repo.db.close()
