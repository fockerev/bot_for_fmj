"""Opt-in, per-channel indexing and permission-checked Discord retrieval."""

import asyncio
from datetime import UTC, datetime, timedelta, timezone
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands

if __package__ == "bot.cogs":
    from bot.modules import channel_rag as index
else:
    from modules import channel_rag as index

JST = timezone(timedelta(hours=9))


class ChannelRag(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = bot.repo
        self.running = set()

    def cutoff(self, g):
        days = self.bot.app_config.effective(self.db, g)["memory"]["history_days"]
        return self.db.now() - days * 86400

    @staticmethod
    def readable(channel, member):
        p = channel.permissions_for(member)
        return p.view_channel and p.read_message_history

    def eligible(self, m, g, c, cutoff):
        return (
            str(m.guild.id) == g
            and str(m.channel.id) == c
            and not m.author.bot
            and not m.webhook_id
            and not m.is_system()
            and m.content.strip()
            and not m.content.startswith(self.bot.command_prefix)
            and m.created_at.timestamp() > cutoff
            and self.bot.conversation.allowed(g, c, str(m.id), m.created_at.timestamp())
        )

    def add(self, m, g, c, cutoff):
        if not self.eligible(m, g, c, cutoff):
            return 0
        return index.store(
            self.db, g, c, m.id, int(m.created_at.timestamp()), m.content
        )

    @commands.Cog.listener()
    async def on_message(self, m):
        if not m.guild:
            return
        g, c = str(m.guild.id), str(m.channel.id)
        if index.enabled(self.db, g, c) and self.readable(m.channel, m.guild.me):
            with self.db.tx():
                self.add(m, g, c, self.cutoff(g))

    @commands.Cog.listener()
    async def on_raw_message_edit(self, event):
        if "content" not in event.data:
            return
        g, c = str(event.guild_id), str(event.channel_id)
        with self.db.tx():
            created = self.db.scalar(
                "SELECT created_at FROM rag_posts WHERE guild_id=? AND channel_id=? AND post_id=?",
                g,
                c,
                event.message_id,
            )
            if created is None:
                return
            index.remove(self.db, g, c, event.message_id)
            text = event.data["content"] or ""
            if not text.startswith(self.bot.command_prefix):
                index.store(self.db, g, c, event.message_id, created, text)

    @commands.Cog.listener()
    async def on_raw_message_delete(self, event):
        index.remove(
            self.db, str(event.guild_id), str(event.channel_id), event.message_id
        )

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, event):
        with self.db.tx():
            for post in event.message_ids:
                index.remove(self.db, str(event.guild_id), str(event.channel_id), post)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        index.disable(self.db, str(channel.guild.id), str(channel.id))

    @commands.Cog.listener()
    async def on_raw_thread_delete(self, event):
        index.disable(self.db, str(event.guild_id), str(event.thread_id))

    def source(self, m, c):
        if str(m.channel.id) == c:
            return m.channel
        channel = m.guild.get_channel_or_thread(int(c))
        if (
            index.public_source(m.guild, channel)
            and self.readable(channel, m.guild.me)
            and self.readable(channel, m.author)
        ):
            return channel
        return None

    def allowed(self, m, hits):
        return (
            self.readable(m.channel, m.guild.me)
            and self.readable(m.channel, m.author)
            and all(
                index.enabled(self.db, str(m.guild.id), hit.source)
                and self.source(m, hit.source)
                for hit in hits
            )
        )

    async def related(self, m, text, ignored):
        g, c = str(m.guild.id), str(m.channel.id)
        selected = self.db.rows(
            "SELECT channel_id FROM rag_channels WHERE guild_id=?", g
        )
        if not selected or not self.allowed(m, []):
            return []
        sources = [key for (key,) in selected if self.source(m, key)]
        if not sources:
            return []
        cutoff = self.cutoff(g)
        hits = []
        try:
            async with asyncio.timeout(3):
                for key, post in index.search(
                    self.db, g, sources, c, text, cutoff, ignored
                ):
                    channel = self.source(m, key)
                    if not channel or not index.enabled(self.db, g, key):
                        continue
                    try:
                        item = await channel.fetch_message(post)
                    except discord.NotFound:
                        index.remove(self.db, g, key, post)
                        continue
                    except discord.HTTPException:
                        continue
                    if item.id == post and self.eligible(item, g, key, cutoff):
                        hits.append(
                            index.Quote(
                                str(post),
                                key,
                                channel.name,
                                str(item.author.id),
                                item.author.display_name,
                                item.created_at.astimezone(JST).isoformat(
                                    timespec="minutes"
                                ),
                                item.content[:500],
                            )
                        )
        except TimeoutError:
            pass
        return hits if self.allowed(m, hits) else []

    @app_commands.command(
        description="このチャンネルの雑談検索を設定・確認します。disableで検索データを削除します"
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        action="enableで有効化、importで過去ログ追加、statusで件数確認、disableで停止・削除",
        limit="enable・importで遡る最新投稿数（0なら新着のみ）",
    )
    async def channel_rag(
        self,
        interaction: discord.Interaction,
        action: Literal["enable", "import", "status", "disable"],
        limit: app_commands.Range[int, 0, 5000] = 500,
    ):
        channel = interaction.channel
        guild = interaction.guild
        reply = interaction.response.send_message
        if (
            not guild
            or not interaction.user.guild_permissions.administrator
            or not isinstance(channel, (discord.TextChannel, discord.Thread))
        ):
            return await reply(
                "サーバー管理者がテキストチャンネルかスレッドで実行してください。",
                ephemeral=True,
            )
        g, c = str(guild.id), str(channel.id)
        db = self.db
        active = index.enabled(db, g, c)
        if action == "status":
            count = db.scalar(
                "SELECT count(*) FROM rag_posts WHERE guild_id=? AND channel_id=?", g, c
            )
            return await reply(
                f"雑談検索は{'有効' if active else '無効'}です。登録済み {count}件。",
                ephemeral=True,
            )
        try:
            result = await self.change(guild, channel, action, limit, reply)
        except (PermissionError, ValueError) as exc:
            result = str(exc)
        send = interaction.followup.send if interaction.response.is_done() else reply
        await send(result, ephemeral=True)

    async def change(self, guild, channel, action, limit, notify):
        """Shared by the Discord command and the owner monitor."""
        g, c = str(guild.id), str(channel.id)
        db = self.db
        active = index.enabled(db, g, c)
        if action == "disable":
            if not active:
                raise ValueError(
                    "有効化されていません。statusで状態を確認してください。"
                )
            index.disable(db, g, c)
            return "雑談検索を停止し、このチャンネルの検索データを削除しました。"
        if (g, c) in self.running or (action == "enable") == active:
            raise ValueError(
                "実行中または設定済みです。statusで状態を確認してください。"
            )
        if not self.readable(channel, guild.me):
            raise PermissionError(
                "Botにチャンネル閲覧・メッセージ履歴の読み取り権限が必要です。"
            )
        revision = db.revision(g)
        self.running.add((g, c))
        count = 0
        try:
            await notify(
                f"このチャンネルを雑談検索の取り込み元にします。公開チャンネルの履歴は同じサーバーの他のチャンネルでも参照されます。直近{limit}件と新着の検索語を保存し、回答時に関連する投稿と表示名をOpenAIに送信します。"
            )
            if db.revision(g) != revision or not self.readable(channel, guild.me):
                return "設定変更のため中断しました。"
            if not active:
                with db.tx():
                    db.ensure(
                        g,
                        c,
                        "thread" if isinstance(channel, discord.Thread) else "channel",
                    )
                    db.run("INSERT INTO rag_channels VALUES(?,?)", g, c)
            revision = db.revision(g)
            cutoff = self.cutoff(g)
            if limit:
                batch = []

                def flush():
                    with db.tx():
                        return sum(self.add(post, g, c, cutoff) for post in batch)

                async for item in channel.history(
                    limit=limit,
                    after=datetime.fromtimestamp(cutoff, UTC),
                    oldest_first=False,
                ):
                    if (
                        not index.enabled(db, g, c)
                        or revision != db.revision(g)
                        or not self.readable(channel, guild.me)
                    ):
                        return "設定変更のため取り込みを中断しました。"
                    batch.append(item)
                    if len(batch) == 100:
                        count += flush()
                        batch.clear()
                if (
                    batch
                    and index.enabled(db, g, c)
                    and revision == db.revision(g)
                    and self.readable(channel, guild.me)
                ):
                    count += flush()
            result = f"新しく{count}件を検索対象に追加しました。"
        except discord.HTTPException:
            result = f"Discordへの通知または履歴取得に失敗しました。追加済み {count}件。状態を再確認してください。"
        finally:
            self.running.discard((g, c))
        return result
