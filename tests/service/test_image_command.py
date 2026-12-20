import base64
import io
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from PIL import Image

from bot.cogs.admin import dispatch
from bot.cogs.chat import ChatCog
from bot.modules.config import AppConfig
from bot.modules.gateway import Gateway
from bot.modules.repository import Repository
from bot.modules.usage_service import Usage


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    cfg = AppConfig.load("bot/setting.yaml")
    db = Repository(tmp_path)
    bot = SimpleNamespace(
        repo=db,
        app_config=cfg,
        app_logger=logging.getLogger(),
        conversation=SimpleNamespace(ai=AsyncMock()),
    )
    ChatCog(bot)
    guild = SimpleNamespace(id=1, me=object())
    permissions = SimpleNamespace(
        view_channel=True, send_messages=True, attach_files=True
    )
    yield SimpleNamespace(
        bot=bot,
        guild=guild,
        channel=SimpleNamespace(
            id=2, guild=guild, permissions_for=lambda _: permissions
        ),
        author=SimpleNamespace(
            id=3, roles=[], guild_permissions=SimpleNamespace(administrator=False)
        ),
        interaction=SimpleNamespace(id=4, filesize_limit=10000000),
        defer=AsyncMock(),
        send=AsyncMock(),
    )
    db.db.close()


@pytest.mark.parametrize("model", ["gpt-image-2", "gpt-image-2.6-flare"])
async def test_image_command_posts_png_and_meters_tokens(ctx, model):
    if model != "gpt-image-2":
        ctx.bot.app_config.save_guild(ctx.bot.repo, "1", {"agent.image_model": model})
    stream = io.BytesIO()
    Image.new("RGB", (2, 2), "blue").save(stream, format="PNG")
    data = stream.getvalue()
    usage = Usage(ctx.bot.repo, ctx.bot.app_config)

    def respond(req):
        assert req.url.path.endswith("/images/generations")
        assert json.loads(req.content) == {
            "model": model,
            "prompt": "猫",
            "size": "1536x1024",
            "quality": "medium",
            "n": 1,
            "output_format": "png",
        }
        return httpx.Response(
            200,
            json={
                "created": 123,
                "data": [{"b64_json": base64.b64encode(data).decode()}],
                "usage": {"input_tokens": 10, "output_tokens": 50, "total_tokens": 60},
            },
        )

    async def send(*, file, allowed_mentions):
        assert file.filename == "generated.png" and file.fp.read() == data

    ctx.send.side_effect = send
    ctx.bot.conversation.ai = Gateway(usage, lambda: httpx.MockTransport(respond))
    await dispatch(ctx, "image", prompt=" 猫 ", size="1536x1024")
    ctx.defer.assert_awaited_once()
    ctx.send.assert_awaited_once()
    assert usage.totals("1") == (10, 50)
    assert ctx.bot.repo.scalar("SELECT purpose FROM token_usage") == "image_generation"
    assert not ctx.bot.repo.scalar("SELECT count(*) FROM messages")


@pytest.mark.parametrize("reason", ["disabled", "attachment", "empty", "busy"])
async def test_rejected_image_does_not_call_api(ctx, reason):
    if reason == "disabled":
        ctx.bot.app_config.save_guild(
            ctx.bot.repo, "1", {"tools.image_generation": False}
        )
    if reason == "attachment":
        ctx.channel.permissions_for(None).attach_files = False
    if reason == "busy":
        ctx.bot.chat.generating.add(("1", 3))
    await dispatch(
        ctx, "image", prompt=" " if reason == "empty" else "cat", size="1024x1024"
    )
    ctx.bot.conversation.ai.generate_image.assert_not_awaited()
    assert ctx.send.await_args.kwargs["ephemeral"]


async def test_image_failure_and_retry(ctx):
    generate = ctx.bot.conversation.ai.generate_image
    generate.side_effect = [TimeoutError("private"), b"x" * 20]
    ctx.interaction.filesize_limit = 10
    await dispatch(ctx, "image", prompt="cat", size="1024x1024")
    assert "TIMEOUT" in ctx.send.await_args.args[0] and "private" not in str(
        ctx.send.await_args
    )
    await dispatch(ctx, "image", prompt="cat", size="1024x1024")
    assert "上限" in ctx.send.await_args.args[0] and not ctx.bot.chat.generating


async def test_permissions_revoked_while_generating(ctx):
    async def generate(*args):
        ctx.channel.permissions_for(None).attach_files = False
        return b"image"

    ctx.bot.conversation.ai.generate_image.side_effect = generate
    await dispatch(ctx, "image", prompt="cat", size="1024x1024")
    assert "中止" in ctx.send.await_args.args[0]
    assert "file" not in ctx.send.await_args.kwargs


async def test_image_moderation_does_not_echo_prompt(ctx, monkeypatch):
    def respond(req):
        return httpx.Response(
            400,
            json={"error": {"message": "private prompt", "code": "moderation_blocked"}},
        )

    gateway = Gateway(
        Usage(ctx.bot.repo, ctx.bot.app_config), lambda: httpx.MockTransport(respond)
    )
    ctx.bot.conversation.ai = gateway
    await dispatch(ctx, "image", prompt="private prompt", size="1024x1024")
    assert "moderation_blocked" in ctx.send.await_args.args[0]
    assert "private prompt" not in str(ctx.send.await_args)
