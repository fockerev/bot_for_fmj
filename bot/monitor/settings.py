"""Owner-only server settings. Never accept arbitrary configuration paths."""

import json

from .read import parameters

NUMBERS = {
    "conversation.channel_history_limit": (0, 100),
    "conversation.short_term_limit": (1, 1000),
    "conversation.continuation.timeout_seconds": (1, 86400),
    "conversation.continuation.max_turns": (1, 1000),
    "memory.idle_seconds": (1, 86400),
    "memory.batch_messages": (1, 1000),
    "memory.retrieval_limit": (1, 100),
    "memory.history_days": (1, 36500),
    "memory.image_days": (1, 36500),
    "tools.max_search_calls": (1, 4),
    "tools.max_images": (1, 20),
    "tools.max_image_bytes": (1, 52428800),
    "agent.temperature": (0, 2),
}
FLAGS = {
    "conversation.continuation.enabled",
    "tools.web_search",
    "tools.url_reader",
    "tools.image_generation",
}


def editor(repo, config, g, available=None):
    base = config.effective(None, None)
    overrides = json.loads(
        repo.scalar("SELECT overrides_json FROM guild_settings WHERE guild_id=?", g)
        or "{}"
    )
    fields = {}
    for key, field in parameters(repo, config, g).items():
        if key in NUMBERS or key.startswith("output_limits."):
            low, high = NUMBERS.get(key, (1, 128000))
            field.update(
                type="number" if key == "agent.temperature" else "integer",
                min=low,
                max=high,
            )
        elif key in FLAGS or (key == "x_mcp" and base["x_mcp"]):
            field.update(type="boolean")
        elif key.startswith("models.") or key == "agent.image_model":
            section, name = key.split(".")
            purpose = "image_generation" if section == "agent" else name
            candidates = dict.fromkeys([base[section][name], *config.model_options])
            choices = [
                model
                for model in candidates
                if (available is None or model in available)
                and config.allows_model(purpose, model)
            ]
            field.update(type="model", choices=choices)
        elif key == "system_prompt":
            field.update(type="text")
        else:
            continue
        field["overridden"] = key in overrides or (
            key == "system_prompt" and field["source"] == "Guild"
        )
        fields[key] = field
    return {
        "revision": repo.revision(g) or 0,
        "fields": fields,
        "models_checked": available is not None,
    }


def validate_field(field, value):
    kind = field["type"]
    if kind == "boolean":
        return type(value) is bool
    if kind == "text":
        return isinstance(value, str) and bool(value.strip()) and len(value) <= 4000
    if kind == "model":
        return value in field["choices"]
    if kind == "integer" and type(value) is not int:
        return False
    return type(value) in (int, float) and field["min"] <= value <= field["max"]


def save_settings(repo, config, g, payload, available=None):
    if not isinstance(payload, dict) or set(payload) != {"revision", "changes"}:
        raise ValueError
    changes = payload["changes"]
    if (
        type(payload["revision"]) is not int
        or not isinstance(changes, dict)
        or not changes
    ):
        raise ValueError
    current = editor(repo, config, g, available)
    if payload["revision"] != current["revision"]:
        return False
    overrides = json.loads(
        repo.scalar("SELECT overrides_json FROM guild_settings WHERE guild_id=?", g)
        or "{}"
    )
    character = None
    for key, value in changes.items():
        field = current["fields"].get(key)
        if not field or (value is not None and not validate_field(field, value)):
            raise ValueError
        if key == "system_prompt":
            character = value or ""
        elif value is None:
            overrides.pop(key, None)
        else:
            overrides[key] = value
    config.save_guild(repo, g, overrides, character=character)
    return True
