"""Authenticated local and optional LAN monitor for the bot process."""

import asyncio
import base64
import logging
import os
import re
from contextlib import nullcontext
from datetime import UTC, datetime
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path

import discord
import uvicorn
from argon2 import PasswordHasher, Type, extract_parameters
from argon2.exceptions import VerifyMismatchError
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, Response
from jinja2 import Environment, FileSystemLoader

from . import rag
from .errors import ErrorLog
from .models import ModelCatalog
from .read import read
from .settings import editor, save_settings

ROOT = Path(__file__).parent
LOGGER = logging.getLogger("bot_for_fmj")
HASHER = PasswordHasher()


def verify(encoded, password):
    try:
        return HASHER.verify(encoded, password)
    except VerifyMismatchError:
        return False


def failure(status):
    return JSONResponse(
        {"code": status},
        status_code=status,
        headers={"WWW-Authenticate": 'Basic realm="monitor", charset="UTF-8"'}
        if status == 401
        else {},
    )


PRIVATE_NETWORKS = tuple(
    IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)


def private_ipv4(host):
    try:
        address = IPv4Address(host)
    except ValueError:
        return False
    return any(address in network for network in PRIVATE_NETWORKS)


def create_app(bot, repo, config):
    settings = config.options["monitor"]
    host_ip = os.getenv("MONITOR_HOST") or "127.0.0.1"
    lan_host = None
    if host_ip != "127.0.0.1":
        if not private_ipv4(host_ip):
            raise ValueError("MONITOR_HOST must be a private IPv4 address")
        if os.getenv("BOT_MONITOR_CONTAINER") == "1":
            lan_host = f"{host_ip}:{settings['port']}"
    hashes = {
        role: os.environ[f"MONITOR_{role.upper()}_HASH"]
        for role in ("owner", "operator")
    }
    for encoded in hashes.values():
        if extract_parameters(encoded).type != Type.ID or verify(encoded, ""):
            raise ValueError("Invalid credentials")
    if hashes["owner"] == hashes["operator"]:
        raise ValueError("Duplicate credentials")
    secrets = {
        v
        for k, v in os.environ.items()
        if v and k.endswith(("_TOKEN", "_KEY", "_SECRET", "_PASSWORD", "_HASH"))
    }
    for server in config.mcp.servers:
        secrets.update(v for v in server.headers.values() if v)

    def redact(value):
        if isinstance(value, dict):
            return {k: redact(v) for k, v in value.items()}
        if isinstance(value, list):
            return [redact(v) for v in value]
        if isinstance(value, str):
            for secret in secrets:
                value = value.replace(secret, "***")
            return re.sub(
                r"(?i)(?:https?://(?:cdn|media)\.discordapp\.(?:com|net)/attachments/\S+|(?:authorization:\s*|bearer\s+|basic\s+|sk-)[^\n]+)",
                "***",
                value,
            )
        return value

    def success(data):
        return JSONResponse(
            {
                "as_of": datetime.now(UTC).isoformat(),
                "data": redact(jsonable_encoder(data)),
            }
        )

    app = FastAPI(
        openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False
    )
    errors = app.state.errors = ErrorLog(settings["error_limit"])
    auth_lock = asyncio.Lock()
    template = Environment(loader=FileSystemLoader(ROOT), autoescape=True).get_template(
        "index.html"
    )
    assets = {
        name: (ROOT / name).read_bytes() for name in ("monitor.js", "monitor.css")
    }

    distinct = False

    async def dispatch(request, call_next):
        nonlocal distinct
        if lan_host:
            peer = request.client.host if request.client else ""
            if peer != "127.0.0.1" and not private_ipv4(peer):
                return failure(403)
        host = request.headers.get("host", "").lower()
        if (
            (
                host != lan_host
                and not re.fullmatch(r"(127\.0\.0\.1|localhost)(:\d{1,5})?", host)
            )
            or len(request.headers.getlist("host")) != 1
            or len(request.headers.getlist("origin")) > 1
            or request.headers.get("origin", f"http://{host}") != f"http://{host}"
        ):
            return failure(403)
        try:
            scheme, encoded = request.headers.get("authorization", "").split(" ", 1)
            role, password = (
                base64.b64decode(encoded, validate=True).decode().split(":", 1)
            )
        except ValueError:
            return failure(401)
        if scheme.lower() != "basic" or role not in hashes:
            return failure(401)
        async with auth_lock:
            if not await asyncio.to_thread(verify, hashes[role], password):
                return failure(401)
            # Salted hashes cannot be compared until the first valid login.
            if not distinct:
                other = "operator" if role == "owner" else "owner"
                if await asyncio.to_thread(verify, hashes[other], password):
                    return failure(401)
                distinct = True
        action = re.fullmatch(r"/api/guilds/[^/]+/(register|settings|rag)", request.url.path)
        if request.method == "POST" and action:
            if (
                role != "owner"
                or request.headers.get("origin") != f"http://{host}"
                or request.headers.get("x-monitor-action") != action[1]
            ):
                return failure(403)
        elif request.method != "GET":
            return failure(405)
        request.state.role = role
        response = await call_next(request)
        return (
            failure(response.status_code) if response.status_code >= 400 else response
        )

    @app.middleware("http")
    async def protect(request, call_next):
        try:
            response = await dispatch(request, call_next)
        except Exception:  # noqa: BLE001 - prevent leaking exceptions to HTTP clients
            response = failure(503)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
                "X-Content-Type-Options": "nosniff",
            }
        )
        return response

    @app.get("/")
    async def home(request: Request):
        return HTMLResponse(
            template.render(owner=request.state.role == "owner", settings=settings)
        )

    @app.get("/monitor.js")
    async def script():
        return Response(assets["monitor.js"], media_type="text/javascript")

    @app.get("/monitor.css")
    async def style():
        return Response(assets["monitor.css"], media_type="text/css")

    @app.get("/api/guilds")
    async def guilds():
        if not bot.is_ready():
            return failure(503)
        return success(
            [
                {"id": str(g.id), "name": g.name, "registered": g.id in bot.guild_ids}
                for g in sorted(bot.guilds, key=lambda item: item.id)
            ]
        )

    @app.post("/api/guilds/{g}/register")
    async def register(g: str):
        if not bot.is_ready():
            return failure(503)
        if not re.fullmatch(r"[1-9][0-9]{0,19}", g) or int(g) >= 2**64:
            return failure(400)
        if not any(str(x.id) == g for x in bot.guilds):
            return failure(404)
        try:
            added = await bot.register_guild(int(g))
        except discord.HTTPException:
            LOGGER.warning("Guild command sync failed", extra={"guild_id": g})
            return failure(502)
        return success({"id": g, "added": added})

    catalog = ModelCatalog()

    @app.api_route("/api/guilds/{g}/settings", methods=["GET", "POST"])
    async def guild_settings(request: Request, g: str):
        if request.state.role != "owner":
            return failure(403)
        payload = None
        if request.method == "POST":
            if request.headers.get("content-type", "").split(";")[0] != "application/json":
                return failure(415)
            try:
                payload = await request.json()
            except ValueError:
                return failure(400)
        if not bot.is_ready():
            return failure(503)
        if not any(str(x.id) == g for x in bot.guilds):
            return failure(404)
        if request.method == "GET":
            return success(editor(repo, config, g, await catalog.available()))
        try:
            if not save_settings(repo, config, g, payload, catalog.ids):
                return failure(409)
        except ValueError:
            return failure(400)
        bot.chat.reset(g)
        return success({"saved": True})

    @app.api_route("/api/guilds/{g}/rag", methods=["GET", "POST"])
    async def rag_settings(request: Request, g: str):
        if request.state.role != "owner":
            return failure(403)
        if request.method == "POST":
            if request.headers.get("content-type", "").split(";")[0] != "application/json":
                return failure(415)
            try:
                payload = await request.json()
            except ValueError:
                return failure(400)
        if not bot.is_ready():
            return failure(503)
        guild = next((x for x in bot.guilds if str(x.id) == g), None)
        if guild is None:
            return failure(404)
        if request.method == "GET":
            return success(rag.listing(repo,guild,bot.chat.rag))
        try:
            message = await rag.change(repo,guild,bot.chat.rag,payload)
        except PermissionError:
            return failure(403)
        except ValueError:
            return failure(400)
        except RuntimeError:
            return failure(409)
        return success({"message": message})

    @app.get("/api/guilds/{g}/{tab}")
    async def details(request: Request, g: str, tab: str):
        if tab == "history" and request.state.role != "owner":
            return failure(403)
        if not bot.is_ready():
            return failure(503)
        if tab not in ("overview", "parameters", "history", "errors") or not any(
            str(x.id) == g for x in bot.guilds
        ):
            return failure(404)
        if tab == "errors":
            return success(errors.recent(g))
        data = await asyncio.to_thread(read, repo, config, g, tab)
        if tab == "history":
            for row in data:
                channel = row.pop("channel_id")
                row["channel"] = getattr(bot.get_channel(int(channel)), "name", channel)
        if tab == "overview":
            data.update(
                ready=bot.is_ready(),
                bot_version=getattr(bot, "version", None),
                errors=sum(
                    row["level"] in {"ERROR", "CRITICAL"} for row in errors.recent(g)
                ),
            )
        return await asyncio.to_thread(success, data)

    return app


class MonitorServer(uvicorn.Server):
    # Discord owns process signals.
    def capture_signals(self):
        return nullcontext()

    async def run_until_exit(self):
        try:
            await self.serve()
        except SystemExit:
            LOGGER.error("Monitor port unavailable")


async def run_monitor(bot, repo, config):
    settings = config.options["monitor"]
    if not settings["enabled"]:
        return
    try:
        app = await asyncio.to_thread(create_app, bot, repo, config)
        server = MonitorServer(
            uvicorn.Config(
                app,
                host="0.0.0.0"
                if os.getenv("BOT_MONITOR_CONTAINER") == "1"
                else "127.0.0.1",
                port=settings["port"],
                access_log=False,
                log_config=None,
                proxy_headers=False,
                ws="none",
                lifespan="off",
                timeout_graceful_shutdown=3,
            )
        )
        LOGGER.addHandler(app.state.errors)
        task = asyncio.create_task(server.run_until_exit())
        try:
            await asyncio.shield(task)
        finally:
            LOGGER.removeHandler(app.state.errors)
            server.should_exit = True
            await task
    except Exception:  # noqa: BLE001 - isolate the optional server from Discord
        LOGGER.error("Monitor unavailable. Check configuration and credentials.")
