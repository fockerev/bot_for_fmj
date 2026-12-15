import json

import pytest

from bot.modules.repository import Repository, uid


class Config:
    batch = 20
    model = "v1"

    def effective(self, repo, g):
        return {
            "memory": {
                "batch_messages": self.batch,
                "idle_seconds": 600,
                "retrieval_limit": 10,
                "image_days": 30,
                "history_days": 90,
            },
            "models": {"embedding": self.model},
        }


@pytest.fixture
def service(tmp_path):
    from bot.modules.memory_service import MemoryService

    clock = [1700000000]
    repo = Repository(tmp_path, lambda: clock[0])

    async def ai(g, r, purpose, text):
        return {
            "summarization": "summary",
            "memory_extraction": "[]",
            "embedding": [1, 0],
            "vision": "photo",
        }[purpose]

    memory = MemoryService(repo, Config(), ai)
    memory.clock = clock
    yield memory
    repo.db.close()


def turn(m, c="2", posts=("55",)):
    r = m.repo
    with r.tx():
        r.ensure("1", c)
        req = uid()
        r.run(
            "INSERT INTO turns VALUES('1',?,?,'sent',?,?,NULL,NULL)",
            req,
            c,
            r.now(),
            r.now(),
        )
        mid = r.message("1", c, req, "user", "tea", r.now(), "3", posts=posts)
        r.message("1", c, req, "assistant", "nice", r.now(), posts=["66"])
        m.schedule("1", c)
    return mid


async def test_T07_scope_and_lost_visibility(service):
    m = service
    m.public.add(("1", "4"))
    m.save("1", "2", "3", "tea secret")
    m.save("1", "4", "3", "tea public", shared=True)
    await m.run_due()
    assert await m.search("1", "5", "3", "tea") == ["tea public"]
    assert await m.search("9", "5", "3", "tea") == []
    m.public.clear()
    assert await m.search("1", "2", "4", "tea") == []
    assert await m.search("1", "2", "3", "tea") == ["tea secret"]
    with pytest.raises(PermissionError):
        m.save("1", "2", "3", "private", shared=True)


async def test_T08_fusion_and_fallback(service):
    m = service
    for t in ("abcd", "abc", "else", "wrong"):
        m.save("1", "2", "3", t)

    async def embed(g, r, p, text):
        return {
            "abcd": [0, 0],
            "abc": [1, 0],
            "else": [1, 1],
            "wrong": [1, 2, 3],
            "ＡＢＣＤ": [1, 0],
        }[text]

    m.ai = embed
    await m.run_due()
    assert await m.search("1", "2", "3", "ＡＢＣＤ") == ["abc", "abcd", "else"]
    assert await m.search("1", "2", "3", "abcd *") == ["abcd", "abc"]
    m.config.model = "v2"
    assert await m.search("1", "2", "3", "ＡＢＣＤ") == ["abcd", "abc"]
    await m.run_due()
    assert await m.search("1", "2", "3", "ＡＢＣＤ") == ["abc", "abcd", "else"]


@pytest.mark.parametrize("pairs,wait", [(9, 600), (10, 0)])
async def test_T09_batch_restart(service, pairs, wait):
    m = service
    for _ in range(pairs):
        turn(m)
    if wait:
        m.clock[0] += 599
        await m.run_due()
        assert not m.repo.scalar("SELECT count(*) FROM summaries")
        m.clock[0] += 1
    m.repo.run("UPDATE background_jobs SET status='running'")
    root = m.repo.root
    m.repo.db.close()
    r = Repository(root, lambda: m.clock[0])
    try:
        restored = type(m)(r, m.config, m.ai)
        await restored.run_due()
        await restored.run_due()
        assert r.scalar("SELECT sum(processed) FROM messages") == pairs * 2
        assert r.scalar("SELECT count(*) FROM summaries") == 1
    finally:
        r.db.close()


async def test_T10_forget_during_extraction(service):
    m = service
    m.config.batch = 2
    mid = turn(m)
    key = m.save("1", "2", "3", "tea", [mid])
    assert await m.search("1", "2", "3", "te") == ["tea"]
    ai = m.ai

    async def forget(g, r, p, t):
        if p == "memory_extraction":
            m.forget("1", [key])
            return json.dumps(
                [
                    {
                        "source_ids": [mid],
                        "text": "tea",
                        "category": "fact",
                        "expires_at": None,
                    }
                ]
            )
        return await ai(g, r, p, t)

    m.ai = forget
    await m.run_due()
    await m.run_due()
    for table in ("memories", "messages", "summaries", "memory_fts", "embeddings"):
        assert not m.repo.scalar(f"SELECT count(*) FROM {table}")
    assert m.repo.scalar("SELECT count(*) FROM excluded_posts") == 2


async def test_T16_retention(service):
    m = service
    r = m.repo
    r.image("1", turn(m), b"x", "image/png", "test", r.now())
    path = r.root / r.scalar("SELECT relative_path FROM attachments")
    m.clock[0] += 30 * 86400 - 1
    m.cleanup()
    assert path.exists()
    m.clock[0] += 1
    m.cleanup()
    assert not path.exists()
    assert r.scalar("SELECT description FROM attachments") == "test"
    m.clock[0] += 60 * 86400 - 1
    m.cleanup()
    assert r.scalar("SELECT count(*) FROM messages") == 2
    m.clock[0] += 1
    m.cleanup()
    assert r.scalar("SELECT count(*) FROM messages") == 2
    await m.run_due()
    m.cleanup()
    assert r.scalar("SELECT count(*) FROM messages") == 0
    assert r.scalar("SELECT text FROM summaries") == "summary"


async def test_T17_reset_only_one_channel(service):
    m = service
    key = m.save("1", "2", "3", "tea", [turn(m)])
    turn(m, "4", posts=["99"])
    m.reset_history("1", "2")
    assert (
        m.repo.scalar("SELECT reset_before FROM channels WHERE channel_id='2'")
        == m.repo.now()
    )
    assert [r[0] for r in m.repo.rows("SELECT channel_id FROM messages")] == ["4", "4"]
    assert await m.search("1", "2", "3", "tea") == ["tea"]
    m.forget("1", [key])
    assert (
        m.repo.scalar("SELECT count(*) FROM excluded_posts WHERE discord_id='55'") == 1
    )


async def test_T09_retry_and_source_validation(service):
    m = service
    m.config.batch = 2
    mid = turn(m)

    async def denial(*args):
        raise PermissionError()

    m.ai = denial
    await m.run_due()
    assert m.repo.scalar("SELECT attempts FROM background_jobs") == 1

    async def extract(g, r, p, t):
        if p == "summarization":
            return "summary"
        return json.dumps(
            [
                {
                    "source_ids": [i],
                    "category": "fact",
                    "text": text,
                    "expires_at": None,
                }
                for i, text in [(mid, "tea"), ("bad", "coffee")]
            ]
        )

    m.ai = extract
    m.repo.bump("1")
    await m.run_due()
    assert [r[0] for r in m.repo.rows("SELECT text FROM memories")] == ["tea"]
    key = m.save("1", "2", "3", " TEA ")
    m.correct("1", "2", "3", key, "coffee")
    assert m.repo.scalar("SELECT version FROM memories") == 2
    assert await m.search("1", "2", "3", "tea") == []


async def test_T09_retry_deadlines_and_terminal_failure(service):
    m = service
    m.config.batch = 2
    turn(m)

    async def fail(*args):
        raise OSError

    m.ai = fail
    for attempts, delay in enumerate((60, 300, 1800), 1):
        await m.run_due()
        assert m.repo.scalar("SELECT attempts FROM background_jobs") == attempts
        m.clock[0] += delay - 1
        await m.run_due()
        assert m.repo.scalar("SELECT attempts FROM background_jobs") == attempts
        m.clock[0] += 1
    await m.run_due()
    assert m.repo.scalar("SELECT status FROM background_jobs") == "failed"
    assert not m.repo.scalar("SELECT sum(processed) FROM messages")


async def test_T16_missing_description_retries_before_expiry(service):
    m = service
    r = m.repo
    r.image("1", turn(m), b"x", "image/png", None, r.now())
    await m.run_due()
    assert r.scalar("SELECT description FROM attachments") == "photo"


async def test_T10_reject_stale_embedding_after_correction(service):
    m = service
    k = m.save("1", "2", "3", "tea")

    async def change(g, r, p, text):
        if text == "tea":
            m.correct(g, "2", "3", k, "coffee")
            return [1, 0]
        return [0, 1]

    m.ai = change
    await m.run_due()
    assert m.repo.scalar("SELECT version FROM embeddings") == 2
    assert m.repo.scalar("SELECT hex(vector) FROM embeddings") == "000000000000803F"


async def test_T07_private_vectors_never_trigger_embedding_in_other_channel(service):
    m = service
    m.save("1", "2", "3", "secret")
    await m.run_due()
    calls = []

    async def model(*args):
        calls.append(args)
        return [1, 0]

    m.ai = model
    assert await m.search("1", "4", "3", "secret") == []
    assert not calls


async def test_T08_invalid_embedding_response_falls_back(service):
    m = service
    m.save("1", "2", "3", "tea")
    await m.run_due()

    async def model(*args):
        return [[1, 0]]

    m.ai = model
    assert await m.search("1", "2", "3", "tea") == ["tea"]


async def test_legacy_quarantine_including_attachments(service):
    db = service.repo
    turn(service, "legacy")
    mid = db.scalar("select id from messages limit 1")
    db.image("1", mid, b"x", "image/png", None, db.now())
    service.clock[0] += 100 * 86400
    await service.run_due()
    assert db.scalar("select count(*) from background_jobs") == 0
    assert db.scalar("select relative_path from attachments")
    assert not db.scalar("select count(*) from summaries")


async def test_conflicting_auto_memory_prompts_for_correction(service):
    mid = turn(service)
    key = service.save("1", "2", "3", "coffee")
    service.clock[0] += 601

    async def ai(g, r, p, t):
        if p == "embedding":
            return [1, 2]
        if p == "summarization":
            return "drinks"
        return json.dumps(
            [dict(category="fact", source_ids=[mid], text="tea", conflict_id=key)]
        )

    service.ai = ai
    await service.run_due()
    assert service.repo.scalar("select count(*) from memories") == 1
    assert service.repo.scalar("select conflict_id from memory_conflicts") == key
    service.correct("1", "2", "3", key, "tea")
    assert not service.repo.scalar("select count(*) from memory_conflicts")


async def test_failed_turn_expires_without_summarizing_or_retrying_image(service):
    db = service.repo
    mid = turn(service)
    db.run("UPDATE turns SET status='failed'")
    db.image("1", mid, b"x", "image/png", None, db.now())
    db.run(
        "INSERT INTO turns VALUES('1','missing','2','failed',?,NULL,NULL,NULL)",
        db.now(),
    )
    service.clock[0] += 600
    await service.run_due()
    assert not db.scalar("select count(*) from background_jobs where kind='vision'")
    service.clock[0] += 90 * 86400
    service.cleanup()
    assert db.scalar("select count(*) from turns") == 0
    assert not db.scalar("select count(*) from summaries")


@pytest.mark.parametrize("reset", [True, False])
async def test_failed_batch_does_not_block_new_turns(service, reset):
    m = service
    m.config.batch = 2
    turn(m)
    original = m.ai

    async def fail(*args):
        raise OSError

    m.ai = fail
    for delay in (0, 60, 300, 1800):
        m.clock[0] += delay
        await m.run_due()
    m.ai = original
    newer = turn(m, posts=("77",))
    await m.run_due()
    assert m.repo.scalar("select sum(processed) from messages") == 2
    m.clock[0] += 86399
    await m.run_due()
    assert m.repo.scalar("select count(*) from summaries") == 1
    if reset:
        m.reset_history("1", "2")
    m.clock[0] += 1
    await m.run_due()
    await m.run_due()
    assert m.repo.scalar("select count(*) from summaries") == (0 if reset else 2)
    assert m.repo.scalar("select count(*) from messages where processed=0") == 0
    if not reset:
        sources = m.repo.scalar(
            "select source_ids_json from summaries order by created_at desc limit 1"
        )
        assert newer in json.loads(sources)


async def test_manual_extraction_is_scoped_and_survives_new_turns(service):
    m = service
    mid = turn(m)
    turn(m, c="4")
    original = m.ai

    async def extract(g, r, purpose, text):
        if purpose == "memory_extraction":
            return json.dumps([{"source_ids": [mid], "category": "preference", "text": "tea"}])
        return await original(g, r, purpose, text)

    m.ai = extract
    assert m.trigger_extraction("9", "2") == 0
    assert m.trigger_extraction("1", "2") == 2
    assert m.trigger_extraction("1", "2") == 0
    newer = turn(m)
    await m.run_due()
    assert m.repo.scalar("SELECT count(*) FROM summaries") == 1
    assert m.repo.scalar("SELECT sum(processed) FROM messages") == 2
    assert m.repo.scalar("SELECT processed FROM messages WHERE id=?", newer) == 0
    assert m.repo.scalar("SELECT text FROM memories WHERE subject_id='3' AND channel_id='2'") == "tea"


async def test_manual_extraction_drains_partial_batch_and_preserves_pairs(service):
    m = service
    m.config.batch = 3
    for _ in range(5):
        turn(m)
    assert m.trigger_extraction("1", "2") == 10
    await m.run_due()
    assert m.repo.scalar("SELECT sum(processed) FROM messages") == 10
    assert m.repo.scalar("SELECT count(*) FROM summaries") == 3
    assert m.trigger_extraction("1", "2") == 0


async def test_manual_extraction_respects_retry_delay(service):
    m = service
    turn(m)

    async def fail(*args):
        raise OSError

    m.ai = fail
    assert m.trigger_extraction("1", "2") == 2
    await m.run_due()
    assert m.trigger_extraction("1", "2") == 0
    assert m.repo.scalar("SELECT due_at FROM background_jobs") == m.repo.now() + 60
