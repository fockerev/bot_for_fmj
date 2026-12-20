"""Channel-scoped memory and reciprocal rank fusion."""

import json
import unicodedata
from contextlib import nullcontext

import numpy as np

from .repository import uid
from .worker import Worker


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def terms(text):
    seen = {}
    for word in normalize(text).split():
        for i in range(max(1, len(word) - 2)):
            seen[word[i : i + 3]] = None
            if len(seen) == 64:
                return list(seen)
    return list(seen)


class MemoryService(Worker):
    def __init__(self, repo, config, ai):
        self.repo = repo
        self.config = config
        self.ai = ai
        self.public = set()
        self.last_cleanup = None

    def transaction(self):
        return nullcontext() if self.repo.db.in_transaction else self.repo.tx()

    def visible_shared(self, g, id):
        sources = self.repo.rows(
            "SELECT source_id FROM memory_sources WHERE guild_id=? AND memory_id=? AND source_id LIKE 'channel:%'",
            g,
            id,
        )
        return len(sources) == 1 and (g, sources[0][0][8:]) in self.public

    def save(self, g, c, u, text, source_ids=(), shared=False):
        if shared and (g, c) not in self.public:
            raise PermissionError
        with self.transaction():
            self.repo.ensure(g, c)
            return self._store(
                g,
                c,
                None if shared else u,
                text,
                source_ids,
                "fact",
                "explicit",
                None,
                shared,
            )

    def _store(self, g, c, u, text, sources, category, origin, expires, shared=False):
        r = self.repo
        norm = normalize(text)
        if not norm or len(text) > 500:
            raise ValueError("Invalid memory")
        channel = None if shared else c
        existing = r.rows(
            """SELECT m.id,m.origin FROM memories m JOIN memory_fts f
        ON m.guild_id=f.guild_id AND m.id=f.memory_id WHERE m.guild_id=? AND
        m.channel_id IS ? AND m.subject_id IS ? AND m.category=? AND f.text=?""",
            g,
            channel,
            u,
            category,
            norm,
        )
        key = next(
            (k for k, _ in existing if not shared or self.visible_shared(g, k)), None
        )
        if not key:
            key = uid()
            r.run(
                "INSERT INTO memories VALUES(?,?,?,?,?,?,?,?,?,?,?,1)",
                g,
                key,
                channel,
                "guild" if shared else "channel",
                u,
                category,
                text,
                origin,
                r.now(),
                r.now(),
                expires,
            )
            r.run("INSERT INTO memory_fts VALUES(?,?,?)", g, key, norm)
            if u:
                r.run("INSERT INTO memory_users VALUES(?,?,?)", g, key, u)
            if shared:
                r.run(
                    "INSERT INTO memory_sources VALUES(?,?,?)", g, key, "channel:" + c
                )
            self.queue_embedding(g, key, 1)
        elif origin == "explicit":
            r.run(
                "UPDATE memories SET origin='explicit',expires_at=NULL WHERE guild_id=? AND id=?",
                g,
                key,
            )
        for source in sources:
            r.run("INSERT OR IGNORE INTO memory_sources VALUES(?,?,?)", g, key, source)
        return key

    def correct(self, g, c, u, id, text, source_ids=()):
        r = self.repo
        with self.transaction():
            if not normalize(text) or len(text) > 500:
                raise ValueError("Invalid memory")
            version = r.scalar(
                """UPDATE memories SET text=?,version=version+1,origin='explicit',updated_at=?,expires_at=NULL
            WHERE guild_id=? AND id=? AND channel_id=? AND subject_id=? RETURNING version""",
                text,
                r.now(),
                g,
                id,
                c,
                u,
            )
            if not version:
                raise PermissionError
            r.run(
                "delete from memory_conflicts where guild_id=? and conflict_id=?", g, id
            )
            r.bump(g)
            r.run(
                "UPDATE memory_fts SET text=? WHERE guild_id=? AND memory_id=?",
                normalize(text),
                g,
                id,
            )
            r.run("DELETE FROM embeddings WHERE guild_id=? AND memory_id=?", g, id)
            for source in source_ids:
                r.run(
                    "INSERT OR IGNORE INTO memory_sources VALUES(?,?,?)", g, id, source
                )
            self.queue_embedding(g, id, version)
            return id

    def _eligible(self, g, c, u, model):
        r = self.repo
        return {
            row["id"]: row
            for row in r.rows(
                """SELECT m.*,e.dimensions,e.vector FROM memories m
          LEFT JOIN embeddings e ON e.guild_id=m.guild_id AND e.memory_id=m.id AND e.version=m.version AND e.model=?
          WHERE m.guild_id=? AND ((m.channel_id=? AND m.subject_id=?) OR m.scope='guild')
          AND (m.expires_at IS NULL OR m.expires_at>?)""",
                model,
                g,
                c,
                u,
                r.now(),
            )
            if row["scope"] != "guild" or self.visible_shared(g, row["id"])
        }

    async def search(self, g, c, u, text):
        r = self.repo
        cfg = self.config.effective(r, g)
        model = cfg["models"]["embedding"]
        revision = r.revision(g)
        if revision is None:
            return []
        vector = None
        candidates = self._eligible(g, c, u, model)
        if model and any(row["vector"] is not None for row in candidates.values()):
            try:
                vector = np.asarray(
                    await self.ai(g, uid(), "embedding", text), dtype=float
                )
                if vector.ndim != 1 or not np.isfinite(vector).all():
                    vector = None
            except Exception:  # noqa: BLE001 - provider-specific errors fall back to FTS
                vector = None
            candidates = self._eligible(g, c, u, model)
        if revision != r.revision(g):
            return []
        if not candidates:
            return []
        words = terms(text)
        grams = ['"' + w.replace('"', '""') + '"' for w in words if len(w) == 3]
        short = [w for w in words if len(w) < 3]
        base = "SELECT memory_id,text FROM memory_fts WHERE guild_id=? AND memory_id IN (SELECT value FROM json_each(?)) AND "
        hits = {}
        for clause, args in [
            ("text MATCH ?", [" OR ".join(grams)] if grams else []),
            (" OR ".join("instr(text,?)" for w in short), short),
        ]:
            if args:
                for k, t in r.rows(
                    base + "(" + clause + ")", g, json.dumps(list(candidates)), *args
                ):
                    hits[k] = sum(w in t for w in words)
        semantic = {}
        magnitude = np.linalg.norm(vector) if vector is not None else 0
        for k, row in candidates.items():
            if row["vector"] is None:
                self.queue_embedding(g, k, row["version"])
            elif (
                magnitude
                and row["dimensions"] == vector.size
                and len(row["vector"]) == 4 * vector.size
            ):
                v = np.frombuffer(row["vector"], dtype="<f4")
                norm = np.linalg.norm(v)
                if norm:
                    semantic[k] = float(v @ vector) / (norm * magnitude)
        scores = {}
        for ranking in hits, semantic:
            for rank, k in enumerate(
                sorted(ranking, key=lambda k: (-ranking[k], k))[:30], 1
            ):
                scores[k] = scores.get(k, 0) + 1 / (60 + rank)
        ordered = sorted(
            scores, key=lambda k: (-scores[k], -candidates[k]["updated_at"], k)
        )
        return [
            candidates[k]["text"] for k in ordered[: cfg["memory"]["retrieval_limit"]]
        ]

    def _drop_turns(self, g, requests, forget=False):
        r = self.repo
        req = json.dumps(list(requests))
        query = "SELECT id FROM messages WHERE guild_id=? AND request_id IN (SELECT value FROM json_each(?))"
        self.queue_files(
            g,
            [
                row[0]
                for row in r.rows(
                    f"SELECT relative_path FROM attachments WHERE guild_id=? AND message_id IN ({query})",
                    g,
                    g,
                    req,
                )
            ],
        )
        for request in requests:
            posts = set()
            for (data,) in r.rows(
                "SELECT discord_ids_json FROM messages WHERE guild_id=? AND request_id=?",
                g,
                request,
            ):
                posts.update(json.loads(data))
            for post in posts:
                if forget:
                    r.run(
                        "INSERT OR IGNORE INTO excluded_posts VALUES(?,?,?)",
                        g,
                        post,
                        r.now(),
                    )
                else:
                    # Keep suppression possible even after message retention expires.
                    r.run(
                        """INSERT OR IGNORE INTO memory_sources SELECT guild_id,memory_id,? FROM memory_sources
                    WHERE guild_id=? AND source_id IN (SELECT id FROM messages WHERE guild_id=? AND request_id=?)""",
                        "post:" + str(post),
                        g,
                        g,
                        request,
                    )
        r.run(
            "DELETE FROM turns WHERE guild_id=? AND request_id IN (SELECT value FROM json_each(?))",
            g,
            req,
        )

    def reset_history(self, g, c):
        r = self.repo
        with self.transaction():
            r.ensure(g, c)
            r.bump(g)
            r.run(
                "UPDATE channels SET reset_before=? WHERE guild_id=? AND channel_id=?",
                r.now(),
                g,
                c,
            )
            r.run("DELETE FROM rag_posts WHERE guild_id=? AND channel_id=?", g, c)
            r.run("DELETE FROM summaries WHERE guild_id=? AND channel_id=?", g, c)
            self._drop_turns(
                g,
                [
                    row[0]
                    for row in r.rows(
                        "SELECT request_id FROM turns WHERE guild_id=? AND channel_id=?",
                        g,
                        c,
                    )
                ],
            )
        self.delete_files()

    def forget(self, g, ids):
        r = self.repo
        with self.transaction():
            keys = json.dumps(list(ids))
            sources = set()
            for (source,) in r.rows(
                """SELECT source_id FROM memory_sources JOIN memories ON memory_id=id AND memories.guild_id=memory_sources.guild_id
            WHERE memories.guild_id=? AND scope='channel' AND id IN (SELECT value FROM json_each(?))""",
                g,
                keys,
            ):
                if source.startswith("post:"):
                    r.run(
                        "INSERT OR IGNORE INTO excluded_posts VALUES(?,?,?)",
                        g,
                        source[5:],
                        r.now(),
                    )
                else:
                    sources.add(source)
            if not r.run(
                "DELETE FROM memories WHERE guild_id=? AND id IN (SELECT value FROM json_each(?))",
                g,
                keys,
            ).rowcount:
                return
            r.bump(g)
            requests = [
                row[0]
                for row in r.rows(
                    "SELECT request_id FROM messages WHERE guild_id=? AND id IN (SELECT value FROM json_each(?))",
                    g,
                    json.dumps(list(sources)),
                )
            ]
            sources.update(
                row[0]
                for row in r.rows(
                    "SELECT id FROM messages WHERE guild_id=? AND request_id IN (SELECT value FROM json_each(?))",
                    g,
                    json.dumps(requests),
                )
            )
            self._drop_turns(g, requests, True)
            data = json.dumps(list(sources))
            r.run(
                """DELETE FROM memories WHERE guild_id=? AND scope='channel' AND id IN
              (SELECT memory_id FROM memory_sources WHERE guild_id=? AND source_id IN (SELECT value FROM json_each(?)))""",
                g,
                g,
                data,
            )
            r.run(
                """DELETE FROM summaries WHERE guild_id=? AND EXISTS (SELECT 1 FROM json_each(source_ids_json)
              WHERE value IN (SELECT value FROM json_each(?)))""",
                g,
                data,
            )
        self.delete_files()
