"""Local lexical retrieval for opted-in Discord channels. No model calls on ingestion."""

import json
import re
import unicodedata
from typing import NamedTuple


class Quote(NamedTuple):
    post: str
    source: str
    channel: str
    user: str
    author: str
    date: str
    body: str


def public_source(guild, channel):
    """Discord-wide visibility is required before quoting outside the source."""
    import discord

    if not channel or channel.guild.id != guild.id or not guild.default_role:
        return False
    parent = channel
    if isinstance(channel, discord.Thread):
        if channel.is_private() or not channel.parent:
            return False
        parent = channel.parent
    if parent.is_nsfw():
        return False
    permissions = parent.permissions_for(guild.default_role)
    if not (permissions.view_channel and permissions.read_message_history):
        return False
    return all(
        overwrite.view_channel is not False
        and overwrite.read_message_history is not False
        for overwrite in parent.overwrites.values()
    )


def migrate(db):
    db.run("""CREATE TABLE IF NOT EXISTS rag_channels(
        guild_id TEXT, channel_id TEXT, PRIMARY KEY(guild_id,channel_id),
        FOREIGN KEY(guild_id,channel_id) REFERENCES channels ON DELETE CASCADE)""")
    db.run("""CREATE TABLE IF NOT EXISTS rag_posts(
        post_id INTEGER PRIMARY KEY, guild_id TEXT NOT NULL, channel_id TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        FOREIGN KEY(guild_id,channel_id) REFERENCES rag_channels ON DELETE CASCADE)""")
    db.run("""CREATE INDEX IF NOT EXISTS rag_by_channel
        ON rag_posts(guild_id,channel_id,created_at)""")
    db.run("CREATE VIRTUAL TABLE IF NOT EXISTS rag_fts USING fts5(tokens)")
    db.run("""CREATE TRIGGER IF NOT EXISTS rag_remove AFTER DELETE ON rag_posts
        BEGIN DELETE FROM rag_fts WHERE rowid=OLD.post_id; END""")
    db.run("""CREATE TRIGGER IF NOT EXISTS rag_exclude AFTER INSERT ON excluded_posts
        BEGIN DELETE FROM rag_posts WHERE guild_id=NEW.guild_id AND post_id=NEW.discord_id; END""")


def tokens(text):
    # Bigram Japanese nouns and kana separately to avoid matching particles alone.
    text = unicodedata.normalize("NFKC", text).casefold()
    for word in re.findall(r"[a-z0-9]+|[一-鿿々]+|[ァ-ヺー]+|[ぁ-ゖ]+", text):
        if word.isascii():
            if len(word) >= 2:
                yield word
        elif "ぁ" <= word[0] <= "ゖ":
            if len(word) >= 4:
                yield word
        elif len(word) == 1 and "一" <= word <= "鿿":
            yield word
        else:
            for i in range(len(word) - 1):
                yield word[i : i + 2]


def enabled(db, g, c):
    return bool(
        db.scalar("SELECT 1 FROM rag_channels WHERE guild_id=? AND channel_id=?", g, c)
    )


def disable(db, g, c):
    with db.tx():
        if db.run(
            "DELETE FROM rag_channels WHERE guild_id=? AND channel_id=?", g, c
        ).rowcount:
            db.bump(g)


def remove(db, g, c, post):
    db.run(
        "DELETE FROM rag_posts WHERE guild_id=? AND channel_id=? AND post_id=?",
        g,
        c,
        post,
    )


def store(db, g, c, post, created, text):
    terms = " ".join(dict.fromkeys(tokens(text[:2000])))
    if not terms:
        return 0
    if not db.run(
        "INSERT OR IGNORE INTO rag_posts VALUES(?,?,?,?)", post, g, c, created
    ).rowcount:
        return 0
    db.run("INSERT INTO rag_fts(rowid,tokens) VALUES(?,?)", post, terms)
    return 1


def search(db, g, sources, destination, text, cutoff, ignored):
    terms = list(dict.fromkeys(tokens(text[:500])))[:32]
    if not terms:
        return []
    query = " OR ".join(f'"{term}"' for term in terms)
    # CROSS JOIN keeps FTS on the outer loop. A per-post MATCH is costly on large channels.
    rows = db.rows(
        """SELECT p.channel_id,p.post_id FROM rag_fts CROSS JOIN rag_posts p ON p.post_id=rag_fts.rowid
        WHERE rag_fts MATCH ? AND p.guild_id=? AND p.channel_id IN (SELECT value FROM json_each(?)) AND p.created_at>?
        ORDER BY bm25(rag_fts),(p.channel_id=?) DESC,p.post_id DESC LIMIT 120""",
        query,
        g,
        json.dumps(list(sources)),
        cutoff,
        destination,
    )
    return [(c, post) for c, post in rows if str(post) not in ignored][:3]
