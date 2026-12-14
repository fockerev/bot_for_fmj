from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import os
from modules.agent_service import FakeAgentService
from modules.config import AppConfig
from modules.conversation_service import ConversationService
from modules.repository import Repository, uid
from modules.memory_service import MemoryService
from modules.usage_service import Usage
from modules.gateway import Gateway


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("--guild-id", type=int, required=True)
    parser.add_argument("--user-id", type=int, default=0)
    parser.add_argument("--text", default="")
    parser.add_argument("--image-url", action="append", default=[])
    parser.add_argument("--show-history", action="store_true")
    parser.add_argument("--reset-history", action="store_true")
    parser.add_argument("--fake-agent", action="store_true")
    return parser


class Offline:
    async def chat(self, g, r, messages, *args):
        result = await FakeAgentService().generate(messages, None)
        return result.text, []

    async def __call__(self, *args):
        raise PermissionError


async def run(args):
    config = AppConfig.load(BASE_DIR / "setting.yaml")
    db = Repository(os.getenv("CLI_DATA_DIR") or BASE_DIR / "cli-data")
    try:
        g, c = str(args.guild_id), "cli"
        db.ensure(g, c, "cli")
        ai = Offline() if args.fake_agent else Gateway(Usage(db, config))
        memory = MemoryService(db, config, ai)
        svc = ConversationService(db, config, memory, ai)
        if args.reset_history:
            memory.reset_history(g, c)
            print("history reset")
        elif args.show_history:
            for row in svc.history(g, c, 100):
                print(row["role"], row["text"])
        elif args.text or args.image_url:

            async def send(answer):
                print(answer)
                return []

            text = " ".join([args.text, *args.image_url]).strip()
            if args.fake_agent:
                # No outbound URL requests in offline mode
                text = text.replace("https://", "offline:").replace(
                    "http://", "offline:"
                )
            await svc.ask(g, c, str(args.user_id), uid(), "CLI", text, send, kind="cli")
        else:
            return 1
        return 0
    except Exception as exc:
        print(type(exc).__name__, file=sys.stderr)
        return 2
    finally:
        db.db.close()


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
