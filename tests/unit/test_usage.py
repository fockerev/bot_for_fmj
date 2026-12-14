import pytest

from bot.modules import repository
from bot.modules.config import AppConfig


def test_t18_t19(tmp_path):
    from importlib.util import find_spec

    assert find_spec("bot.modules.usage_service")
    from bot.modules.usage_service import Usage

    clock = [1796050800]
    db = repository.Repository(tmp_path, lambda: clock[0])
    config = AppConfig.load("bot/setting.yaml")
    config.options["usage"].update(global_limit_usd=0.0001, guild_limit_usd=0.0001)
    svc = Usage(db, config)
    one = svc.reserve("1", "a", "chat", "m", 60)
    with pytest.raises(PermissionError):
        svc.reserve("2", "b", "chat", "m", 60)
    svc.settle(one, 40, 10, 2)
    svc.settle(one, 60, 20, 3)
    assert svc.spent("1") == 40
    svc.settle(svc.reserve("1", "b", "chat", "m", 60), 60, 10, 3)
    assert db.scalar("select count(*) from alerts where scope_key='1'") == 4
    with pytest.raises(PermissionError):
        svc.reserve("1", "c", "chat", "m", 1)
    clock[0] += 32 * 86400
    assert svc.spent("1") == 0
    db.db.close()


async def test_notification_isolation(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bot.modules.usage_service import Usage

    db = repository.Repository(tmp_path)
    config = AppConfig.load("bot/setting.yaml")
    config.options["usage"]["notification_channel_id"] = "3"
    usage = Usage(db, config)
    db.run(
        "insert into alerts values ('1','2026-01',50,null),('global','2026-01',50,null)"
    )
    await usage.notify(
        SimpleNamespace(
            get_channel=lambda _: SimpleNamespace(
                guild=SimpleNamespace(id=1), send=AsyncMock(side_effect=RuntimeError)
            )
        )
    )
    assert db.scalar("select count(*) from alerts where sent_at is null") == 1
    db.db.close()


def test_restore_threshold_alerts_after_crash(tmp_path):
    from bot.modules.usage_service import Usage

    config = AppConfig.load("bot/setting.yaml")
    config.options["usage"].update(global_limit_usd=0.0001, guild_limit_usd=0.0001)
    db = repository.Repository(tmp_path)
    Usage(db, config).reserve("1", "request", "chat", "model", 90)
    db.db.close()
    db = repository.Repository(tmp_path)
    svc = Usage(db, config)
    svc.restore_alerts()
    svc.restore_alerts()
    assert svc.spent("1") == 90
    assert db.scalar("select count(*) from alerts") == 4
    db.db.close()
