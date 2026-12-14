from importlib.util import find_spec

import pytest

from bot.modules.config import AppConfig
from bot.modules.memory_service import MemoryService
from bot.modules.repository import Repository


class Model:
    def __init__(self):
        self.calls = []

    async def __call__(self, g, r, p, t):
        assert p == "relevance"
        return '{"continue":true}'

    async def chat(self, g, r, messages, *args):
        self.calls.append([m.text_preview(2000) for m in messages])
        return "ok", []


@pytest.mark.asyncio
async def test_t04_t06(tmp_path):
    assert find_spec("bot.modules.conversation_service")
    from bot.modules.conversation_service import ConversationService

    clock = [1000]
    cfg = AppConfig.load("bot/setting.yaml")
    db = Repository(tmp_path, lambda: clock[0])
    model = Model()
    memory = MemoryService(db, cfg, model)
    svc = ConversationService(db, cfg, memory, model)

    async def send(text):
        return ["100"]

    async def ask(i, direct=True, u="1", c="1", **args):
        await svc.ask("1", c, u, str(i), "user", f"msg{i}", send, direct=direct, **args)

    await ask(1, recent=[("100", "5", "context")])
    await ask(1)
    await ask(2, False)
    assert len(model.calls) == 1
    assert "context" in str(model.calls[0])
    assert not db.scalar("SELECT count(*) FROM messages WHERE text LIKE '%context%'")
    cfg.options["conversation"]["continuation"]["enabled"] = True
    await ask(3)
    clock[0] += 119
    await ask(4, False, "2")
    await ask(5, False)
    assert len(model.calls) == 3
    clock[0] += 120
    await ask(6, False)
    assert len(model.calls) == 3
    await ask(7, c="2")
    assert "msg1" not in str(model.calls[-1])
    for i in range(8, 14):
        await ask(i, False, c="2")
    assert len(model.calls) == 9

    async def fail(text):
        raise RuntimeError()

    with pytest.raises(RuntimeError):
        await svc.ask("1", "1", "1", "14", "user", "failed", fail)
    await ask(15)
    assert not svc.allowed("1", "1", "14", clock[0])
    assert "failed" not in str(model.calls[-1])
    db.db.close()


async def test_purge_excludes_deleted_channels(tmp_path):
    from bot.modules.conversation_service import ConversationService

    db = Repository(tmp_path)
    db.ensure("1")
    db.run("update guilds set purged_at=1000")
    svc = ConversationService(db, None, None, None)
    assert not svc.allowed("1", "42", "55", 900)
    db.db.close()


async def test_forgotten_input_is_not_reprocessed(tmp_path):
    from bot.modules.conversation_service import ConversationService

    cfg = AppConfig.load("bot/setting.yaml")
    db = Repository(tmp_path)
    model = Model()
    memory = MemoryService(db, cfg, model)
    svc = ConversationService(db, cfg, memory, model)

    async def send(text):
        return ["97"]

    args = ("1", "2", "3", "96", "user", "forgotten", send)
    await svc.ask(*args)
    mid = db.scalar("select id from messages where role='user'")
    memory.forget("1", [memory.save("1", "2", "3", "forgotten", [mid])])
    await svc.ask(*args)
    assert len(model.calls) == 1
    assert not db.scalar("select count(*) from turns")
    db.db.close()
