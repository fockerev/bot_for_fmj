#!/usr/bin/env bash
# T01: disposable Compose project. Requires Docker Compose v2 and BuildKit.
set -eu
cd "$(dirname "$0")/../.."
project="fmjtest$(python -c 'import uuid; print(uuid.uuid4().hex)')"
compose() { docker compose -p "$project" -f docker-compose.yaml "$@"; }
cleanup() { compose down -v; }
trap cleanup EXIT
build() {
    local -a args=()
    if [[ -n "${BUILD_CA_FILE:-}" ]]; then
        args+=(--secret "id=pip_ca,src=$BUILD_CA_FILE")
    fi
    docker build --network=host "${args[@]}" -t "$project-bot" -f dockerfile .
}
build
compose run --no-deps --rm -T bot python - <<'PY'
from modules.repository import Repository
from modules.config import AppConfig
from modules.memory_service import MemoryService
db=Repository("data")
db.ensure("1","2")
from modules import channel_rag
db.run("INSERT INTO rag_channels VALUES(?,?)","1","2")
with db.tx():
    channel_rag.store(db,"1","2",123,db.now(),"集合は新宿")
db.run("insert into characters values('1','fixed',0)")
db.run("insert into turns values('1','42','2','sent',?,?,100,'[]')", db.now(),db.now())
mid=db.message("1","2","42","user","question",db.now(),"3")
db.message("1","2","42","assistant","answer",db.now())
db.image("1",mid,b"payload","image/png","description",db.now())
mem=MemoryService(db, AppConfig.load("setting.yaml"),None)
mem.save("1","2","3","memory")
db.run("update background_jobs set status='running'")
assert mem.trigger_extraction("1","2")==2
db.db.close()
PY
compose down
build
compose run --no-deps --rm -T bot python - <<'PY'
import asyncio,hashlib
from modules.repository import Repository
from modules.memory_service import MemoryService
from modules.config import AppConfig
from main import DiscordBot
import logging
db=Repository("data")
from modules import channel_rag
assert channel_rag.search(db,"1",["2"],"3","集合場所",0,set())==[("2",123)]
assert db.scalar("select system_prompt from characters")=="fixed"
assert db.scalar("select count(*) from messages where request_id='42'")==2
path,sha=db.rows("select relative_path,sha256 from attachments")[0]
assert hashlib.sha256((db.root/path).read_bytes()).hexdigest()==sha
assert db.scalar("select count(*) from background_jobs where status='queued'")==2
cfg=AppConfig.load("setting.yaml")
calls=[]
async def ai(g,r,p,t):
    calls.append(p)
    return {"embedding":[1.,0.],"summarization":"summary","memory_extraction":"[]"}[p]
async def check():
    mem=MemoryService(db,cfg,ai)
    await mem.run_due()
    await mem.run_due()
    assert sorted(calls)==["embedding","memory_extraction","summarization"],calls
    assert db.scalar("select sum(processed) from messages")==2
    assert db.scalar("pragma integrity_check")=="ok"
    assert not db.rows("pragma foreign_key_check")
    db.db.close()
    async with DiscordBot(cfg,logging.getLogger(),[],"!") as bot:
        await bot.setup_hook()
        assert len(bot.tree.get_commands())==25 and all(bot.tree.get_command(n) for n in ("image","memory_edit","memory_extract","channel_rag","panel"))
asyncio.run(check())
print("T01 OK")
PY
