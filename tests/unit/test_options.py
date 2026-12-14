import json

import pytest

from bot.modules.config import AppConfig
from bot.modules.repository import Repository


def test_t11_t12(tmp_path):
    cfg = AppConfig.load("bot/setting.yaml")
    repo = Repository(tmp_path)
    repo.ensure("1")
    repo.run("insert into characters values('1','fixed',0)")
    repo.run(
        "update guild_settings set overrides_json=?",
        json.dumps({"models.chat": "other"}),
    )
    assert hasattr(cfg, "effective")
    opts = cfg.effective(repo, "1")
    assert opts["system_prompt"] == "fixed" and opts["models"]["vision"] == "other"
    assert opts["conversation"]["short_term_limit"] == 16
    with pytest.raises(ValueError):
        cfg.validate(opts)
    opts["models"] = cfg.effective(repo, "2")["models"]
    opts["memory"]["image_days"] = 100
    with pytest.raises(ValueError):
        cfg.validate(opts)
    repo.db.close()


def test_reject_empty_mapping_for_boolean(tmp_path):
    cfg = AppConfig.load("bot/setting.yaml")
    opts = cfg.effective(None, None)
    opts["conversation"]["continuation"]["enabled"] = {}
    with pytest.raises(ValueError):
        cfg.validate(opts)
