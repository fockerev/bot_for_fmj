"""Read-only X MCP operations exposed to the chat agent."""

import re
from typing import Literal

XCategory = Literal[
    "posts", "news", "users", "profile", "author_posts", "trends", "spaces"
]
_POSTS = ("search_posts_recent", "search_posts", "search_posts_all")
_TOOLS = {
    "posts": _POSTS,
    "author_posts": _POSTS,
    "news": ("search_news",),
    "users": ("search_users",),
    "profile": ("get_users_by_username",),
    "trends": ("get_trends_by_woeid",),
    "spaces": ("search_spaces",),
}
JAPAN_WOEID = 23424856


def select_tool(category: XCategory, available: set[str], allowed: list[str]) -> str:
    for name in _TOOLS[category]:
        if name in available and (not allowed or name in allowed):
            return name
    raise ValueError("No permitted X tool for this category")


def tool_arguments(category: XCategory, query: str, schema: dict, limit: int) -> dict:
    props = schema["properties"]
    if category in ("profile", "author_posts"):
        username = query.removeprefix("@")
        if not re.fullmatch(r"[a-zA-Z0-9_]{1,15}", username):
            raise ValueError("Invalid X username")
        if category == "profile":
            args = {"username": username}
        else:
            args = {"query": f"from:{username}"}
    elif category == "trends":
        args = {
            "woeid": str(JAPAN_WOEID)
            if props["woeid"].get("type") == "string"
            else JAPAN_WOEID
        }
    else:
        args = {"query": query}

    if category in ("users", "profile") and "user.fields" in props:
        fields = props["user.fields"]
        choices = fields.get("items", {}).get("enum", [])
        selected = [
            f
            for f in ("description", "public_metrics", "verified", "created_at")
            if f in choices
        ]
        if selected:
            args["user.fields"] = selected
    for key in ("max_results", "max_trends"):
        if key in props:
            bounds = props[key]
            minimum = bounds.get(
                "minimum", 10 if category in ("posts", "author_posts") else 1
            )
            args[key] = max(minimum, min(limit, bounds.get("maximum", 100)))
            break
    if (
        not args.keys() <= props.keys()
        or not set(schema.get("required", [])) <= args.keys()
    ):
        raise ValueError("Unsupported X tool parameters")
    return args
