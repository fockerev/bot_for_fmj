"""Private Discord settings UI. Each interaction renders a fresh snapshot."""

import discord
from discord import app_commands
from discord.ext import commands

from .admin import DENIED, access

if __package__ == "bot.cogs":
    from bot.modules import channel_rag
    from bot.monitor.settings import editor, save_settings
else:
    from modules import channel_rag
    from monitor.settings import editor, save_settings

MODELS = {
    "models.chat": "会話",
    "models.vision": "画像解析",
    "models.web_search": "Web検索",
    "models.memory_extraction": "記憶抽出",
    "models.summarization": "要約",
    "models.relevance": "会話の関連性判定",
    "models.embedding": "埋め込み",
}
OPTIONS = {
    "conversation.continuation.enabled": "会話継続",
    "conversation.continuation.timeout_seconds": "継続時間（秒）",
    "conversation.continuation.max_turns": "継続上限（ターン）",
    "tools.web_search": "Web検索",
    "system_prompt": "固定人格",
}
LABELS = OPTIONS | MODELS
STALE = "設定が変わりました。/panel を開き直してください。"


def display(value):
    if isinstance(value, bool):
        return "有効" if value else "無効"
    escaped = discord.utils.escape_markdown(str(value))
    return escaped if len(escaped) <= 800 else escaped[:790] + "…（以下省略）"


class Input(discord.ui.Modal):
    def __init__(self, panel, key):
        super().__init__(title=LABELS[key], timeout=300)
        self.panel, self.key = panel, key
        field = panel.fields[key]
        text = field["type"] == "text"
        self.box = discord.ui.TextInput(
            label="Botの話し方や性格"
            if text
            else f"{field['min']}〜{field['max']} の整数",
            default=str(field["value"])[:4000],
            max_length=4000 if text else 6,
            style=discord.TextStyle.paragraph if text else discord.TextStyle.short,
        )
        self.add_item(self.box)

    async def on_submit(self, i):
        if not await self.panel.check(i):
            return
        field = self.panel.fields[self.key]
        value = self.box.value.strip()
        if field["type"] == "integer":
            if not value.isdecimal() or not field["min"] <= int(value) <= field["max"]:
                return await i.response.send_message(
                    "範囲内の整数を入力してください。", ephemeral=True
                )
            value = int(value)
        elif not value:
            return await i.response.send_message(
                "人格を入力してください。", ephemeral=True
            )
        await self.panel.preview(i, self.key, value)


class Panel(discord.ui.View):
    def __init__(self, bot, i, level):
        super().__init__(timeout=300)
        self.bot = bot
        self.owner = (i.guild.id, i.channel.id, i.user.id)
        self.g = str(i.guild.id)
        self.level = level
        state = editor(bot.repo, bot.app_config, self.g)
        self.revision = state["revision"]
        self.fields = {key: state["fields"][key] for key in LABELS}
        self.embed = discord.Embed(title="サーバー設定", color=0x5865F2)
        self.embed.set_author(name=i.guild.name[:256])
        self.embed.set_footer(
            text="本人のみ表示 · 5分間操作がなければ終了 · 再表示は /panel"
        )

    async def check(self, i):
        if not i.guild or (i.guild.id, i.channel.id, i.user.id) != self.owner:
            await i.response.send_message(DENIED, ephemeral=True)
            return False
        try:
            level, _ = access(self.bot, i.guild, i.channel, i.user)
        except ValueError:
            level = 0
        if level < self.level or (self.bot.repo.revision(self.g) or 0) != self.revision:
            await i.response.send_message(
                DENIED if level < self.level else STALE, ephemeral=True
            )
            return False
        return True

    async def interaction_check(self, i):
        return await self.check(i)

    def button(self, label, callback, style=discord.ButtonStyle.secondary, row=0):
        item = discord.ui.Button(label=label, style=style, row=row)
        item.callback = callback
        self.add_item(item)

    def menu(self, title, choices, callback, row=0):
        item = discord.ui.Select(
            placeholder=title,
            row=row,
            options=[
                discord.SelectOption(label=label[:100], value=str(n))
                for n, label in enumerate(choices)
            ],
        )

        async def select(i):
            await callback(i, int(item.values[0]))

        item.callback = select
        self.add_item(item)

    def home(self, note=""):
        self.embed.description = (
            note or "変更したい項目を選んでください。保存前に変更内容を確認できます。"
        )
        for key in ("models.chat", *OPTIONS):
            value = display(self.fields[key]["value"])
            self.embed.add_field(
                name=LABELS[key] + ("モデル" if key in MODELS else ""),
                value=value[:120] or "未設定",
                inline=key != "system_prompt",
            )
        self.button("会話・検索・人格", self.options, discord.ButtonStyle.primary)
        self.button("モデル", self.models)
        if self.level == 2:
            self.button("雑談検索", self.rag)
        self.button("閉じる", self.close_panel, row=1)
        return self

    async def close_panel(self, i):
        await i.response.edit_message(
            content="設定画面を閉じました。", embed=None, view=None
        )

    async def show(self, i, panel):
        await i.response.edit_message(embed=panel.embed, view=panel)

    def fresh(self, i):
        return Panel(self.bot, i, self.level)

    async def back(self, i):
        await self.show(i, self.fresh(i).home())

    async def options(self, i):
        p = self.fresh(i)
        p.embed.title = "会話・検索・人格"
        p.embed.description = (
            "会話継続を有効にすると、直前の会話に関連する発言にも応答できます。"
        )
        keys = list(OPTIONS)

        async def choose(interaction, n):
            await p.field(interaction, keys[n])

        p.menu(
            "設定項目を選択",
            [f"{OPTIONS[k]}　{display(p.fields[k]['value'])[:30]}" for k in keys],
            choose,
        )
        p.button("戻る", p.back, row=1)
        await self.show(i, p)

    async def models(self, i):
        p = self.fresh(i)
        p.embed.title = "用途別モデル"
        p.embed.description = (
            "設定ファイルの候補を表示します。APIの利用権限は別途必要です。"
        )
        keys = list(MODELS)

        async def choose(interaction, n):
            await p.field(interaction, keys[n])

        p.menu(
            "用途を選択", [f"{MODELS[k]}　{p.fields[k]['value']}" for k in keys], choose
        )
        p.button("戻る", p.back, row=1)
        await self.show(i, p)

    async def field(self, i, key, page=0):
        p = self.fresh(i)
        field = p.fields[key]
        p.embed.title = LABELS[key] + ("モデル" if key in MODELS else "")
        p.embed.description = (
            "現在の設定（" + field["source"] + "）\n" + display(field["value"])
        )
        if key in MODELS:
            choices = field["choices"][page * 25 : (page + 1) * 25]

            async def select(interaction, n):
                await p.preview(interaction, key, choices[n])

            p.menu("モデルを選択", choices, select)
            if page:
                p.button("前へ", lambda e: p.field(e, key, page - 1), row=1)
            if len(field["choices"]) > (page + 1) * 25:
                p.button("次へ", lambda e: p.field(e, key, page + 1), row=1)
        elif field["type"] == "boolean":
            value = not field["value"]
            p.button(
                display(value) + "にする",
                lambda e: p.preview(e, key, value),
                discord.ButtonStyle.primary,
            )
        else:
            p.button(
                "編集",
                lambda e: e.response.send_modal(Input(p, key)),
                discord.ButtonStyle.primary,
            )
        if field["overridden"]:
            p.button("共通設定に戻す", lambda e: p.preview(e, key, None), row=2)
        p.button("戻る", p.models if key in MODELS else p.options, row=2)
        await self.show(i, p)

    async def preview(self, i, key, value):
        p = self.fresh(i)
        p.embed.title = "変更の確認 · " + LABELS[key]
        p.embed.add_field(
            name="現在", value=display(p.fields[key]["value"]), inline=False
        )
        p.embed.add_field(
            name="変更後",
            value="個別設定を解除して継承" if value is None else display(value),
            inline=False,
        )
        if key == "models.chat":
            p.embed.description = "会話モデルを継承している用途にも反映されます。"
        if key == "models.embedding":
            p.embed.description = (
                "既存の記憶の再処理でAPI料金が発生する場合があります。"
            )

        async def save(interaction):
            try:
                saved = save_settings(
                    p.bot.repo,
                    p.bot.app_config,
                    p.g,
                    {"revision": p.revision, "changes": {key: value}},
                )
            except ValueError:
                return await interaction.response.send_message(
                    "設定値を確認してください。", ephemeral=True
                )
            if not saved:
                return await interaction.response.send_message(STALE, ephemeral=True)
            p.bot.chat.reset(p.g)
            await p.show(
                interaction, p.fresh(interaction).home(LABELS[key] + "を保存しました。")
            )

        p.button("保存", save, discord.ButtonStyle.success)
        p.button("キャンセル", p.back)
        await self.show(i, p)

    async def rag(self, i):
        if not isinstance(i.channel, (discord.TextChannel, discord.Thread)):
            return await i.response.send_message(
                "対象のテキストチャンネルかスレッドで開いてください。", ephemeral=True
            )
        p = self.fresh(i)
        c = str(i.channel.id)
        active = channel_rag.enabled(p.bot.repo, p.g, c)
        count = p.bot.repo.scalar(
            "SELECT count(*) FROM rag_posts WHERE guild_id=? AND channel_id=?", p.g, c
        )
        scope = (
            "サーバー全体"
            if channel_rag.public_source(i.guild, i.channel)
            else "この場所のみ"
        )
        p.embed.title = "雑談検索 · 取り込み元"
        p.embed.description = f"<#{c}>　{display(active)}　登録 {count}件\n参照範囲　{scope}\n取り込み元を変えるには対象の場所で /panel を開いてください。"
        limits = ([0] if not active else []) + [100, 500, 1000, 5000]

        async def select(interaction, n):
            await p.confirm_rag(
                interaction, "import" if active else "enable", limits[n]
            )

        p.menu(
            "追加取り込み" if active else "有効化する範囲を選択",
            ["新着のみ" if not n else f"直近 {n} 件" for n in limits],
            select,
        )
        if active:
            p.button(
                "停止・削除",
                lambda e: p.confirm_rag(e, "disable", 0),
                discord.ButtonStyle.danger,
                row=1,
            )
        p.button("戻る", p.back, row=1)
        await self.show(i, p)

    async def confirm_rag(self, i, action, limit):
        p = self.fresh(i)
        stop = action == "disable"
        p.embed.title = "雑談検索 · 変更の確認"
        p.embed.description = (
            i.channel.mention
            + "\n"
            + (
                "この場所の検索データをすべて削除します。対話履歴と長期記憶は残ります。"
                if stop
                else (f"直近{limit}件と新着" if limit else "新着のみ")
                + "を対象にします。チャンネルに通知し、回答時に関連投稿と表示名をOpenAIに送ります。公開履歴はサーバー全体で参照できます。"
            )
        )

        async def run(interaction):
            await interaction.response.defer()
            if (p.bot.repo.revision(p.g) or 0) != p.revision:
                return await interaction.followup.send(STALE, ephemeral=True)
            try:
                result = await p.bot.chat.rag.change(
                    interaction.guild,
                    interaction.channel,
                    action,
                    limit,
                    interaction.channel.send,
                )
            except (ValueError, PermissionError) as exc:
                result = str(exc)
            new = p.fresh(interaction).home(result)
            await interaction.edit_original_response(embed=new.embed, view=new)

        p.button(
            "停止して削除" if stop else "通知して実行",
            run,
            discord.ButtonStyle.danger if stop else discord.ButtonStyle.primary,
        )
        p.button("キャンセル", p.back)
        await self.show(i, p)


class SettingsPanel(commands.Cog):
    @app_commands.command(description="ボタンとメニューでサーバー設定を変更します")
    @app_commands.guild_only()
    async def panel(self, interaction: discord.Interaction):
        bot = interaction.client
        try:
            level, _ = access(
                bot, interaction.guild, interaction.channel, interaction.user
            )
        except ValueError:
            level = 0
        if not level:
            return await interaction.response.send_message(
                "サーバー管理者またはBot管理ロールが必要です。", ephemeral=True
            )
        panel = Panel(bot, interaction, level).home()
        await interaction.response.send_message(
            embed=panel.embed, view=panel, ephemeral=True
        )


async def setup(bot):
    await bot.add_cog(SettingsPanel())
