import json
import pytest
from bot.modules.repository import Repository


def test_t01_t03(tmp_path):
    root = tmp_path / "old"
    (root / "sessions").mkdir(parents=True)
    now = "2026-12-01T00:00:00+00:00"
    (root / "guild_configs.json").write_text(
        json.dumps(
            {
                "1": dict(
                    guild_id=1,
                    created_at=now,
                    updated_at=now,
                    custom_system_prompt="fixed",
                )
            }
        )
    )
    p = root / "sessions/guild_1.json"
    p.write_text("{")
    db = Repository(tmp_path)
    with pytest.raises(ValueError):
        db.import_legacy(root)
    assert db.revision("1") is None
    p.write_text(
        json.dumps(
            dict(
                guild_id=1,
                messages=[
                    dict(
                        role=role,
                        created_at=now,
                        content=[dict(type="text", text="hi")],
                    )
                    for role in ["user", "assistant"]
                ],
            )
        )
    )
    db.import_legacy(root)
    db.db.close()
    db = Repository(tmp_path)
    db.import_legacy(root)
    assert (
        db.scalar(
            "select count(*) from messages where channel_id='legacy' and user_id is null"
        )
        == 2
    )
    assert db.scalar("select system_prompt from characters") == "fixed"
    p.write_text("{}")
    with pytest.raises(ValueError):
        db.import_legacy(root)
    assert not db.rows("pragma foreign_key_check")
    db.db.close()
