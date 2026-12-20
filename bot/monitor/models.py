"""Intersect configured model choices with the bot project's model IDs."""

import asyncio
import os
from time import monotonic

from openai import AsyncOpenAI, OpenAIError


async def fetch_models(key):
    async with AsyncOpenAI(api_key=key, max_retries=0, timeout=3) as client:
        return {model.id async for model in client.models.list()}


class ModelCatalog:
    def __init__(self):
        self.ids = None
        self.expires = 0
        self.lock = asyncio.Lock()

    async def available(self):
        key = os.getenv("OPENAI_API_KEY")
        if not key:
            return None
        async with self.lock:
            if monotonic() >= self.expires:
                try:
                    self.ids = await asyncio.wait_for(fetch_models(key), timeout=3)
                except (OpenAIError, TimeoutError):
                    self.ids = None
                self.expires = monotonic() + (600 if self.ids is not None else 60)
            return self.ids
