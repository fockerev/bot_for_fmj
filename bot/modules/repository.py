"""Single event-loop writer. Never await inside a transaction."""

import base64
import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path

from . import channel_rag
from .chat_models import ChatMessage
from .guild_config import GuildSpecificConfig


def uid():
    return uuid.uuid4().hex


class Repository:
    def __init__(self, root, clock=time.time):
        self._rollback = None
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "bot.db"
        self.now = lambda: int(clock())
        self.db = sqlite3.connect(self.path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.run("PRAGMA foreign_keys=ON")
        self.run("PRAGMA journal_mode=WAL")
        version = self.scalar("PRAGMA user_version")
        if version > 4:
            raise RuntimeError("Unknown schema")
        if not version:
            self.db.executescript(
                "BEGIN IMMEDIATE;\n"
                + Path(__file__).with_name("schema.sql").read_text()
                + "COMMIT;"
            )
        with self.tx():
            if version < 2:
                self.run("""CREATE TABLE memory_conflicts(
                 guild_id TEXT, conflict_id TEXT, PRIMARY KEY(guild_id,conflict_id),
                 FOREIGN KEY(guild_id,conflict_id) REFERENCES memories ON DELETE CASCADE)""")
                self.run("pragma user_version=2")
            if version < 3:
                self.run("CREATE TABLE command_guilds(guild_id TEXT PRIMARY KEY NOT NULL)")
                self.run("PRAGMA user_version=3")
            if version < 4:
                channel_rag.migrate(self)
                self.run("PRAGMA user_version=4")
            self.run(
                "UPDATE turns SET status='failed' WHERE status IN ('pending','processing')"
            )
            self.run(
                "UPDATE background_jobs SET status='queued' WHERE status='running'"
            )
            self.run(
                "UPDATE background_jobs SET status='queued',due_at=? WHERE status='waiting'",
                self.now(),
            )
        self.cleanup_files()

    def run(self, sql, *args):
        return self.db.execute(sql, args)

    def rows(self, sql, *args):
        return self.run(sql, *args).fetchall()

    def scalar(self, sql, *args):
        row = self.run(sql, *args).fetchone()
        return row[0] if row else None

    @contextmanager
    def tx(self):
        self.run("BEGIN IMMEDIATE")
        with ExitStack() as rollback:
            self._rollback = rollback
            try:
                yield
                self.db.commit()
                rollback.pop_all()
            except BaseException:
                self.db.rollback()
                raise
            finally:
                self._rollback = None

    def ensure(self, g, c=None, kind="channel"):
        self.run(
            "INSERT OR IGNORE INTO guilds(guild_id,created_at) VALUES(?,?)",
            g,
            self.now(),
        )
        self.run("INSERT OR IGNORE INTO guild_settings(guild_id) VALUES(?)", g)
        if c is not None:
            self.run("INSERT OR IGNORE INTO channels VALUES(?,?,?,NULL)", g, c, kind)

    def revision(self, g):
        return self.scalar("SELECT revision FROM guilds WHERE guild_id=?", g)

    def bump(self, g):
        self.run("UPDATE guilds SET revision=revision+1 WHERE guild_id=?", g)

    def history(self, g, c, n):
        return self.rows(
            """SELECT m.*,(SELECT group_concat(description) FROM attachments WHERE guild_id=m.guild_id AND message_id=m.id) AS images
     FROM messages m JOIN turns t USING(guild_id,request_id)
     WHERE m.guild_id=? AND m.channel_id=? AND status='sent'
     ORDER BY t.created_at DESC,t.request_id DESC,m.role LIMIT ?""",
            g,
            c,
            n,
        )[::-1]

    def message(
        self, g, c, r, role, text, ts, user=None, name=None, posts=(), reply=None
    ):
        mid = uid()
        self.run(
            "INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?,?,0)",
            g,
            mid,
            c,
            r,
            json.dumps(posts),
            user,
            name,
            role,
            text,
            reply,
            ts,
        )
        return mid

    def image(self, g, mid, data, mime, description, ts):
        if not str(g).isdecimal():
            raise ValueError("Invalid guild")
        aid = uid()
        rel = Path("attachments") / str(g) / aid
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.resolve() != self.root.resolve() / rel:
            raise ValueError("Invalid path")
        temp = path.with_suffix(".tmp")
        with ExitStack() as cleanup:
            cleanup.callback(temp.unlink, missing_ok=True)
            temp.write_bytes(data)
            temp.replace(path)
            cleanup.callback(path.unlink, missing_ok=True)
            self.run(
                "INSERT INTO attachments VALUES(?,?,?,?,?,?,?,?,?)",
                g,
                aid,
                mid,
                str(rel),
                mime,
                len(data),
                hashlib.sha256(data).hexdigest(),
                description,
                ts,
            )
            if self._rollback is not None:
                self._rollback.callback(path.unlink, missing_ok=True)
            cleanup.pop_all()

    def cleanup_files(self):
        referenced = {r[0] for r in self.rows("SELECT relative_path FROM attachments")}
        for path in self.root.glob("attachments/*/*"):
            rel = path.relative_to(self.root)
            if path.resolve() != self.root.resolve() / rel or not path.is_file():
                continue
            if (
                len(path.stem) == 32
                and path.suffix in ("", ".tmp")
                and str(rel) not in referenced
            ):
                path.unlink(missing_ok=True)

    def import_legacy(self, root):
        try:
            self._import_legacy(root)
        except Exception:
            self.cleanup_files()
            raise

    def _import_legacy(self, root):
        root = Path(root)
        files = [
            root / "guild_configs.json",
            *sorted((root / "sessions").glob("guild_*.json")),
        ]
        if not files[0].exists() and len(files) > 1:
            files.pop(0)
        with self.tx():
            seen = set()
            for path in files:
                key = str(path.relative_to(root))
                raw = path.read_bytes()
                digest = hashlib.sha256(raw).hexdigest()
                old = self.scalar("SELECT sha256 FROM imports WHERE source_path=?", key)
                if old == digest:
                    continue
                if old:
                    raise ValueError("Import source changed")
                obj = json.loads(raw)
                ids = (
                    obj.keys() if path.name == "guild_configs.json" else [path.stem[6:]]
                )
                for g in ids:
                    if not g.isdecimal() or (
                        g not in seen and self.revision(g) is not None
                    ):
                        raise ValueError("Guild conflict")
                    seen.add(g)
                    self.ensure(g, "legacy", "legacy")
                    if path.name == "guild_configs.json":
                        item = obj[g]
                        check_time(item["created_at"])
                        check_time(item["updated_at"])
                        cfg = GuildSpecificConfig.from_dict(item)
                        if str(cfg.guild_id) != g or cfg.provider not in (
                            "openai",
                            None,
                        ):
                            raise ValueError("Invalid configuration")
                        if cfg.model:
                            self.run(
                                "UPDATE guild_settings SET overrides_json=? WHERE guild_id=?",
                                json.dumps({"models.chat": cfg.model}),
                                g,
                            )
                        prompt = cfg.custom_system_prompt
                    else:
                        if str(obj["guild_id"]) != g:
                            raise ValueError("Guild mismatch")
                        prompt = obj.get("system_prompt")
                        for i, item in enumerate(obj["messages"]):
                            ts = check_time(item["created_at"])
                            msg = ChatMessage.from_dict(item)
                            if msg.role not in ("user", "assistant", "system"):
                                raise ValueError("role")
                            rid = f"{digest}:{i:010}"
                            self.run(
                                "INSERT INTO turns VALUES(?,?, 'legacy','sent',?,?,NULL,NULL)",
                                g,
                                rid,
                                ts,
                                ts,
                            )
                            mid = self.message(
                                g,
                                "legacy",
                                rid,
                                msg.role,
                                "\n".join(p.text or "" for p in msg.content),
                                ts,
                            )
                            for part in msg.content:
                                url = part.image_url or ""
                                if url.startswith("data:image/"):
                                    header, encoded = url.split(",", 1)
                                    self.image(
                                        g,
                                        mid,
                                        base64.b64decode(encoded, validate=True),
                                        header[5:].split(";")[0],
                                        None,
                                        ts,
                                    )
                    if prompt:
                        self.run(
                            "INSERT OR IGNORE INTO characters VALUES(?,?,?)",
                            g,
                            prompt,
                            self.now(),
                        )
                self.run(
                    "INSERT INTO imports VALUES(?,?,?,?)",
                    key,
                    digest,
                    self.now(),
                    json.dumps({"records": len(obj.get("messages", obj))}),
                )


def check_time(value):
    dt = datetime.fromisoformat(value)
    if not dt.tzinfo:
        raise ValueError("Missing timezone")
    return int(dt.timestamp())
