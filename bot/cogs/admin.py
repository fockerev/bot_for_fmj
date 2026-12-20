"""Guild commands. Keep authorization and each SQLite operation in one event-loop tick."""

import json
import re
import time
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands

DENIED = "この操作を実行できません"
DONE = "完了しました"
LEVELS = {
    **dict.fromkeys(
        [
            "help",
            "config",
            "history",
            "search",
            "image",
            "profile",
            "memory",
            "memory_add",
            "memory_edit",
            "memory_extract",
            "memory_forget",
            "profile_reset",
        ],
        0,
    ),
    **dict.fromkeys(
        [
            "panel",
            "history_reset",
            "memory_reset",
            "chara",
            "chara_show",
            "chara_reset",
            "config_set_model",
            "config_set",
            "config_reset",
            "usage",
        ],
        1,
    ),
    **dict.fromkeys(["admin_role", "guild_purge"], 2),
}


def access(bot, guild, channel, member):
    if (
        not guild
        or channel.guild.id != guild.id
        or not channel.permissions_for(member).view_channel
    ):
        raise ValueError
    opt = bot.app_config.effective(bot.repo, str(guild.id))
    if member.guild_permissions.administrator:
        return 2, opt
    return int(any(str(role.id) in opt["roles"] for role in member.roles)), opt


def overrides(db, g):
    return json.loads(
        db.scalar("SELECT overrides_json FROM guild_settings WHERE guild_id=?", g)
        or "{}"
    )


def update(bot, g, name, args, opt):
    db = bot.repo
    data = overrides(db, g)
    roles = set(opt["roles"])
    if name == "config_set_model":
        purpose = args.get("purpose", "chat")
        model = args["model"]
        if (
            args["provider"] != "openai"
            or purpose not in opt["models"]
            or not bot.app_config.allows_model(purpose, model)
        ):
            raise ValueError
        data["models." + purpose] = model
    elif name == "config_set":
        key = (
            args["key"].removeprefix("conversation.")
            if args["key"].startswith("conversation.continuation.")
            else args["key"]
        )
        value = args["value"]
        if key in (
            "continuation.enabled",
            "continuation.timeout_seconds",
            "continuation.max_turns",
            "tools.web_search",
        ):
            if not re.fullmatch(r"true|false|[1-9][0-9]*", value.lower()):
                raise ValueError
            data[("conversation." if key.startswith("continuation.") else "") + key] = (
                json.loads(value.lower())
            )
        else:
            raise ValueError
    elif name == "admin_role":
        role = str(args["role"].id)
        if role == g or args["action"] not in ("add", "remove"):
            raise ValueError
        if args["action"] == "add":
            roles.add(role)
        else:
            roles.remove(role)
    elif name == "chara":
        if not args["text"].strip() or len(args["text"]) > 4000:
            raise ValueError
    elif name == "config_reset":
        data = {}
    elif name != "chara_reset":
        raise ValueError
    character = args["text"] if name == "chara" else None
    if name in ("chara_reset", "config_reset"):
        character = ""
    bot.app_config.save_guild(db, g, data, roles=roles, character=character)
    bot.chat.reset(g)


def purge(bot, g):
    db = bot.repo
    with db.tx():
        db.ensure(g)
        paths = [
            r[0]
            for r in db.rows(
                "SELECT relative_path FROM attachments WHERE guild_id=? AND relative_path IS NOT NULL",
                g,
            )
        ]
        db.run("DELETE FROM background_jobs WHERE guild_id=? AND kind!='delete'", g)
        bot.memory.queue_files(g, paths)
        for table in (
            "turns",
            "summaries",
            "memories",
            "channels",
            "characters",
            "users",
            "guild_settings",
        ):
            db.run(f"DELETE FROM {table} WHERE guild_id=?", g)
        db.run(
            "UPDATE guilds SET revision=revision+1,purged_at=? WHERE guild_id=?",
            db.now(),
            g,
        )
    bot.chat.reset(g)
    bot.memory.delete_files()


def targets(bot, g, c, u, name, args, level):
    db = bot.repo

    def ids(sql, *params):
        return frozenset(row[0] for row in db.rows(sql, g, *params))

    if name == "memory_forget":
        requested = frozenset([args["id"]])
        for mid in requested:
            row = db.run(
                "SELECT scope,subject_id,channel_id FROM memories WHERE guild_id=? AND id=?",
                g,
                mid,
            ).fetchone()
            if (
                not row
                or (
                    row[0] == "guild"
                    and (not level or not bot.memory.visible_shared(g, mid))
                )
                or (row[0] == "channel" and (row[1] != u or row[2] != c))
            ):
                raise ValueError
        if not requested:
            raise ValueError
        return "指定した記憶", requested
    if name == "memory_reset":
        return "サーバーの共有記憶", ids(
            "SELECT id FROM memories WHERE guild_id=? AND scope='guild'"
        )
    if name == "profile_reset":
        return "サーバー内の自分の記憶", ids(
            "SELECT id FROM memories WHERE guild_id=? AND scope='channel' AND subject_id=?",
            u,
        )
    if name == "history_reset":
        result = set()
        for table, key in (
            ("rag_posts", "post_id"),
            ("turns", "request_id"),
            ("summaries", "id"),
            ("messages", "id"),
        ):
            result.update(
                (table, x)
                for x in ids(
                    f"SELECT {key} FROM {table} WHERE guild_id=? AND channel_id=?", c
                )
            )
        result.update(
            ("attachments", aid)
            for aid in ids(
                """SELECT a.id FROM attachments a JOIN messages m
                ON a.guild_id=m.guild_id AND a.message_id=m.id
                WHERE a.guild_id=? AND m.channel_id=?""",
                c,
            )
        )
        return "このチャンネルの対話・画像・要約・雑談検索データ", result
    if name == "guild_purge":
        result = set()
        for table, key in (
            ("rag_posts", "post_id"),
            ("turns", "request_id"),
            ("summaries", "id"),
            ("messages", "id"),
            ("attachments", "id"),
            ("memories", "id"),
            ("characters", "guild_id"),
            ("users", "user_id"),
            ("guild_settings", "guild_id"),
            ("channels", "channel_id"),
        ):
            result.update(
                (table, x) for x in ids(f"SELECT {key} FROM {table} WHERE guild_id=?")
            )
        return "サーバー全体の対話・記憶・画像・設定・ユーザー情報", result
    if name == "admin_role":
        if (
            args["role"].id == int(g)
            or str(args["role"].id) not in bot.app_config.effective(db, g)["roles"]
        ):
            raise ValueError
        return "管理ロール", {args["role"].id}
    keys = (
        {"人格"} if db.scalar("SELECT 1 FROM characters WHERE guild_id=?", g) else set()
    )
    if name == "config_reset":
        return "サーバー設定（ロール以外）", keys | overrides(db, g).keys()
    return "サーバーの人格", keys


class Confirmation(discord.ui.View):
    def __init__(self, ctx, action):
        super().__init__(timeout=60)
        self.owner = (ctx.guild.id, ctx.channel.id, ctx.author.id)
        self.action = action
        self.expires = time.monotonic() + 60

    async def on_timeout(self):
        self.stop()

    @discord.ui.button(label="確認", style=discord.ButtonStyle.danger)
    async def accept(self, interaction, button):
        result = DENIED
        if (
            not self.is_finished()
            and time.monotonic() < self.expires
            and interaction.guild
            and (interaction.guild.id, interaction.channel.id, interaction.user.id)
            == self.owner
        ):
            self.stop()
            try:
                self.action(interaction)
                result = DONE
            except (ValueError, KeyError, PermissionError):
                pass
        await interaction.response.send_message(result, ephemeral=True)


async def confirm(ctx, name, args, level):
    bot = ctx.bot
    g, c, u = map(str, (ctx.guild.id, ctx.channel.id, ctx.author.id))
    revision = bot.repo.revision(g)
    scope, original = targets(bot, g, c, u, name, args, level)

    def apply(click):
        current, opt = access(bot, click.guild, click.channel, click.user)
        if (
            current < LEVELS[name]
            or revision != bot.repo.revision(g)
            or targets(bot, g, c, u, name, args, current)[1] != original
        ):
            raise ValueError
        if name == "guild_purge":
            purge(bot, g)
        elif name == "history_reset":
            bot.memory.reset_history(g, c)
            bot.chat.reset(g)
        elif name in ("memory_forget", "memory_reset", "profile_reset"):
            bot.memory.forget(g, list(original))
            bot.chat.reset(g)
        else:
            update(bot, g, name, args, opt)

    await ctx.send(
        f"{scope}（{len(original)}件）を削除しますか？（60秒以内）",
        view=Confirmation(ctx, apply),
        ephemeral=bool(ctx.interaction),
    )


def describe(ctx, name, level, opt, g, c, u):
    bot = ctx.bot
    db = bot.repo
    if name == "help":
        return " ".join(
            "/" + cmd for cmd, required in LEVELS.items() if level >= required
        )
    if name == "config":
        character = (
            "カスタム"
            if db.scalar("SELECT 1 FROM characters WHERE guild_id=?", g)
            else "既定"
        )
        enabled = "有効" if opt["conversation"]["continuation"]["enabled"] else "無効"
        hint = "\n/panel で設定画面を開けます。" if level else ""
        return f"人格 {character}　モデル {opt['models']['chat']}　継続 {enabled}{hint}"
    if name == "usage":
        return bot.usage.summary(g)
    if name == "chara_show":
        return opt["system_prompt"]
    if name == "history":
        rows = db.rows(
            """SELECT m.role,m.text FROM messages m JOIN turns t USING(guild_id,request_id)
            WHERE m.guild_id=? AND m.channel_id=? AND t.status='sent'
            ORDER BY t.created_at DESC,t.request_id DESC,m.role LIMIT ?""",
            g,
            c,
            opt["conversation"]["short_term_limit"],
        )
        return "\n".join(f"{r[0]}: {r[1]}" for r in reversed(rows))
    rows = db.rows(
        """SELECT id,text,scope FROM memories WHERE guild_id=?
            AND ((scope='channel' AND subject_id=? AND channel_id=?) OR (scope='guild' AND ?))
            AND (expires_at IS NULL OR expires_at>?) ORDER BY created_at,id""",
        g,
        u,
        c,
        name == "memory",
        db.now(),
    )
    return "\n".join(
        f"{mid} {text}"
        + (
            "（以前の発言と異なります。変更する場合は/memory_edit でIDと新しい内容を指定してください）"
            if db.scalar(
                "SELECT 1 FROM memory_conflicts WHERE guild_id=? AND conflict_id=?",
                g,
                mid,
            )
            else ""
        )
        for mid, text, scope in rows
        if scope == "channel" or bot.memory.visible_shared(g, mid)
    )


async def dispatch(ctx, name, **args):
    private = name not in ("help", "search")
    bot = ctx.bot
    try:
        level, opt = access(bot, ctx.guild, ctx.channel, ctx.author)
        if level < LEVELS[name]:
            raise ValueError
        if private and not ctx.interaction:
            return await ctx.send(f"スラッシュコマンド /{name} を使ってください")
        g, c, u = map(str, (ctx.guild.id, ctx.channel.id, ctx.author.id))
        result = DONE
        if name in (
            "help",
            "config",
            "history",
            "profile",
            "memory",
            "chara_show",
            "usage",
        ):
            result = describe(ctx, name, level, opt, g, c, u) or "該当なし"
        elif name == "image":
            prompt = args["prompt"].strip()
            if not prompt or len(prompt) > 4000:
                raise ValueError
            if not opt["tools"]["image_generation"]:
                return await ctx.send("このサーバーでは画像生成が無効です。", ephemeral=True)
            return await bot.chat.image(ctx, prompt, args["size"])
        elif name == "memory_edit":
            bot.memory.correct(g, c, u, args["id"], args["text"])
            result = "記憶を訂正しました。"
        elif name == "search":
            if not args["query"].strip():
                raise ValueError
            return await bot.chat.search(ctx, args["query"])
        elif name == "memory_extract":
            count = bot.memory.trigger_extraction(g, c)
            if count:
                bot.worker_wakeup.set()
                result = f"このチャンネルの対話履歴{count}件（Botの返信を含む）の要約と記憶抽出を予約しました。"
            else:
                result = "このチャンネルに新たに抽出できる対話履歴はありません。"
        elif name == "memory_add":
            shared = args.get("scope") == "guild"
            if args.get("scope", "channel") not in ("channel", "guild") or (
                shared
                and (
                    not level
                    or ctx.channel.type != discord.ChannelType.text
                    or not ctx.channel.permissions_for(
                        ctx.guild.default_role
                    ).view_channel
                )
            ):
                raise ValueError
            if not args["text"].strip() or len(args["text"]) > 500:
                raise ValueError
            result = (
                f"保存しました {bot.memory.save(g, c, u, args['text'], shared=shared)}"
            )
        elif (
            name.endswith("_reset")
            or name in ("guild_purge", "memory_forget")
            or (name == "admin_role" and args["action"] == "remove")
        ):
            return await confirm(ctx, name, args, level)
        else:
            update(bot, g, name, args, opt)
    except (ValueError, KeyError, PermissionError):
        result = DENIED
    for start in range(0, len(result), 1900):
        await ctx.send(
            result[start : start + 1900],
            ephemeral=private,
            allowed_mentions=discord.AllowedMentions.none(),
        )


class Admin(commands.Cog):
    @commands.hybrid_command()
    async def help(self, ctx: commands.Context):
        await dispatch(ctx, "help")

    @commands.hybrid_command()
    async def config(self, ctx: commands.Context):
        await dispatch(ctx, "config")

    @commands.hybrid_command()
    async def history(self, ctx: commands.Context):
        await dispatch(ctx, "history")

    @commands.hybrid_command()
    async def history_reset(self, ctx: commands.Context):
        await dispatch(ctx, "history_reset")

    @commands.hybrid_command()
    async def chara(self, ctx: commands.Context, *, text: str):
        await dispatch(ctx, "chara", text=text)

    @commands.hybrid_command()
    async def chara_reset(self, ctx: commands.Context):
        await dispatch(ctx, "chara_reset")

    @commands.hybrid_command()
    async def config_reset(self, ctx: commands.Context):
        await dispatch(ctx, "config_reset")

    @commands.hybrid_command()
    async def config_set_model(
        self, ctx: commands.Context, provider: str, model: str, purpose: str = "chat"
    ):
        await dispatch(
            ctx, "config_set_model", provider=provider, model=model, purpose=purpose
        )

    @app_commands.command(
        description="指定した内容で画像を1枚生成し、このチャンネルに投稿します（API課金あり）"
    )
    @app_commands.describe(prompt="生成したい画像の説明", size="画像の向き")
    async def image(
        self,
        interaction: discord.Interaction,
        prompt: app_commands.Range[str, 1, 4000],
        size: Literal["正方形", "横長", "縦長"] = "正方形",
    ):
        sizes = {"正方形": "1024x1024", "横長": "1536x1024", "縦長": "1024x1536"}
        await dispatch(
            await commands.Context.from_interaction(interaction),
            "image",
            prompt=prompt,
            size=sizes[size],
        )

    @app_commands.command(description="このチャンネルの自分の記憶を訂正します")
    @app_commands.describe(id="/profile に表示される記憶ID", text="訂正後の内容")
    async def memory_edit(
        self,
        interaction: discord.Interaction,
        id: str,
        text: app_commands.Range[str, 1, 500],
    ):
        await dispatch(
            await commands.Context.from_interaction(interaction),
            "memory_edit",
            id=id,
            text=text,
        )

    @app_commands.command()
    async def search(self, interaction: discord.Interaction, query: str):
        await dispatch(
            await commands.Context.from_interaction(interaction), "search", query=query
        )

    @app_commands.command()
    async def profile(self, interaction: discord.Interaction):
        await dispatch(await commands.Context.from_interaction(interaction), "profile")

    @app_commands.command()
    async def memory(self, interaction: discord.Interaction):
        await dispatch(await commands.Context.from_interaction(interaction), "memory")

    @app_commands.command(description="このチャンネルの未処理の対話履歴から要約と記憶を作成します")
    async def memory_extract(self, interaction: discord.Interaction):
        await dispatch(
            await commands.Context.from_interaction(interaction), "memory_extract"
        )

    @app_commands.command()
    async def memory_add(
        self, interaction: discord.Interaction, text: str, scope: str = "channel"
    ):
        await dispatch(
            await commands.Context.from_interaction(interaction),
            "memory_add",
            text=text,
            scope=scope,
        )

    @app_commands.command()
    async def memory_forget(self, interaction: discord.Interaction, id: str):
        await dispatch(
            await commands.Context.from_interaction(interaction), "memory_forget", id=id
        )

    @app_commands.command()
    async def profile_reset(self, interaction: discord.Interaction):
        await dispatch(
            await commands.Context.from_interaction(interaction), "profile_reset"
        )

    @app_commands.command()
    async def memory_reset(self, interaction: discord.Interaction):
        await dispatch(
            await commands.Context.from_interaction(interaction), "memory_reset"
        )

    @app_commands.command()
    async def chara_show(self, interaction: discord.Interaction):
        await dispatch(
            await commands.Context.from_interaction(interaction), "chara_show"
        )

    @app_commands.command()
    async def config_set(self, interaction: discord.Interaction, key: str, value: str):
        await dispatch(
            await commands.Context.from_interaction(interaction),
            "config_set",
            key=key,
            value=value,
        )

    @app_commands.command()
    async def usage(self, interaction: discord.Interaction):
        await dispatch(await commands.Context.from_interaction(interaction), "usage")

    @app_commands.command()
    async def admin_role(
        self, interaction: discord.Interaction, action: str, role: discord.Role
    ):
        await dispatch(
            await commands.Context.from_interaction(interaction),
            "admin_role",
            action=action,
            role=role,
        )

    @app_commands.command()
    async def guild_purge(self, interaction: discord.Interaction):
        await dispatch(
            await commands.Context.from_interaction(interaction), "guild_purge"
        )


async def setup(bot):
    await bot.add_cog(Admin())
