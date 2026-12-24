import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from bot.modules.config import AppConfig
from bot.modules.repository import Repository

OWNER = ("owner", "owner-pass")
OPERATOR = ("operator", "operator-pass")
BASE = "/api/guilds/1/"


def add_turn(repo, g, i, status="sent"):
    repo.ensure(g, "42")
    repo.run(
        "INSERT INTO turns VALUES(?,?,?,?,?,?,NULL,NULL)", g, str(i), "42", status, i, i
    )
    mid = repo.message(g, "42", str(i), "user", f"<secret-{g}-{i}>", i)
    repo.message(g, "42", str(i), "assistant", "reply", i)
    return mid


@pytest.fixture
def setup(tmp_path):
    bot = SimpleNamespace(
        is_ready=lambda: True,
        guild_ids=[1],
        guilds=[SimpleNamespace(id=i, name=str(i)) for i in (10, 1)],
        get_channel=lambda _: None,
    )
    config = AppConfig.load(Path("bot/setting.yaml"))
    repo = Repository(tmp_path)
    yield bot, repo, config
    repo.db.close()


async def test_m01_no_listener_without_opt_in_and_hashes(setup, monkeypatch):
    from bot.monitor import run_monitor

    monkeypatch.delenv("MONITOR_OWNER_HASH", raising=False)
    await asyncio.wait_for(run_monitor(*setup), 1)
    setup[2].options["monitor"]["enabled"] = True
    await asyncio.wait_for(run_monitor(*setup), 1)


@pytest.fixture
async def client(setup, monkeypatch):
    from argon2 import PasswordHasher

    from bot.monitor import create_app

    hasher = PasswordHasher(time_cost=1, memory_cost=1024)
    for name, password in (OWNER, OPERATOR):
        monkeypatch.setenv(f"MONITOR_{name.upper()}_HASH", hasher.hash(password))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    app = create_app(*setup)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost", auth=OWNER
    ) as web:
        yield web, app.state.errors


async def test_m02_history_guard(client, setup):
    web, _ = client
    add_turn(setup[1], "1", 1)
    history = BASE + "history"
    assert (await web.get(history, auth=None)).status_code == 401
    assert (await web.get(history, auth=OPERATOR)).status_code == 403
    assert "<secret-1-1>" in (await web.get(history)).text
    for path in (
        "/",
        "/api/guilds",
        BASE + "overview",
        BASE + "parameters",
        BASE + "errors",
    ):
        response = await web.get(path, auth=OPERATOR)
        assert response.status_code == 200
        assert "対話履歴" not in response.text and "<secret-" not in response.text
        assert response.headers["cache-control"] == "no-store"
    assert (await web.get("/api/guilds/2/history")).status_code == 404
    setup[0].is_ready = lambda: False
    assert (await web.get(history)).status_code == 503


async def test_m03_m04_history_selection_and_usage(client, setup):
    web, _ = client
    repo = setup[1]
    for i in range(101):
        mid = add_turn(repo, "1", i)
    add_turn(repo, "1", 101, "failed")
    add_turn(repo, "1", 102)
    repo.run("DELETE FROM messages WHERE request_id='102' AND role='user'")
    add_turn(repo, "10", 100)
    for i, g, n, m in [(1, "1", 10, 3), (2, "1", 20, 4), (3, "10", 100, 70)]:
        repo.run(
            "INSERT INTO token_usage VALUES(?,?,'100','chat','model','2026-01',?,?,0,0,'settled','1',100)",
            g,
            str(i),
            n,
            m,
        )
    for _ in range(2):
        repo.image("1", mid, b"data", "image/png", None, 100)
    rows = (await web.get(BASE + "history")).json()["data"]
    assert [row["user"] for row in rows] == [
        f"<secret-1-{i}>" for i in range(100, 0, -1)
    ]
    assert rows[0]["attachments"] == 2
    assert rows[0]["input_tokens"] == 30
    assert rows[0]["output_tokens"] == 7
    assert rows[1]["input_tokens"] is None
    assert rows[1]["response_ms"] is None
    overview = (await web.get(BASE + "overview")).json()["data"]
    assert overview["image_bytes"] == 8
    repo.run("update attachments set relative_path=NULL")
    assert (await web.get(BASE + "overview")).json()["data"]["image_bytes"] == 0


async def test_m05_error_isolation_and_sources(client, setup):
    web, errors = client
    repo = setup[1]
    repo.ensure("1")
    repo.run(
        """UPDATE guild_settings SET overrides_json='{"models.chat":"gpt-4.1-mini"}'"""
    )
    result = (await web.get(BASE + "parameters")).json()["data"]
    assert result["models.chat"] == {"value": "gpt-4.1-mini", "source": "Guild"}
    logger = logging.getLogger("test")
    logger.addHandler(errors)
    logger.warning("secret")
    for g in (None, 1, 10):
        try:
            raise TimeoutError("secret")
        except TimeoutError:
            logger.exception("secret", extra={"guild_id": g})
    logger.removeHandler(errors)
    result = await web.get(BASE + "errors", auth=OPERATOR)
    assert "secret" not in result.text
    rows = result.json()["data"]
    assert len(rows) == 2 and rows[0]["type"] == "TimeoutError"
    assert rows[0]["stack"][0]["file"] == "test_monitor.py"


async def test_m06_rejections(client, setup):
    web, _ = client
    for path in (
        "/",
        "/api/guilds",
        *(BASE + tab for tab in ("overview", "parameters", "history", "errors")),
    ):
        assert (await web.post(path)).status_code == 405
    for headers in ({"Host": "example.org"}, {"Origin": "https://example.org"}):
        assert (await web.get("/", headers=headers)).status_code == 403
    assert (await web.get("/docs")).status_code == 404
    setup[1].path = setup[1].root / "missing.db"
    result = await web.get(BASE + "history")
    assert result.status_code == 503
    assert not setup[1].path.exists()


async def test_distinct_passwords_required_even_with_different_salts(
    setup, client, monkeypatch
):
    from argon2 import PasswordHasher
    from httpx import ASGITransport, AsyncClient

    from bot.monitor import create_app

    monkeypatch.setenv(
        "MONITOR_OPERATOR_HASH",
        PasswordHasher(time_cost=1, memory_cost=1024).hash(OWNER[1]),
    )
    async with AsyncClient(
        transport=ASGITransport(app=create_app(*setup)), base_url="http://localhost"
    ) as web:
        assert (await web.get("/", auth=OWNER)).status_code == 401


async def test_m01_loopback_startup_and_shutdown(setup, client, monkeypatch):
    from bot.monitor import MonitorServer, run_monitor

    setup[2].options["monitor"].update(enabled=True, port=0)
    listening = asyncio.get_running_loop().create_future()
    start = MonitorServer.startup
    monkeypatch.delenv("BOT_MONITOR_CONTAINER", raising=False)
    hosts = []

    async def loopback(server, sockets=None):
        hosts.append(server.config.host)
        server.config.host = "127.0.0.1"
        await start(server, sockets)
        listening.set_result(server.servers[0])

    monkeypatch.setattr(MonitorServer, "startup", loopback)
    task = asyncio.create_task(run_monitor(*setup))
    try:
        server = await asyncio.wait_for(listening, 3)
        assert hosts == ["127.0.0.1"]
        port = server.sockets[0].getsockname()[1]
        async with httpx.AsyncClient(trust_env=False) as web:
            response = await web.get(f"http://127.0.0.1:{port}/", auth=OWNER)
            assert response.status_code == 200
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 3)
    assert not server.is_serving()


async def test_monitor_omits_disabled_temperature(client, setup):
    cfg = setup[2]
    cfg.model_options[cfg.agent.model] = {"temperature": False}
    params = (await client[0].get(BASE + "parameters")).json()["data"]
    assert "agent.temperature" not in params


async def test_register_guild_requires_owner_origin_and_membership(client, setup):
    from unittest.mock import AsyncMock

    bot, _, _ = setup
    bot.register_guild = AsyncMock(return_value=True)
    web, _ = client
    headers = {"Origin": "http://localhost", "X-Monitor-Action": "register"}
    endpoint = "/api/guilds/10/register"
    assert 'id="register"' in (await web.get("/")).text
    assert 'id="register"' not in (await web.get("/", auth=OPERATOR)).text
    assert (await web.get("/api/guilds")).json()["data"][0]["registered"]
    assert (await web.post(endpoint, headers=headers, auth=None)).status_code == 401
    assert (await web.post(endpoint, headers=headers, auth=OPERATOR)).status_code == 403
    for invalid in (
        {"Origin": "http://localhost"},
        {"X-Monitor-Action": "register"},
        {**headers, "Origin": "https://example.org"},
    ):
        assert (await web.post(endpoint, headers=invalid)).status_code == 403
    for value in ("0", "abc", "01", str(2**64)):
        result = await web.post(f"/api/guilds/{value}/register", headers=headers)
        assert result.status_code == 400
    assert (
        await web.post("/api/guilds/22/register", headers=headers)
    ).status_code == 404
    bot.is_ready = lambda: False
    assert (await web.post(endpoint, headers=headers)).status_code == 503
    bot.register_guild.assert_not_awaited()
    bot.is_ready = lambda: True
    response = await web.post(endpoint, headers=headers)
    assert response.json()["data"] == {"id": "10", "added": True}
    bot.register_guild.assert_awaited_once_with(10)


async def test_edit_guild_parameters(client, setup):
    from unittest.mock import Mock

    bot, db, cfg = setup
    bot.chat = Mock()
    web, _ = client
    path = BASE + "settings"
    headers = {"Origin": "http://localhost", "X-Monitor-Action": "settings"}
    assert (await web.get(path, auth=OPERATOR)).status_code == 403
    assert 'id="editor"' not in (await web.get("/", auth=OPERATOR)).text
    db.ensure("1")
    db.run("""UPDATE guild_settings SET role_ids_json='["42"]'""")
    initial = (await web.get(path)).json()["data"]
    assert "agent.temperature" not in initial["fields"]
    assert "x_mcp" not in initial["fields"]
    changes = {
        "models.chat": "gpt-4.1",
        "output_limits.chat": 2000,
        "tools.web_search": False,
        "tools.image_generation": False,
        "conversation.continuation.enabled": True,
        "memory.idle_seconds": 90,
        "system_prompt": "短く答える",
    }
    payload = {"revision": initial["revision"], "changes": changes}
    assert (
        await web.post(path, json=payload, headers=headers, auth=OPERATOR)
    ).status_code == 403
    assert (await web.post(path, json=payload)).status_code == 403
    assert (
        await web.post("/api/guilds/77/settings", json=payload, headers=headers)
    ).status_code == 404
    assert (await web.post(path, json=payload, headers=headers)).status_code == 200
    bot.chat.reset.assert_called_once_with("1")
    assert (await web.post(path, json=payload, headers=headers)).status_code == 409
    edited = (await web.get(path)).json()["data"]
    assert "agent.temperature" in edited["fields"]
    assert not edited["fields"]["models.vision"]["overridden"]
    for key, value in changes.items():
        assert edited["fields"][key]["value"] == value
        assert edited["fields"][key]["overridden"]
    assert cfg.effective(db, "10") == cfg.effective(None, None)
    assert cfg.effective(db, "1")["roles"] == ["42"]
    restored = Repository(db.root)
    try:
        assert cfg.effective(restored, "1")["output_limits"]["chat"] == 2000
    finally:
        restored.db.close()
    payload = {"revision": edited["revision"], "changes": dict.fromkeys(changes)}
    assert (await web.post(path, json=payload, headers=headers)).status_code == 200
    assert cfg.effective(db, "1") == {**cfg.effective(None, None), "roles": ["42"]}


async def test_settings_validation_is_atomic(client, setup):
    bot, db, cfg = setup
    web, _ = client
    cfg.mcp.enabled = True
    headers = {"Origin": "http://localhost", "X-Monitor-Action": "settings"}
    for key, value in (
        ("monitor.port", 9999),
        ("roles", ["1"]),
        ("models.chat", "unknown"),
        ("models.embedding", "gpt-4.1"),
        ("system_prompt", " "),
        ("memory.history_days", 2),
        ("tools.max_images", False),
        ("tools.web_search", 1),
        ("output_limits.chat", 0),
        ("output_limits.chat", 128000),
        ("conversation.channel_history_limit", 101),
    ):
        payload = {"revision": 0, "changes": {"system_prompt": "new", key: value}}
        assert (
            await web.post(BASE + "settings", json=payload, headers=headers)
        ).status_code == 400
        assert db.revision("1") is None
        assert not db.scalar("select count(*) from characters")
    bot.chat = SimpleNamespace(reset=lambda g: None)
    payload = {"revision": 0, "changes": {"x_mcp": False}}
    assert (
        await web.post(BASE + "settings", json=payload, headers=headers)
    ).status_code == 200
    assert not cfg.effective(db, "1")["x_mcp"]
    assert cfg.effective(db, "10")["x_mcp"]


async def test_project_model_choices(client, setup, monkeypatch):
    from unittest.mock import AsyncMock

    bot, db, cfg = setup
    bot.chat = SimpleNamespace(reset=lambda g: None)
    web, _ = client
    path = BASE + "settings"
    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    fetch = AsyncMock(
        return_value={
            "gpt-6.3-astra",
            "gpt-image-2.6-flare",
            "text-embedding-3-large",
            "unrelated",
        }
    )
    monkeypatch.setattr("bot.monitor.models.fetch_models", fetch)
    assert (await web.get(path, auth=OPERATOR)).status_code == 403
    fetch.assert_not_called()
    data = (await web.get(path)).json()["data"]
    assert data["models_checked"]
    fields = data["fields"]
    assert fields["models.chat"]["value"] == "gpt-6.2-sol"
    assert fields["models.chat"]["choices"] == ["gpt-6.3-astra"]
    assert fields["models.embedding"]["choices"] == ["text-embedding-3-large"]
    assert fields["agent.image_model"]["choices"] == ["gpt-image-2.6-flare"]
    headers = {"Origin": "http://localhost", "X-Monitor-Action": "settings"}
    payload = {"revision": 0, "changes": {"models.chat": "gpt-4.1"}}
    assert (await web.post(path, json=payload, headers=headers)).status_code == 400
    payload["changes"] = {"agent.image_model": "gpt-image-2.6-flare"}
    assert (await web.post(path, json=payload, headers=headers)).status_code == 200
    image = (await web.get(path)).json()["data"]["fields"]["agent.image_model"]
    assert image["value"] == "gpt-image-2.6-flare" and image["source"] == "Guild"
    assert cfg.effective(db, "10")["agent"]["image_model"] == "gpt-image-2"
    fetch.assert_awaited_once()


async def test_model_list_fallback(client, monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    monkeypatch.setattr(
        "bot.monitor.models.fetch_models", AsyncMock(side_effect=TimeoutError)
    )
    data = (await client[0].get(BASE + "settings")).json()["data"]
    assert not data["models_checked"]
    fields = data["fields"]
    assert "gpt-5.4-mini" in fields["models.vision"]["choices"]
    assert "gpt-image-2" not in fields["models.chat"]["choices"]
    assert "text-embedding-3-small" not in fields["agent.image_model"]["choices"]
    assert "gpt-6.2-sol" not in fields["models.embedding"]["choices"]


async def test_channel_rag_owner_controls(client, setup):
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock

    from bot.cogs.channel_rag import ChannelRag

    web, _ = client
    bot, db, cfg = setup
    guild = bot.guilds[1]
    guild.me = object()
    guild.threads = []
    guild.default_role = object()
    permission = SimpleNamespace(
        view_channel=True, read_message_history=True, send_messages=True
    )
    channel = SimpleNamespace(
        id=42,
        name="ゲーム",
        is_nsfw=lambda: False,
        overwrites={},
        guild=guild,
        permissions_for=lambda _: permission,
        send=AsyncMock(),
    )

    async def history(**kwargs):
        assert kwargs["limit"] == 100
        yield SimpleNamespace(
            guild=guild,
            channel=channel,
            id=100,
            author=SimpleNamespace(bot=False),
            content="秘密の投稿",
            is_system=lambda: False,
            webhook_id=None,
            created_at=datetime.now(UTC),
        )

    channel.history = history
    guild.text_channels = [channel]
    bot.repo, bot.app_config, bot.command_prefix = db, cfg, "/"
    bot.conversation = SimpleNamespace(allowed=lambda *args: True)
    bot.chat = SimpleNamespace(rag=ChannelRag(bot))
    path = BASE + "rag"
    headers = {"Origin": "http://localhost", "X-Monitor-Action": "rag"}
    payload = {"action": "enable", "limit": 0, "channel": "42", "revision": 0}

    async def post(**changes):
        return await web.post(path, json=payload | changes, headers=headers)

    assert (await web.get(path, auth=OPERATOR)).status_code == 403
    assert (
        await web.post(path, json=payload, headers=headers, auth=OPERATOR)
    ).status_code == 403
    assert (await web.post(path, json=payload)).status_code == 403
    assert (await post(channel="43")).status_code == 403
    assert (await post(limit=5001)).status_code == 400
    assert (await post(limit=True)).status_code == 400
    assert (await post(action="unknown")).status_code == 400
    permission.read_message_history = False
    assert (await post()).status_code == 403
    permission.read_message_history = True
    channel.send.assert_not_called()
    assert (await post()).status_code == 200
    channel.send.assert_awaited_once()
    assert (await post()).status_code == 409
    assert (await post(action="import", limit=100)).status_code == 200
    result = await web.get(path)
    assert "秘密の投稿" not in result.text
    row = result.json()["data"]["channels"][0]
    assert row["enabled"] and row["count"] == 1 and row["name"] == "#ゲーム"
    guild.text_channels = []
    assert not (await web.get(path)).json()["data"]["channels"][0]["available"]
    assert (await post(action="disable", revision=3)).status_code == 409
    assert (await post(action="disable")).status_code == 200
    assert not db.scalar("SELECT count(*) FROM rag_fts")
    assert not db.scalar("SELECT count(*) FROM rag_channels")


async def test_lan_monitor_requires_explicit_host_and_same_origin(
    setup, client, monkeypatch
):
    from bot.monitor import create_app

    address = "192.168.1.100:8082"
    origin = f"http://{address}"
    setup[2].options["monitor"]["port"] = 8082
    assert (await client[0].get(origin + "/")).status_code == 403
    monkeypatch.setenv("MONITOR_HOST", "192.168.1.100")
    monkeypatch.setenv("BOT_MONITOR_CONTAINER", "1")
    app = create_app(*setup)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("192.168.1.50", 4567)),
        base_url=origin,
        auth=OWNER,
    ) as web:
        assert (await web.get("/", auth=None)).status_code == 401
        assert (await web.get("/")).status_code == 200
        assert (await web.get("http://localhost:8082/")).status_code == 200
        assert (await web.get("http://127.0.0.1:8082/")).status_code == 200
        for host in ("192.168.1.101:8082", "192.168.1.100:8083", "example.org"):
            assert (await web.get("/", headers={"Host": host})).status_code == 403
        headers = {"Origin": origin, "X-Monitor-Action": "settings"}
        setup[0].chat = SimpleNamespace(reset=lambda g: None)
        body = {"revision": 0, "changes": {"tools.web_search": False}}
        path = BASE + "settings"
        assert (
            await web.post(
                path, json=body, headers=headers | {"Origin": "http://localhost:8082"}
            )
        ).status_code == 403
        assert (
            await web.post(path, json=body, headers=headers, auth=OPERATOR)
        ).status_code == 403
        assert (await web.post(path, json=body, headers=headers)).status_code == 200
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.4", 4567)),
        base_url=origin,
        auth=OWNER,
    ) as web:
        assert (
            await web.get(
                "/", headers={"Host": "localhost", "X-Forwarded-For": "192.168.1.50"}
            )
        ).status_code == 403


def test_lan_host_restrictions(setup, client, monkeypatch):
    from bot.monitor import create_app, private_ipv4

    for ip in ("10.1.2.3", "172.16.0.4", "172.31.255.1", "192.168.1.100"):
        assert private_ipv4(ip)
    for host in (
        "0.0.0.0",
        "8.8.8.8",
        "169.254.1.1",
        "172.32.0.1",
        "::",
        "example.org",
    ):
        monkeypatch.setenv("MONITOR_HOST", host)
        with pytest.raises(ValueError, match="MONITOR_HOST"):
            create_app(*setup)
