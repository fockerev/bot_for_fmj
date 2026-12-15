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


def test_rollback_files(tmp_path):
    old = tmp_path / "old" / "sessions"
    old.mkdir(parents=True)
    (old / "guild_1.json").write_text(
        json.dumps(
            dict(
                guild_id=1,
                messages=[
                    dict(
                        role="user",
                        created_at="2026-12-01T00:00:00+00:00",
                        content=[
                            dict(
                                type="image_url", image_url="data:image/png;base64,eA=="
                            )
                        ],
                    )
                ],
            )
        )
    )
    (old / "guild_2.json").write_text("{")
    db = Repository(tmp_path)
    with pytest.raises(ValueError):
        db.import_legacy(old.parent)
    assert not list(tmp_path.glob("attachments/*/*"))
    db.db.close()


def test_image_rollback_removes_only_new_files(tmp_path):
    db = Repository(tmp_path)
    db.ensure("1", "2")
    db.run("insert into turns values('1','3','2','sent',1,1,1,null)")
    mid = db.message("1", "2", "3", "user", "img", 1, "4")
    db.image("1", mid, b"keep", "image/png", "desc", 1)
    with pytest.raises(RuntimeError):
        with db.tx():
            db.image("1", mid, b"drop", "image/png", "desc", 2)
            raise RuntimeError
    assert [p.read_bytes() for p in (tmp_path / "attachments" / "1").iterdir()] == [
        b"keep"
    ]
    db.db.close()
