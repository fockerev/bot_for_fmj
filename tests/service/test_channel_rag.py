import contextlib
import json
import logging
from datetime import UTC, datetime
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import discord
import pytest

from bot.cogs.chat import ChatCog
from bot.modules import channel_rag as index
from bot.modules.config import AppConfig
from bot.modules.conversation_service import ConversationService
from bot.modules.memory_service import MemoryService
from bot.modules.repository import Repository


@pytest.fixture
def env(tmp_path):
    db = Repository(tmp_path)
    cfg = AppConfig.load("bot/setting.yaml")
    memory = MemoryService(db, cfg, None)
    ai = NS(chat=AsyncMock(return_value=("了解", [])))
    bot = NS(
        repo=db,
        app_config=cfg,
        user=NS(id=9),
        command_prefix="/",
        app_logger=logging.getLogger(),
        conversation=ConversationService(db, cfg, memory, ai),
    )
    chat = ChatCog(bot)
    rag = chat.rag
    guild = NS(id=1, me=object(), default_role=object())
    channel = Mock(spec=discord.TextChannel, id=2)
    channel.guild = guild
    channel.name = "ゲーム"
    channel.is_nsfw.return_value = False
    channel.overwrites = {}
    guild.get_channel_or_thread = lambda key: channel if key == 2 else None
    channel.permissions_for.return_value = NS(
        view_channel=True, read_message_history=True, send_messages=True
    )
    channel.typing = contextlib.nullcontext
    author = NS(
        id=3, display_name="葵", bot=False, guild_permissions=NS(administrator=True)
    )
    interaction = NS(
        guild=guild,
        channel=channel,
        user=author,
        response=NS(send_message=AsyncMock(), is_done=lambda: True),
        followup=NS(send=AsyncMock()),
    )

    def post(mid, text, age=1):
        return NS(
            guild=guild,
            channel=channel,
            author=author,
            id=mid,
            content=text,
            created_at=datetime.fromtimestamp(db.now() - age, UTC),
            is_system=lambda: False,
            webhook_id=None,
            attachments=[],
            reference=None,
            reply=AsyncMock(return_value=NS(id=999)),
        )

    previous = post(50, "来週の集合場所は新宿駅だよ")

    async def history(**kwargs):
        if "before" not in kwargs:
            yield previous
            yield post(51, "/help")
            yield post(52, "期限切れ", 100 * 86400)
            notice = post(53, "定期通知")
            notice.author = NS(bot=True)
            yield notice

    channel.history = history
    channel.fetch_message = AsyncMock(return_value=previous)

    async def command(action):
        await rag.channel_rag.callback(rag, interaction, action, 500)

    yield NS(**locals())
    db.db.close()


async def test_opt_in_backfill_live_chat_and_retrieval(env):
    e = env
    await e.rag.on_message(e.previous)
    assert not e.db.scalar("SELECT count(*) FROM rag_posts")
    e.author.guild_permissions.administrator = False
    await e.command("enable")
    assert not index.enabled(e.db, "1", "2")
    e.author.guild_permissions.administrator = True
    await e.command("enable")
    await e.command("import")
    assert e.db.scalar("SELECT count(*) FROM rag_posts") == 1
    m = e.post(60, "夕食はカレー")
    await e.rag.on_message(m)
    await e.chat.on_message(m)
    e.ai.chat.assert_not_called()
    assert index.search(e.db, "1", ["2"], "2", "カレー", 0, set()) == [("2", 60)]
    assert index.search(e.db, "1", ["8"], "2", "カレー", 0, set()) == []
    assert index.search(e.db, "9", ["2"], "2", "カレー", 0, set()) == []
    ask = e.post(70, "<@9> 集合場所どこだっけ？")
    ask.author = NS(id=4, display_name="蓮", bot=False)
    await e.chat.on_message(ask)
    messages = e.ai.chat.await_args.args[2]
    result = json.loads(messages[1].content[0].text)["channel_posts"]
    assert (
        len(result) == 1 and result[0]["name"] == "葵" and result[0]["speaker"] == "U2"
    )
    assert result[0]["quote"] == e.previous.content
    assert e.db.scalar("SELECT count(*) FROM turns") == 1
    await e.command("disable")
    assert not e.db.scalar("SELECT count(*) FROM rag_fts")
    assert not index.enabled(e.db, "1", "2")


async def test_source_permissions_edit_delete_and_reset(env):
    e = env
    await e.command("enable")
    event = NS(
        guild_id=1, channel_id=2, message_id=50, data={"content": "集合は渋谷駅"}
    )
    await e.rag.on_raw_message_edit(event)
    assert index.search(e.db, "1", ["2"], "2", "新宿", 0, set()) == []
    assert index.search(e.db, "1", ["2"], "2", "渋谷", 0, set()) == [("2", 50)]
    assert not await e.rag.related(e.previous, "渋谷", {"50"})
    e.channel.permissions_for.return_value.read_message_history = False
    assert not await e.rag.related(e.previous, "渋谷", set())
    e.channel.fetch_message.assert_not_awaited()
    e.channel.permissions_for.return_value.read_message_history = True
    await e.rag.on_raw_message_delete(event)
    assert not e.db.scalar("SELECT count(*) FROM rag_fts")
    await e.rag.on_message(e.previous)
    e.db.run("INSERT INTO excluded_posts VALUES('1','50',0)")
    assert not e.db.scalar("SELECT count(*) FROM rag_posts")
    await e.command("import")
    assert not e.db.scalar("SELECT count(*) FROM rag_fts")
    await e.rag.on_message(e.post(61, "夕食はカレー"))
    e.memory.reset_history("1", "2")
    await e.rag.on_message(e.post(61, "夕食はカレー"))
    assert not e.db.scalar("SELECT count(*) FROM rag_fts")


async def test_restart_retention_purge_and_missing_source(env):
    from bot.cogs.admin import purge

    e = env
    await e.command("enable")
    reopened = Repository(e.tmp_path)
    try:
        assert index.enabled(reopened, "1", "2")
        assert index.search(reopened, "1", ["2"], "2", "集合", 0, set()) == [("2", 50)]
    finally:
        reopened.db.close()
    e.channel.fetch_message.side_effect = discord.NotFound(
        NS(status=404, reason="missing"), "missing"
    )
    assert await e.rag.related(e.previous, "集合", set()) == []
    assert not e.db.scalar("SELECT count(*) FROM rag_posts")
    await e.rag.on_message(e.previous)
    e.db.run("UPDATE rag_posts SET created_at=0")
    e.memory.cleanup()
    assert not e.db.scalar("SELECT count(*) FROM rag_fts")
    await e.rag.on_message(e.previous)
    e.bot.memory = e.memory
    purge(e.bot, "1")
    assert not index.enabled(e.db, "1", "2")
    assert not e.db.scalar("SELECT count(*) FROM rag_fts")


async def test_bulk_delete_and_permission_loss_during_fetch(env):
    e = env
    await e.command("enable")
    await e.rag.on_message(e.post(51, "集合場所を変更"))

    async def revoke(post):
        e.channel.permissions_for.return_value.read_message_history = False
        return e.previous

    e.channel.fetch_message.side_effect = revoke
    assert not await e.rag.related(e.previous, "集合場所", set())
    await e.rag.on_raw_bulk_message_delete(
        NS(guild_id=1, channel_id=2, message_ids={50, 51})
    )
    assert not e.db.scalar("SELECT count(*) FROM rag_fts")


async def test_public_source_used_in_unselected_destination(env):
    e = env
    await e.command("enable")
    ask = e.post(80, "<@9> 集合場所は？")
    ask.channel = NS(
        id=8,
        name="雑談",
        permissions_for=e.channel.permissions_for,
        typing=contextlib.nullcontext,
        history=e.history,
    )
    await e.chat.on_message(ask)
    assert not index.enabled(e.db, "1", "8")
    e.channel.fetch_message.assert_awaited_once_with(50)
    messages = e.ai.chat.await_args.args[2]
    quote = json.loads(messages[1].content[0].text)["channel_posts"][0]
    assert quote["channel"] == "ゲーム" and not quote["same_channel"]
    assert quote["quote"] == e.previous.content
    await e.command("disable")
    assert await e.rag.related(ask, "集合場所", set()) == []


async def test_private_source_and_permission_revocation(env):
    e = env
    await e.command("enable")
    ask = e.post(80, "集合場所")
    ask.channel = NS(id=8, permissions_for=e.channel.permissions_for)
    e.channel.is_nsfw.return_value = True
    assert not await e.rag.related(ask, "集合場所", set())
    e.channel.is_nsfw.return_value = False
    e.channel.overwrites = {object(): discord.PermissionOverwrite(view_channel=False)}
    assert not await e.rag.related(ask, "集合場所", set())
    e.channel.fetch_message.assert_not_called()
    assert await e.rag.related(e.previous, "集合場所", set())
    e.channel.overwrites = {}
    hits = await e.rag.related(ask, "集合場所", set())
    assert hits and e.rag.allowed(ask, hits)

    def restrict(member):
        return NS(
            view_channel=member != e.guild.default_role, read_message_history=True
        )

    e.channel.permissions_for.side_effect = restrict
    assert not e.rag.allowed(ask, hits)
    assert not await e.rag.related(ask, "集合場所", set())
