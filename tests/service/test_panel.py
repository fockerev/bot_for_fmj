from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import discord
import pytest

from bot.cogs.channel_rag import ChannelRag
from bot.cogs.panel import SettingsPanel
from bot.modules.config import AppConfig
from bot.modules.repository import Repository


@pytest.fixture
def interaction(tmp_path):
    repo = Repository(tmp_path)
    repo.ensure("1", "2")
    bot = NS(repo=repo, app_config=AppConfig.load("bot/setting.yaml"), chat=Mock())
    bot.chat.rag = ChannelRag(bot)
    guild = NS(id=1, name="テスト", default_role=object(), me=object())
    channel = Mock(
        spec=discord.TextChannel, id=2, guild=guild, mention="<#2>", overwrites={}
    )
    channel.is_nsfw.return_value = False
    channel.permissions_for.return_value = NS(
        view_channel=True, read_message_history=True
    )
    user = NS(id=3, roles=[], guild_permissions=NS(administrator=True))
    yield NS(
        client=bot,
        user=user,
        guild=guild,
        channel=channel,
        response=AsyncMock(),
        edit_original_response=AsyncMock(),
    )
    repo.db.close()


async def open_panel(i):
    await SettingsPanel.panel.callback(SettingsPanel(), i)
    kwargs = i.response.send_message.await_args.kwargs
    assert kwargs["ephemeral"]
    return kwargs.get("view")


async def click(i, panel, label):
    assert await panel.interaction_check(i)
    assert len(panel.to_components()) <= 5
    for item in panel.children:
        if isinstance(item, discord.ui.Select):
            for option in item.options:
                if option.label.startswith(label):
                    item._values = [option.value]
                    await item.callback(i)
                    return i.response.edit_message.await_args.kwargs["view"]
        elif item.label == label:
            await item.callback(i)
            return i.response.edit_message.await_args.kwargs["view"]
    pytest.fail(f"Missing control {label}")


async def test_panel_permissions_and_stale(interaction):
    i = interaction
    i.user.guild_permissions.administrator = False
    assert await open_panel(i) is None
    i.client.repo.run("""UPDATE guild_settings SET role_ids_json='["4"]'""")
    i.user.roles = [NS(id=4)]
    view = await open_panel(i)
    assert "雑談検索" not in [b.label for b in view.children]
    i.user.id = 5
    assert not await view.interaction_check(i)
    i.user.id = 3
    i.user.roles = []
    assert not await view.interaction_check(i)
    i.user.roles = [NS(id=4)]
    i.client.repo.bump("1")
    assert not await view.interaction_check(i)


async def test_toggle_and_reset(interaction):
    i = interaction
    view = await open_panel(i)
    for label in ("会話・検索・人格", "会話継続", "有効にする", "キャンセル"):
        view = await click(i, view, label)
    assert not view.fields["conversation.continuation.enabled"]["value"]
    for label in ("会話・検索・人格", "会話継続", "有効にする", "保存"):
        view = await click(i, view, label)
    assert view.fields["conversation.continuation.enabled"]["value"]
    i.client.chat.reset.assert_called_once_with("1")
    for label in ("会話・検索・人格", "会話継続", "共通設定に戻す", "保存"):
        view = await click(i, view, label)
    assert not view.fields["conversation.continuation.enabled"]["overridden"]


async def test_paged_models(interaction):
    i = interaction
    i.client.app_config.model_options.update({f"custom-{n}": {} for n in range(12)})
    view = await open_panel(i)
    for label in ("モデル", "会話", "次へ", "custom-11", "保存"):
        view = await click(i, view, label)
    assert view.fields["models.chat"]["value"] == "custom-11"


@pytest.mark.parametrize(
    "label,key,value",
    [
        ("固定人格", "system_prompt", "短く返答"),
        ("継続時間", "conversation.continuation.timeout_seconds", 300),
    ],
)
async def test_modal(interaction, label, key, value):
    i = interaction
    view = await open_panel(i)
    for action in ("会話・検索・人格", label, "編集"):
        view = await click(i, view, action)
    modal = i.response.send_modal.await_args.args[0]
    modal.box._value = str(value)
    await modal.on_submit(i)
    preview = i.response.edit_message.await_args.kwargs["view"]
    saved = await click(i, preview, "保存")
    assert saved.fields[key]["value"] == value


async def test_rag_confirmation(interaction):
    i = interaction
    view = await open_panel(i)
    for label in ("雑談検索", "新着のみ", "通知して実行"):
        view = await click(i, view, label)
    i.channel.send.assert_awaited_once()
    assert i.client.repo.scalar("SELECT count(*) FROM rag_channels") == 1
    view = i.edit_original_response.await_args.kwargs["view"]
    for label in ("雑談検索", "停止・削除", "キャンセル"):
        view = await click(i, view, label)
    assert i.client.repo.scalar("SELECT count(*) FROM rag_channels") == 1
