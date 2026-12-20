from __future__ import annotations

import asyncio
import os
from pathlib import Path

import discord
from discord.ext import commands
from dotenv import load_dotenv
from modules.config import AppConfig
from modules.conversation_service import ConversationService
from modules.gateway import Gateway
from modules.logging_service import setup_logging
from modules.memory_service import MemoryService
from modules.repository import Repository
from modules.usage_service import Usage
from monitor import run_monitor

BASE_DIR = Path(__file__).resolve().parent


class DiscordBot(commands.Bot):
    def __init__(
        self,
        app_config: AppConfig,
        app_logger,
        guild_ids: list[int],
        command_prefix: str,
    ):
        intents = discord.Intents.all()
        super().__init__(
            intents=intents, command_prefix=command_prefix, help_command=None
        )
        self.app_config = app_config
        self.app_logger = app_logger
        self.guild_ids = list(guild_ids)
        self.guild_sync_lock = asyncio.Lock()

        self.version = "2.0.0"
        self.background = []
        self.worker_wakeup = asyncio.Event()
        self.repo = Repository(os.getenv("BOT_DATA_DIR") or BASE_DIR / "data")
        if os.getenv("IMPORT_LEGACY") == "1":
            self.repo.import_legacy("/legacy")
        self.usage = Usage(self.repo, app_config)
        ai = Gateway(self.usage)
        self.memory = MemoryService(self.repo, app_config, ai)
        self.conversation = ConversationService(self.repo, app_config, self.memory, ai)

    def refresh_public(self):
        old = self.memory.public
        self.memory.public = {
            (str(guild.id), str(channel.id))
            for guild in self.guilds
            for channel in guild.text_channels
            if channel.permissions_for(guild.default_role).view_channel
        }

        for g in {g for g, c in old - self.memory.public}:
            self.repo.bump(g)
            self.conversation.reset(g)

    async def on_guild_channel_update(self, *args):
        self.refresh_public()

    async def on_guild_channel_delete(self, *args):
        self.refresh_public()

    async def on_guild_channel_create(self, *args):
        self.refresh_public()

    async def on_guild_role_update(self, *args):
        self.refresh_public()

    async def on_guild_remove(self, *args):
        self.refresh_public()

    async def worker(self):
        await self.wait_until_ready()
        while True:
            self.refresh_public()
            try:
                await self.memory.run_due()
            except Exception:
                self.app_logger.exception("Background job failed")
            try:
                await asyncio.wait_for(self.worker_wakeup.wait(), timeout=60)
            except TimeoutError:
                pass
            self.worker_wakeup.clear()

    async def close(self):
        for task in self.background:
            task.cancel()
        await asyncio.gather(*self.background, return_exceptions=True)
        await super().close()
        self.repo.db.close()

    async def sync_commands(self, guild_id: int):
        guild = discord.Object(id=guild_id)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)

    async def register_guild(self, guild_id: int) -> bool:
        async with self.guild_sync_lock:
            if guild_id in self.guild_ids:
                return False
            await self.sync_commands(guild_id)
            self.repo.run(
                "INSERT OR IGNORE INTO command_guilds(guild_id) VALUES(?)", str(guild_id)
            )
            self.guild_ids.append(guild_id)
            return True

    async def setup_hook(self):
        await self.load_extension("cogs.admin")
        await self.load_extension("cogs.panel")
        await self.load_extension("cogs.chat")
        self.app_logger.info("Loaded cog cogs.chat")
        for guild_id in self.guild_ids:
            await self.sync_commands(guild_id)
        for (saved_id,) in self.repo.rows("SELECT guild_id FROM command_guilds"):
            guild_id = int(saved_id)
            if guild_id in self.guild_ids:
                continue
            try:
                await self.sync_commands(guild_id)
            except discord.HTTPException:
                # A previously added guild may no longer have the bot installed.
                self.app_logger.warning("Guild command sync failed", extra={"guild_id": saved_id})
                continue
            self.guild_ids.append(guild_id)
        self.app_logger.info("Command sync completed")
        self.background = [
            asyncio.create_task(self.worker()),
            asyncio.create_task(run_monitor(self, self.repo, self.app_config)),
        ]

    async def on_ready(self):
        self.refresh_public()
        self.app_logger.info("Logged in as %s", self.user)
        await self.change_presence(activity=discord.Game(f"{self.command_prefix}help"))


def load_environment() -> tuple[str, list[int], str]:
    token = os.getenv("DISCORD_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("DISCORD_BOT_TOKEN is required")
    if not os.getenv("OPENAI_API_KEY", "").strip():
        raise RuntimeError("OPENAI_API_KEY is required")
    guild_id_text = os.getenv("GUILD_ID")
    if not guild_id_text:
        raise RuntimeError("GUILD_ID is required")
    values = [v.strip() for v in guild_id_text.split(",") if v.strip()]
    if not values or any(
        not v.isascii() or not v.isdecimal() or len(v) > 20 or not 0 < int(v) < 2**64
        for v in values
    ):
        raise RuntimeError("GUILD_ID must contain comma-separated Discord server IDs")
    guild_ids = list(dict.fromkeys(map(int, values)))
    return token, guild_ids, os.getenv("BOT_PREFIX") or "/"


def main() -> None:
    load_dotenv(BASE_DIR.parent / ".env", override=False, interpolate=False)
    config = AppConfig.load(BASE_DIR / "setting.yaml")
    if port := os.getenv("MONITOR_PORT"):
        config.options["monitor"]["port"] = int(port)
        config.validate(config.effective(None, None))
    logger = setup_logging(config.logging)
    token, guild_ids, prefix = load_environment()
    bot = DiscordBot(config, logger, guild_ids, prefix)
    bot.run(token)


if __name__ == "__main__":
    main()
