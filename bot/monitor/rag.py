"""Owner-only channel selection from the connected guild's Discord cache."""

import discord

if __package__ == "bot.monitor":
    from bot.modules import channel_rag as index
else:
    from modules import channel_rag as index


def channels(guild):
    return {
        str(channel.id): channel
        for channel in (*guild.text_channels, *guild.threads)
        if channel.guild.id == guild.id
    }


def usable(guild, channel):
    if not guild.me or not channel:
        return False
    if isinstance(channel, discord.Thread):
        if channel.archived or channel.locked or channel.parent is None:
            return False
        if channel.is_private() and channel.me is None:
            return False
    permissions = channel.permissions_for(guild.me)
    return (
        permissions.view_channel
        and permissions.read_message_history
        and (
            permissions.send_messages_in_threads
            if isinstance(channel, discord.Thread)
            else permissions.send_messages
        )
    )


def listing(db, guild, rag):
    g = str(guild.id)
    counts = dict(
        db.rows(
            """SELECT c.channel_id,count(p.post_id)
        FROM rag_channels c LEFT JOIN rag_posts p USING(guild_id,channel_id)
        WHERE c.guild_id=? GROUP BY c.channel_id""",
            g,
        )
    )
    choices = channels(guild)
    rows = []
    for c in dict.fromkeys([*counts, *choices]):
        channel = choices.get(c)
        active = c in counts
        ready = usable(guild, channel)
        if not active and (
            channel is None
            or guild.me is None
            or not channel.permissions_for(guild.me).view_channel
        ):
            continue
        title = f"#{channel.name}" if channel else "未取得のチャンネル"
        if isinstance(channel, discord.Thread) and channel.parent:
            title = f"#{channel.parent.name} › {channel.name}"
        rows.append(
            {
                "id": c,
                "name": title,
                "enabled": active,
                "count": counts.get(c, 0),
                "available": ready,
                "shared": index.public_source(guild,channel),
                "busy": (g, c) in rag.running,
            }
        )
    return {"channels": rows, "revision": db.revision(g) or 0}


async def change(db, guild, rag, payload):
    if not isinstance(payload, dict) or set(payload) != {
        "channel",
        "action",
        "limit",
        "revision",
    }:
        raise ValueError
    g = str(guild.id)
    c, action, limit = payload["channel"], payload["action"], payload["limit"]
    if (
        not isinstance(c, str)
        or not c.isascii()
        or not c.isdecimal()
        or len(c) > 20
        or action not in ("enable", "disable", "import")
        or type(limit) is not int
        or not 0 <= limit <= 5000
        or type(payload["revision"]) is not int
    ):
        raise ValueError
    if payload["revision"] != (db.revision(g) or 0):
        raise RuntimeError("stale")
    channel = channels(guild).get(c)
    if action == "disable":
        if not index.enabled(db, g, c):
            raise RuntimeError("stale")
        index.disable(db, g, c)
        return "停止し、雑談検索データを削除しました。"
    if not usable(guild, channel):
        raise PermissionError

    async def notify(text):
        await channel.send(text, allowed_mentions=discord.AllowedMentions.none())

    try:
        return await rag.change(guild, channel, action, limit, notify)
    except ValueError as exc:
        raise RuntimeError("stale") from exc
