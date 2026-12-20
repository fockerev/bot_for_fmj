"""Discord is offline. Exercise commands against real sqlite state."""

from types import SimpleNamespace as Obj

import discord
import pytest

from bot.modules.config import AppConfig
from bot.modules.repository import Repository


@pytest.fixture
def ctx(tmp_path):
    db = Repository(tmp_path)
    db.ensure("1", "2")
    db.run("""UPDATE guild_settings SET role_ids_json='["9"]'""")
    db.run("INSERT INTO characters VALUES('1','secret',0)")
    db.run("""INSERT INTO memories(guild_id,id,scope,subject_id,channel_id,text)
              VALUES('1','mine','channel','3','2','hello'),
                    ('1','other','channel','4','2','private')""")
    member = Obj(id=3, roles=[], guild_permissions=Obj(administrator=False))
    channel = Obj(
        id=2,
        type=discord.ChannelType.text,
        permissions_for=lambda m: Obj(view_channel=True),
    )
    guild = Obj(id=1, default_role=Obj(id=1))
    channel.guild = guild
    replies = []

    async def send(text, **kwargs):
        replies.append((text, kwargs))

    cfg = AppConfig.load("bot/setting.yaml")
    bot = Obj(
        repo=db,
        app_config=cfg,
        chat=Obj(reset=lambda g: None),
        usage=Obj(summary=lambda g: "USD"),
    )
    return Obj(
        bot=bot,
        author=member,
        guild=guild,
        channel=channel,
        interaction=True,
        send=send,
        replies=replies,
    )


@pytest.mark.parametrize("level", range(3))
@pytest.mark.parametrize(
    "name,args,minimum",
    [
        ("help", {}, 0),
        ("config", {}, 0),
        ("history", {}, 0),
        ("profile", {}, 0),
        ("memory", {}, 0),
        ("memory_forget", {"id": "mine"}, 0),
        ("profile_reset", {}, 0),
        ("memory_reset", {}, 1),
        ("history_reset", {}, 1),
        ("chara", {"text": "new"}, 1),
        ("chara_show", {}, 1),
        ("chara_reset", {}, 1),
        ("config_reset", {}, 1),
        (
            "config_set_model",
            {"provider": "openai", "model": "gpt-4.1", "purpose": "chat"},
            1,
        ),
        ("config_set", {"key": "tools.web_search", "value": "false"}, 1),
        ("usage", {}, 1),
        ("admin_role", {"action": "add", "role": Obj(id=8)}, 2),
        ("guild_purge", {}, 2),
    ],
)
async def test_t20(ctx, level, name, args, minimum):
    from bot.cogs.admin import dispatch

    ctx.author.guild_permissions.administrator = level == 2
    ctx.author.roles = [Obj(id=9)] if level == 1 else []
    before = ctx.bot.repo.db.total_changes
    await dispatch(ctx, name, **args)
    text, options = ctx.replies[-1]
    if level < minimum:
        assert text == "この操作を実行できません"
        assert ctx.bot.repo.db.total_changes == before
    else:
        assert text != "この操作を実行できません"
        if name in ("memory", "profile", "config"):
            assert "private" not in text and "secret" not in text
        if name in ("chara", "config_set", "config_set_model", "admin_role"):
            assert ctx.bot.repo.revision("1") == 1
    if name != "help":
        assert options["ephemeral"]


@pytest.mark.parametrize("change", ["role", "revision", "expired", "ok"])
async def test_confirmation(ctx, change):
    from bot.cogs.admin import dispatch

    ctx.author.roles = [Obj(id=9)]
    await dispatch(ctx, "chara_reset")
    view = ctx.replies[-1][1]["view"]
    click = Obj(
        user=ctx.author,
        guild=ctx.guild,
        channel=ctx.channel,
        response=Obj(send_message=ctx.send),
    )
    db = ctx.bot.repo
    if change == "role":
        ctx.author.roles = []
    elif change == "revision":
        db.bump("1")
    elif change == "expired":
        await view.on_timeout()
    before = db.revision("1")
    await view.children[0].callback(click)
    await view.children[0].callback(click)
    assert db.revision("1") == before + (change == "ok")
    assert db.scalar("SELECT system_prompt FROM characters") == (
        None if change == "ok" else "secret"
    )


@pytest.mark.parametrize("target", ["other", "foreign", "absent"])
async def test_t21(ctx, target):
    from bot.cogs.admin import dispatch

    db = ctx.bot.repo
    db.ensure("4", "2")
    db.run("""INSERT INTO memories(guild_id,id,scope,subject_id,channel_id,text)
              VALUES('4','foreign','channel','3','2','foreign')""")
    ctx.author.guild_permissions.administrator = True
    before = db.db.total_changes
    await dispatch(ctx, "memory_forget", id=target)
    assert ctx.replies[-1][0] == "この操作を実行できません"
    assert db.db.total_changes == before


@pytest.mark.parametrize(
    "key,value",
    [
        ("continuation.enabled", "{}"),
        ("tools.web_search", "1"),
        ("usage.global_limit_usd", "1"),
        ("continuation.max_turns", "0"),
    ],
)
async def test_invalid_option(ctx, key, value):
    from bot.cogs.admin import dispatch

    ctx.author.guild_permissions.administrator = True
    await dispatch(ctx, "config_set", key=key, value=value)
    assert ctx.bot.repo.revision("1") == 0
    assert ctx.bot.repo.scalar("select overrides_json from guild_settings") == "{}"


async def test_private_prefix(ctx):
    from bot.cogs.admin import dispatch

    ctx.interaction = None
    ctx.author.guild_permissions.administrator = True
    await dispatch(ctx, "chara", text="new")
    assert ctx.bot.repo.revision("1") == 0
    assert "/chara" in ctx.replies[-1][0]


async def test_search(ctx):
    from bot.cogs.admin import dispatch

    async def search(context, query):
        await context.send(query)

    ctx.bot.chat.search = search
    await dispatch(ctx, "search", query=" ")
    assert ctx.replies[-1][0] == "この操作を実行できません"
    await dispatch(ctx, "search", query="abc")
    assert ctx.replies[-1][0] == "abc"


async def test_changed_target_ids(ctx):
    from bot.cogs.admin import dispatch

    await dispatch(ctx, "profile_reset")
    view = ctx.replies[-1][1]["view"]
    click = Obj(
        user=ctx.author,
        guild=ctx.guild,
        channel=ctx.channel,
        response=Obj(send_message=ctx.send),
    )
    db = ctx.bot.repo
    db.run("UPDATE memories SET subject_id='3' WHERE id='other'")
    await view.children[0].callback(click)
    assert db.scalar("SELECT count(*) FROM memories") == 2


@pytest.mark.parametrize("level", range(3))
@pytest.mark.parametrize("scope", ["channel", "guild"])
@pytest.mark.parametrize("public", [True, False])
async def test_memory_add(ctx, level, scope, public):
    from bot.cogs.admin import dispatch
    from bot.modules.memory_service import MemoryService

    db = ctx.bot.repo
    ctx.author.guild_permissions.administrator = level == 2
    ctx.author.roles = [Obj(id=9)] if level == 1 else []
    ctx.bot.memory = MemoryService(db, ctx.bot.app_config, None)
    if public:
        ctx.bot.memory.public.add(("1", "2"))
    await dispatch(ctx, "memory_add", text="added", scope=scope)
    assert db.scalar("SELECT scope FROM memories WHERE text='added'") == (
        scope if scope == "channel" or (public and level) else None
    )


async def test_purge(ctx):
    from bot.cogs.admin import dispatch
    from bot.modules.memory_service import MemoryService

    db = ctx.bot.repo
    db.ensure("5")
    db.run("INSERT INTO excluded_posts VALUES('1','9',100)")
    db.run("INSERT INTO token_usage(guild_id,call_id) VALUES('1','a')")
    ctx.bot.memory = MemoryService(db, ctx.bot.app_config, None)
    ctx.author.guild_permissions.administrator = True
    await dispatch(ctx, "guild_purge")
    view = ctx.replies[-1][1]["view"]
    click = Obj(
        user=ctx.author,
        guild=ctx.guild,
        channel=ctx.channel,
        response=Obj(send_message=ctx.send),
    )
    await view.children[0].callback(click)
    assert db.scalar("SELECT count(*) FROM memories") == 0
    assert db.scalar("SELECT guild_id FROM guild_settings") == "5"
    assert db.scalar("SELECT count(*) FROM excluded_posts") == 1
    assert db.scalar("SELECT count(*) FROM token_usage") == 1
    assert db.scalar("SELECT purged_at FROM guilds WHERE guild_id='1'")


@pytest.mark.parametrize("target", ["mine", "other"])
async def test_forget_from_slash_command(ctx, target):
    from bot.cogs.admin import dispatch
    from bot.modules.memory_service import MemoryService

    db = ctx.bot.repo
    ctx.bot.memory = MemoryService(db, ctx.bot.app_config, None)
    await dispatch(ctx, "memory_forget", id=target)
    assert db.scalar("SELECT COUNT(*) FROM memories") == 2
    text, opts = ctx.replies[-1]
    if target == "other":
        assert text == "この操作を実行できません" and "view" not in opts
        return
    assert "hello" not in text
    press = opts["view"].children[0].callback
    click = Obj(
        user=Obj(id=4),
        guild=ctx.guild,
        channel=ctx.channel,
        response=Obj(send_message=ctx.send),
    )
    await press(click)
    assert db.scalar("SELECT COUNT(*) FROM memories") == 2
    click.user = ctx.author
    await press(click)
    await press(click)
    assert db.revision("1") == 1
    assert db.scalar("SELECT id FROM memories") == "other"


async def test_history_new_image_cancels_reset(ctx):
    from bot.cogs.admin import dispatch
    from bot.modules.memory_service import MemoryService

    db = ctx.bot.repo
    ctx.bot.memory = MemoryService(db, ctx.bot.app_config, None)
    ctx.author.roles = [Obj(id=9)]
    db.run(
        "INSERT INTO turns(guild_id,request_id,channel_id,status) VALUES('1','r','2','sent')"
    )
    mid = db.message("1", "2", "r", "user", "abc", 100)
    await dispatch(ctx, "history_reset")
    view = ctx.replies[-1][1]["view"]
    db.image("1", mid, b"abc", "image/png", "text", 101)
    click = Obj(
        user=ctx.author,
        guild=ctx.guild,
        channel=ctx.channel,
        response=Obj(send_message=ctx.send),
    )
    await view.children[0].callback(click)
    assert db.scalar("SELECT count(*) FROM attachments") == 1


@pytest.mark.parametrize("level", range(3))
@pytest.mark.parametrize("visible", [True, False])
async def test_memory_extract_command(ctx, level, visible):
    import asyncio

    from bot.cogs.admin import dispatch
    from bot.modules.memory_service import MemoryService

    bot = ctx.bot
    bot.worker_wakeup = asyncio.Event()
    bot.memory = MemoryService(bot.repo, bot.app_config, None)
    db = bot.repo
    db.run("INSERT INTO turns VALUES('1','req','2','sent',?,?,NULL,NULL)", db.now(), db.now())
    db.message("1", "2", "req", "user", "secret", db.now(), "3")
    db.message("1", "2", "req", "assistant", "reply", db.now())
    ctx.author.guild_permissions.administrator = level == 2
    ctx.author.roles = [Obj(id=9)] if level == 1 else []
    ctx.channel.permissions_for = lambda member: Obj(view_channel=visible)
    await dispatch(ctx, "memory_extract")
    text, options = ctx.replies[-1]
    assert options["ephemeral"] and "secret" not in text
    assert bot.worker_wakeup.is_set() == visible
    if visible:
        assert "2件" in text
        await dispatch(ctx, "memory_extract")
        assert "ありません" in ctx.replies[-1][0]
        assert db.scalar("SELECT count(*) FROM background_jobs") == 1
    else:
        assert text == "この操作を実行できません"
        assert db.scalar("SELECT count(*) FROM background_jobs") == 0


async def test_memory_edit_is_private_and_scoped(ctx):
    from bot.cogs.admin import dispatch
    from bot.modules.memory_service import MemoryService

    db = ctx.bot.repo
    ctx.bot.memory = MemoryService(db, ctx.bot.app_config, None)
    await dispatch(ctx, "memory_edit", id="other", text="changed")
    assert db.scalar("SELECT text FROM memories WHERE id='other'") == "private"
    await dispatch(ctx, "memory_edit", id="mine", text="changed")
    assert db.scalar("SELECT text FROM memories WHERE id='mine'") == "changed"
    assert ctx.replies[-1][1]["ephemeral"]
