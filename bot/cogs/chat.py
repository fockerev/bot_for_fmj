import io
import re
import time

import discord
from discord.ext import commands

from .channel_rag import ChannelRag

if __package__ == "bot.cogs":
    from bot.modules.error_info import describe_error
else:
    from modules.error_info import describe_error


def split_discord_message(text: str, limit: int = 1900) -> list[str]:
    if not text:
        return [""]
    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        split_at = remaining.rfind("\n", 0, limit)
        if split_at <= 0:
            split_at = limit
        chunks.append(remaining[:split_at])
        remaining = remaining[split_at:].lstrip()
    chunks.append(remaining)
    return chunks


class ChatCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.svc = bot.conversation
        self.rag = ChannelRag(bot)
        self.generating = set()
        bot.chat = self

    def reset(self, g):
        self.svc.reset(g)

    async def image(self, ctx, prompt, size):
        g = str(ctx.guild.id)
        key = (g, ctx.author.id)
        revision = self.bot.repo.revision(g) or 0

        def can_upload():
            member = ctx.guild.me
            return (
                self.can_send(ctx.channel, member)
                and ctx.channel.permissions_for(member).attach_files
            )

        if not can_upload():
            return await ctx.send(
                "Botにメッセージ送信とファイル添付の権限が必要です。", ephemeral=True
            )
        if key in self.generating:
            return await ctx.send(
                "前の画像生成が終わるまでお待ちください。", ephemeral=True
            )
        self.generating.add(key)
        try:
            await ctx.defer()
            if not can_upload() or (self.bot.repo.revision(g) or 0) != revision:
                return await ctx.send(
                    "権限または設定が変わったため、画像の生成を中止しました。"
                )
            try:
                data = await self.svc.ai.generate_image(
                    g, str(ctx.interaction.id), prompt, size
                )
            except Exception as exc:
                info = describe_error(exc)
                self.bot.app_logger.error(
                    "Image generation failed",
                    extra={
                        "guild_id": g,
                        "diagnostic": info,
                        "error_type": type(exc).__name__,
                    },
                )
                return await ctx.send(
                    f"画像生成に失敗しました。{info}",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            if not can_upload() or (self.bot.repo.revision(g) or 0) != revision:
                return await ctx.send(
                    "権限または設定が変わったため、画像の送信を中止しました。"
                )
            if len(data) > ctx.interaction.filesize_limit:
                return await ctx.send(
                    "生成画像がDiscordの添付サイズ上限を超えています。"
                )
            with io.BytesIO(data) as buffer:
                file = discord.File(buffer, filename="generated.png")
                try:
                    await ctx.send(
                        file=file, allowed_mentions=discord.AllowedMentions.none()
                    )
                finally:
                    file.close()
        finally:
            self.generating.discard(key)

    async def search(self, ctx, query):
        g = str(ctx.guild.id)
        revision = self.bot.repo.revision(g) or 0

        def allowed():
            return (self.bot.repo.revision(g) or 0) == revision and self.can_send(
                ctx.channel, ctx.guild.me
            )

        await ctx.defer()

        async def send(text):
            ids = []
            for chunk in split_discord_message(text):
                if not allowed():
                    raise PermissionError
                post = await ctx.send(
                    chunk, allowed_mentions=discord.AllowedMentions.none()
                )
                ids.append(str(post.id))
            return ids

        try:
            await self.svc.ask(
                str(ctx.guild.id),
                str(ctx.channel.id),
                str(ctx.author.id),
                str(ctx.interaction.id),
                ctx.author.display_name,
                query,
                send,
                force=True,
                allowed=allowed,
                kind="thread" if isinstance(ctx.channel, discord.Thread) else "channel",
            )
        except Exception as exc:
            self.bot.app_logger.exception(
                "Search failed", extra={"guild_id": str(ctx.guild.id)}
            )
            if allowed():
                await send(f"検索に失敗しました。{describe_error(exc)}")

    @staticmethod
    def can_send(channel, member):
        p = channel.permissions_for(member)
        return p.view_channel and (
            p.send_messages_in_threads
            if isinstance(channel, discord.Thread)
            else p.send_messages
        )

    async def reference(self, m, g, c):
        ref = m.reference
        if not ref or ref.channel_id != m.channel.id or not ref.message_id:
            return None
        origin = ref.resolved
        if not origin:
            try:
                origin = await m.channel.fetch_message(ref.message_id)
            except discord.HTTPException:
                return None
        if not isinstance(origin, discord.Message) or not self.svc.allowed(
            g, c, str(origin.id), origin.created_at.timestamp()
        ):
            return None
        return origin

    async def recent(self, m, g, c):
        n = self.bot.app_config.effective(self.bot.repo, g)["conversation"][
            "channel_history_limit"
        ]
        if not n or not m.channel.permissions_for(m.guild.me).read_message_history:
            return []
        try:
            return [
                (str(p.id), str(p.author.id), p.author.display_name + ": " + p.content)
                async for p in m.channel.history(limit=n, before=m)
                if not p.author.bot
                and not p.webhook_id
                and not p.is_system()
                and not p.content.startswith(self.bot.command_prefix)
                and self.svc.allowed(g, c, str(p.id), p.created_at.timestamp())
            ]
        except discord.HTTPException:
            return []

    @commands.Cog.listener()
    async def on_message(self, m):
        if (
            not m.guild
            or m.author.bot
            or m.webhook_id
            or m.is_system()
            or m.content.startswith(self.bot.command_prefix)
        ):
            return
        g, c, u, r = map(str, (m.guild.id, m.channel.id, m.author.id, m.id))

        related = []
        received_revision = self.bot.repo.revision(g) or 0

        def allowed():
            if related and not self.rag.allowed(m, related):
                return False
            return (
                (self.bot.repo.revision(g) or 0) == received_revision
            ) and self.can_send(m.channel, m.guild.me)

        if not allowed():
            return
        started = time.monotonic()

        async def send(text):
            ids = []
            for chunk in split_discord_message(text):
                if not allowed():
                    raise PermissionError()
                method = m.reply if not ids else m.channel.send
                post = await method(
                    chunk, allowed_mentions=discord.AllowedMentions.none()
                )
                ids.append(str(post.id))
            return ids

        async with self.svc.lock(g, c):
            try:
                if not allowed():
                    return
                received = getattr(m, "created_at", None)
                if received and not self.svc.allowed(g, c, r, received.timestamp()):
                    return
                origin = await self.reference(m, g, c)
                if not allowed():
                    return
                pattern = rf"<@!?{self.bot.user.id}>"
                direct = bool(
                    re.search(pattern, m.content)
                    or (origin and origin.author.id == self.bot.user.id)
                )
                if not direct and not self.svc.eligible(g, c, u):
                    return
                text = re.sub(pattern, "", m.content).strip()
                async with m.channel.typing():
                    recent = await self.recent(m, g, c)
                    if not allowed():
                        return
                    ignored = {r, *(post for post, _, _ in recent)}
                    if origin:
                        ignored.add(str(origin.id))
                    related = await self.rag.related(m, text, ignored)
                    if not allowed():
                        return
                    await self.svc.handle(
                        g,
                        c,
                        u,
                        r,
                        m.author.display_name,
                        text,
                        send,
                        direct=direct,
                        recent=recent,
                        related=related,
                        reference=(
                            str(origin.id),
                            origin.author.display_name + ": " + origin.content,
                        )
                        if origin
                        else None,
                        attachments=[a.url for a in m.attachments],
                        reply_images=[a.url for a in origin.attachments]
                        if origin
                        else [],
                        kind="thread"
                        if isinstance(m.channel, discord.Thread)
                        else "channel",
                        allowed=allowed,
                        started=started,
                    )
            except (discord.HTTPException, PermissionError) as exc:
                self.bot.app_logger.warning(
                    "Chat denied",
                    extra={"guild_id": g, "diagnostic": describe_error(exc), "error_type": type(exc).__name__},
                )
                if isinstance(exc, PermissionError) and allowed():
                    await send(str(describe_error(exc)))
            except Exception as exc:
                self.bot.app_logger.exception("Chat failed", extra={"guild_id": g})
                if allowed():
                    await send(f"応答に失敗しました。{describe_error(exc)}")


async def setup(bot):
    chat = ChatCog(bot)
    await bot.add_cog(chat)
    await bot.add_cog(chat.rag)
