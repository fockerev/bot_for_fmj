"""Queries run off the event loop on an independent SQLite snapshot."""

import json
import sqlite3
import time
from contextlib import closing
from copy import copy
from datetime import datetime, timedelta, timezone
from importlib.metadata import version

import psutil

if __package__ == "bot.monitor":
    from bot.modules.usage_service import Usage
else:
    from modules.usage_service import Usage

PROCESS = psutil.Process()
PROCESS.cpu_percent()

HISTORY = """
WITH recent AS (
 SELECT t.request_id,t.channel_id,t.response_ms,t.tool_names_json,t.sent_at,
        u.created_at,u.display_name,u.text AS user,a.text AS assistant,u.id
 FROM turns t JOIN channels c USING(guild_id,channel_id)
 JOIN messages u USING(guild_id,request_id)
 JOIN messages a USING(guild_id,request_id)
 WHERE t.guild_id=:g AND c.kind IN ('channel','thread') AND t.status='sent'
 AND u.role='user' AND a.role='assistant'
 ORDER BY sent_at DESC,request_id DESC LIMIT :n
), calls AS (
 SELECT request_id,group_concat(DISTINCT model) AS models,
        CASE WHEN count(input_tokens)=count(*) THEN sum(input_tokens) END AS input_tokens,
        CASE WHEN count(output_tokens)=count(*) THEN sum(output_tokens) END AS output_tokens
 FROM token_usage WHERE guild_id=:g AND purpose='chat' AND status='settled'
 AND request_id IN (SELECT request_id FROM recent)
 GROUP BY request_id
)
SELECT created_at,channel_id,display_name,user,assistant,response_ms,tool_names_json,
       models,input_tokens,output_tokens,
       (SELECT count(*) FROM attachments WHERE guild_id=:g AND message_id=recent.id) AS attachments
FROM recent LEFT JOIN calls USING(request_id)
ORDER BY sent_at DESC,request_id DESC
"""


def history(repo, config, g):
    entries = []
    for row in repo.db.execute(
        HISTORY, {"g": g, "n": config.options["monitor"]["history_limit"]}
    ):
        entry = dict(row)
        names = entry.pop("tool_names_json")
        entry["tools"] = json.loads(names) if names else None
        entries.append(entry)
    return entries


def parameters(repo, config, g):
    resolved = config.effective(repo, g)
    overrides = json.loads(
        repo.scalar("SELECT overrides_json FROM guild_settings WHERE guild_id=?", g)
        or "{}"
    )

    def source(key):
        if key in overrides:
            return "Guild"
        return "共通" if key in config.explicit else "既定"

    fields = (
        "conversation.channel_history_limit conversation.short_term_limit "
        "conversation.continuation.enabled conversation.continuation.timeout_seconds "
        "conversation.continuation.max_turns memory.idle_seconds memory.batch_messages "
        "memory.retrieval_limit memory.history_days memory.image_days tools.web_search "
        "tools.url_reader tools.image_generation tools.max_images tools.max_search_calls tools.max_image_bytes "
    )
    result = {}
    for key in fields.split():
        value = resolved
        for part in key.split("."):
            value = value[part]
        result[key] = {"value": value, "source": source(key)}
    for purpose in (
        "chat",
        "memory_extraction",
        "summarization",
        "vision",
        "web_search",
        "relevance",
        "embedding",
    ):
        key = f"models.{purpose}"
        origin = source(key)
        if key in overrides and overrides[key] != resolved["models"][purpose]:
            origin = "共通" if key in config.explicit else "既定"
        if (
            purpose != "embedding"
            and not overrides.get(key)
            and not config.options["models"][purpose]
        ):
            origin = (
                "共通"
                if purpose == "chat"
                or resolved["models"][purpose] != resolved["models"]["chat"]
                else result["models.chat"]["source"]
            )
        result[key] = {"value": resolved["models"][purpose], "source": origin}
    result["system_prompt"] = {
        "value": resolved["system_prompt"],
        "source": "Guild"
        if repo.scalar("SELECT 1 FROM characters WHERE guild_id=?", g)
        else "共通",
    }
    for purpose, limit in resolved["output_limits"].items():
        key = f"output_limits.{purpose}"
        result[key] = {
            "value": limit,
            "source": "Guild" if key in overrides else "共通",
        }
    for attr in ("temperature", "max_tokens"):
        if attr == "temperature" and not config.model_options.get(
            resolved["models"]["chat"], {}
        ).get("temperature", True):
            continue
        result["agent." + attr] = {
            "value": resolved["agent"].get(attr, getattr(config.agent, attr)),
            "source": "Guild" if "agent." + attr in overrides else "共通",
        }
    result["agent.image_model"] = {
        "value": resolved["agent"]["image_model"],
        "source": "Guild"
        if overrides.get("agent.image_model") == resolved["agent"]["image_model"]
        else "共通",
    }
    result["x_mcp"] = {
        "value": resolved["x_mcp"],
        "source": "Guild" if "x_mcp" in overrides else "共通",
    }
    return result


def overview(repo, config, g):
    now = datetime.fromtimestamp(repo.now(), timezone(timedelta(hours=9)))
    usage = Usage(repo, config)
    inputs, outputs = usage.totals(g)
    images = size = 0
    root = repo.root.resolve()
    for (rel,) in repo.run(
        "SELECT relative_path FROM attachments WHERE guild_id=? AND relative_path IS NOT NULL",
        g,
    ):
        path = root / rel
        if path.resolve() != path or path.parent != root / "attachments" / g:
            continue
        try:
            if path.is_file():
                size += path.stat().st_size
                images += 1
        except FileNotFoundError:
            continue
    db_bytes = repo.path.stat().st_size
    try:
        db_bytes += repo.path.with_name(repo.path.name + "-wal").stat().st_size
    except FileNotFoundError:
        pass
    return {
        "uptime": int(time.time() - PROCESS.create_time()),
        "maf_version": version("agent-framework-core"),
        "cpu_percent": PROCESS.cpu_percent(),
        "rss_bytes": PROCESS.memory_info().rss,
        "db_bytes": db_bytes,
        "turns": repo.scalar(
            "SELECT count(*) FROM turns WHERE guild_id=? AND status='sent' AND sent_at>=?",
            g,
            now.replace(hour=0, minute=0, second=0).timestamp(),
        ),
        "monthly_input_tokens": inputs,
        "monthly_output_tokens": outputs,
        "memories": repo.scalar("SELECT count(*) FROM memories WHERE guild_id=?", g),
        "images": images,
        "image_bytes": size,
    }


def read(repo, config, g, tab):
    view = copy(repo)
    with closing(
        sqlite3.connect(repo.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
    ) as db:
        view.db = db
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        return {"history": history, "parameters": parameters, "overview": overview}[
            tab
        ](view, config, g)
