from datetime import datetime, timezone

from bot.modules.config import AppConfig
from bot.modules.repository import Repository
from bot.modules.usage_service import Usage


def test_monthly_usage(tmp_path):
    db = Repository(tmp_path)
    cfg = AppConfig.load("bot/setting.yaml")
    svc = Usage(db, cfg)
    boundary = datetime(2026, 1, 31, 15, tzinfo=timezone.utc).timestamp()
    db.now = lambda: boundary - 1
    svc.record("1", "r", "chat", "model", 10, 4)
    svc.record("2", "r", "chat", "model", 100, 40)
    svc.record("1", "r", "embedding", "model", 5, 0)
    assert svc.totals("1") == (15, 4)
    assert "chat" in svc.summary("1") and "embedding" in svc.summary("1")
    db.now = lambda: boundary
    assert svc.totals("1") == (0, 0)
    db.db.close()


def test_legacy_usage_after_restart(tmp_path):
    cfg = AppConfig.load("bot/setting.yaml")
    cfg.configure(
        {
            "usage": {"global_limit_usd": 0},
            "prices": {"old": {"temperature": False, "purposes": ["chat"]}},
        }
    )
    assert cfg.allows_model("chat", "old")
    assert not cfg.allows_model("embedding", "old")
    db = Repository(tmp_path, clock=lambda: 100)
    db.ensure("1")
    db.run("""UPDATE guild_settings SET overrides_json='{"usage.guild_limit_usd":0}'""")
    db.run(
        """INSERT INTO token_usage VALUES('1','a','r','chat','old','1970-01',4,3,50,30,'settled','1',100)"""
    )
    db.db.close()
    db = Repository(tmp_path, clock=lambda: 101)
    assert "usage" not in cfg.effective(db, "1")
    svc = Usage(db, cfg)
    svc.record("1", "b", "chat", "old", 2, 1)
    assert svc.totals("1") == (6, 4)
    db.db.close()
