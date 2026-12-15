import re
import time

import discord
from discord.ext import commands

from .admin import confirm_forget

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
        bot.chat = self

    def reset(self, g):
        self.svc.reset(g)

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

    async def explicit(self, m, g, c, u, text, send):
        if self.bot.repo.scalar(
            "SELECT 1 FROM excluded_posts WHERE guild_id=? AND discord_id=?",
            g,
            str(m.id),
        ):
            return True
        correction = re.fullmatch(r"訂正\s+([a-f0-9]{32})\s+(.{1,500})", text)
        forget = re.fullmatch(r"(?:忘れて|忘却)\s+([a-f0-9]{32})", text)
        save = re.fullmatch(
            r"覚えて[：:\s]+(.{1,500})|(.{1,500}?)って覚え(?:て|といて)", text
        )
        if correction:
            self.bot.memory.correct(
                g, c, u, *correction.groups(), source_ids=["post:" + str(m.id)]
            )
            await send("記憶を訂正しました。")
        elif forget:
            await confirm_forget(await self.bot.get_context(m), [forget[1]])
        elif save:
            self.bot.memory.save(
                g, c, u, (save[1] or save[2]).strip(), source_ids=["post:" + str(m.id)]
            )
            await send("覚えました。")
        elif "忘れて" in text or "何覚えて" in text:
            await send(
                "自分の記憶は /profile で確認し、/memory_forget で削除できます。"
            )
        else:
            return False
        return True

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

        received_revision = self.bot.repo.revision(g) or 0

        def allowed():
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

        async def acknowledge(text):
            # The synchronous memory edit may itself have advanced the revision.
            nonlocal received_revision
            received_revision = self.bot.repo.revision(g) or 0
            return await send(text)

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
                if direct and await self.explicit(m, g, c, u, text, acknowledge):
                    return
                async with m.channel.typing():
                    recent = await self.recent(m, g, c)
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
    await bot.add_cog(ChatCog(bot))
