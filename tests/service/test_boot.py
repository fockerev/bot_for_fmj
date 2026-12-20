import contextlib
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot.cogs.chat import ChatCog
from bot.modules.config import AppConfig
from bot.modules.conversation_service import ConversationService
from bot.modules.memory_service import MemoryService
from bot.modules.repository import Repository


@pytest.mark.asyncio
async def test_cog(tmp_path):
    assert hasattr(ChatCog, "search")
    bot = SimpleNamespace(
        app_config=AppConfig.load("bot/setting.yaml"),
        app_logger=logging.getLogger(),
        command_prefix="!",
        repo=Repository(tmp_path),
        user=SimpleNamespace(id=9),
        guilds=[],
    )

    async def chat(g, r, ms, *args):
        return "hi", []

    bot.memory = MemoryService(bot.repo, bot.app_config, None)
    bot.conversation = ConversationService(
        bot.repo, bot.app_config, bot.memory, SimpleNamespace(chat=chat)
    )
    cog = ChatCog(bot)

    async def history(**kwargs):
        if False:
            yield

    channel = SimpleNamespace(
        id=1,
        permissions_for=lambda _: SimpleNamespace(
            view_channel=True, send_messages=True, read_message_history=True
        ),
        history=history,
        typing=contextlib.nullcontext,
    )
    m = SimpleNamespace(
        guild=SimpleNamespace(id=5, me=None),
        id=11,
        content="<@9> hi",
        channel=channel,
        author=SimpleNamespace(id=3, display_name="Tom", bot=False),
        webhook_id=None,
        is_system=lambda: False,
        attachments=[],
        reference=None,
        reply=AsyncMock(return_value=SimpleNamespace(id=13)),
    )
    await cog.on_message(m)
    await cog.on_message(m)
    m.reply.assert_awaited_once()
    for i, phrase in enumerate(
        (
            "覚えて 猫好き",
            "犬が好きって覚えといて",
            "何覚えてる？",
            "忘れてしまった",
            "忘れて " + "a" * 32,
            "訂正 " + "a" * 32 + " 内容",
            "画像を生成して",
        ),
        start=1,
    ):
        m.id = 100 + i
        m.content = "<@9> " + phrase
        await cog.on_message(m)
        assert m.reply.await_count == 1 + i
        assert m.reply.await_args.args[0] == "hi"
    assert not bot.repo.scalar("select count(*) from memories")
    assert bot.repo.scalar("select count(*) from turns where status='sent'") == 8
    bot.repo.db.close()


def test_runtime_offline(tmp_path):
    import os
    import subprocess
    import sys

    env = {**os.environ, "BOT_DATA_DIR": str(tmp_path)}
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
from main import *
async def check():
 cfg=AppConfig.load('setting.yaml')
 async with DiscordBot(cfg,setup_logging(cfg.logging),[],'!') as bot:
    await bot.setup_hook()
    assert bot.repo.path.exists() and len(bot.tree.get_commands())==25 and all(bot.tree.get_command(n) for n in ("image","memory_edit","memory_extract","channel_rag","panel"))
    bot.repo.ensure("1")
    bot.memory.public={("1","2")}
    bot.refresh_public()
    assert bot.repo.revision("1")==1
asyncio.run(check())
""",
        ],
        env=env,
        cwd="bot",
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_cli_isolated(tmp_path):
    import os
    import subprocess
    import sys

    env = {**os.environ, "CLI_DATA_DIR": str(tmp_path)}

    def run(*args):
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.chat_cli",
                "--guild-id",
                "1",
                "--fake-agent",
                *args,
            ],
            env=env,
            cwd="bot",
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    assert "fake response" in run("--text", "offline")
    assert (tmp_path / "bot.db").exists()
    assert "offline" in run("--show-history")
    run("--reset-history")
    assert "offline" not in run("--show-history")


async def test_fake_no_network(monkeypatch, tmp_path):

    monkeypatch.syspath_prepend(str(__import__("pathlib").Path("bot").resolve()))
    from modules import media

    from bot.tools import chat_cli

    monkeypatch.setenv("CLI_DATA_DIR", str(tmp_path))
    fetch = AsyncMock(side_effect=ValueError)
    monkeypatch.setattr(media, "_fetch", fetch)
    args = chat_cli.build_parser().parse_args(
        ["--guild-id", "1", "--fake-agent", "--text", "HTTPS://example.org"]
    )
    assert await chat_cli.run(args) == 0
    fetch.assert_not_called()


async def test_forgotten_command_is_not_replayed(tmp_path):
    bot = SimpleNamespace(repo=Repository(tmp_path), conversation=None)
    cfg = AppConfig.load("bot/setting.yaml")
    bot.memory = MemoryService(bot.repo, cfg, None)
    bot.conversation = ConversationService(bot.repo, cfg, bot.memory, None)
    mid = bot.memory.save("1", "2", "3", "猫好き", source_ids=["post:123"])
    bot.memory.forget("1", [mid])
    assert not bot.conversation.allowed("1", "2", "123", bot.repo.now())
    send = AsyncMock()
    await bot.conversation.ask("1", "2", "3", "123", "user", "覚えて 猫好き", send)
    send.assert_not_awaited()
    assert not bot.repo.scalar("select count(*) from memories")
    bot.repo.db.close()


@pytest.mark.asyncio
async def test_uncached_reply_checks_fetched_post():
    from unittest.mock import Mock

    import discord

    origin = Mock(spec=discord.Message, id=42)
    origin.created_at.timestamp.return_value = 123
    channel = SimpleNamespace(id=1, fetch_message=AsyncMock(return_value=origin))
    message = SimpleNamespace(
        channel=channel,
        reference=SimpleNamespace(channel_id=1, message_id=42, resolved=None),
        created_at=Mock(),
    )
    bot = Mock()
    cog = ChatCog(bot)
    assert await cog.reference(message, "5", "1") is origin
    channel.fetch_message.assert_awaited_once_with(42)
    bot.conversation.allowed.assert_called_once_with("5", "1", "42", 123)
    bot.conversation.allowed.return_value = False
    assert await cog.reference(message, "5", "1") is None


async def test_search_stops_sending_on_reset(tmp_path):
    repo = Repository(tmp_path)
    repo.ensure("1", "2")

    async def ask(g, c, u, r, name, query, send, **kwargs):
        await send("a" * 2500)

    bot = SimpleNamespace(
        repo=repo, conversation=SimpleNamespace(ask=ask), app_logger=logging.getLogger()
    )

    async def send(*args, **kwargs):
        repo.bump("1")
        return SimpleNamespace(id=123)

    ctx = SimpleNamespace(
        guild=SimpleNamespace(id=1, me=None),
        channel=SimpleNamespace(
            id=2,
            permissions_for=lambda _: SimpleNamespace(
                view_channel=True, send_messages=True
            ),
        ),
        author=SimpleNamespace(id=3, display_name="u"),
        interaction=SimpleNamespace(id=4),
        defer=AsyncMock(),
        send=AsyncMock(side_effect=send),
    )
    await ChatCog(bot).search(ctx, "query")
    ctx.send.assert_awaited_once()
    repo.db.close()


def test_runtime_env(tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path("bot").resolve()))
    import main

    monkeypatch.setattr(main, "BASE_DIR", tmp_path / "bot")
    main.BASE_DIR.mkdir()
    (main.BASE_DIR / "setting.yaml").write_text(Path("bot/setting.yaml").read_text())
    (tmp_path / ".env").write_text(
        "DISCORD_BOT_TOKEN=example\nOPENAI_API_KEY=offline\nGUILD_ID=1,2,1\nMONITOR_PORT=9191\n"
    )
    for key in ("OPENAI_API_KEY", "GUILD_ID", "MONITOR_PORT", "BOT_PREFIX"):
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "runtime")
    seen = {}

    def boot(cfg, logger, guilds, prefix):
        seen.update(port=cfg.options["monitor"]["port"], guilds=guilds)
        return SimpleNamespace(run=lambda token: seen.update(token=token))

    monkeypatch.setattr(main, "DiscordBot", boot)
    monkeypatch.setattr(main, "setup_logging", lambda cfg: None)
    main.main()
    assert seen == {"port": 9191, "guilds": [1, 2], "token": "runtime"}
    monkeypatch.setenv("GUILD_ID", "0")
    with pytest.raises(RuntimeError, match="GUILD_ID"):
        main.load_environment()


async def test_monitor_registration_sync_and_restart(tmp_path, monkeypatch):
    import asyncio
    from pathlib import Path

    import discord

    monkeypatch.syspath_prepend(str(Path("bot").resolve()))
    import main

    monkeypatch.setenv("BOT_DATA_DIR", str(tmp_path))
    cfg = AppConfig.load("bot/setting.yaml")
    saved = 123456789012345678
    error = discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "no access")
    async with main.DiscordBot(cfg, logging.getLogger(), [1], "!") as bot:
        bot.tree.sync = AsyncMock(side_effect=error)
        with pytest.raises(discord.Forbidden):
            await bot.register_guild(saved)
        assert not bot.repo.rows("SELECT guild_id FROM command_guilds")
        assert bot.guild_ids == [1]
        bot.tree.sync = AsyncMock(return_value=[])
        assert await asyncio.gather(bot.register_guild(saved), bot.register_guild(saved)) == [True, False]
        assert not await bot.register_guild(1)
        bot.tree.sync.assert_awaited_once()
        assert bot.tree.sync.await_args.kwargs["guild"].id == saved
        assert bot.repo.scalar("SELECT guild_id FROM command_guilds") == str(saved)
    async with main.DiscordBot(cfg, logging.getLogger(), [1], "!") as bot:
        bot.tree.sync = AsyncMock(return_value=[])
        await bot.setup_hook()
        assert bot.guild_ids == [1, saved]
        assert [c.kwargs["guild"].id for c in bot.tree.sync.await_args_list] == [1, saved]
        assert bot.tree.get_command("memory_extract", guild=discord.Object(id=saved))
    async with main.DiscordBot(cfg, logging.getLogger(), [1], "!") as bot:
        bot.tree.sync = AsyncMock(side_effect=[[], error])
        await bot.setup_hook()
        assert bot.guild_ids == [1]


def test_command_guilds_upgrade_keeps_v2_data(tmp_path):
    repo = Repository(tmp_path)
    repo.ensure("7")
    repo.run("DROP TRIGGER rag_exclude")
    for table in ("rag_fts", "rag_posts", "rag_channels"):
        repo.run(f"DROP TABLE {table}")
    repo.run("DROP TABLE command_guilds")
    repo.run("PRAGMA user_version=2")
    repo.db.close()
    upgraded = Repository(tmp_path)
    try:
        assert upgraded.scalar("PRAGMA user_version") == 4
        assert not upgraded.rows("SELECT * FROM rag_channels")
        assert upgraded.scalar("SELECT guild_id FROM guilds") == "7"
        assert not upgraded.rows("SELECT guild_id FROM command_guilds")
    finally:
        upgraded.db.close()
