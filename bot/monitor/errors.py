import logging
from collections import defaultdict, deque
from itertools import count
from pathlib import Path


class ErrorLog(logging.Handler):
    def __init__(self, limit):
        super().__init__(logging.WARNING)
        self.limit = limit
        self.records = defaultdict(lambda: deque(maxlen=limit))
        self.sequence = count()

    def emit(self, record):
        guild = str(getattr(record, "guild_id", "common"))
        if guild != "common" and not guild.isdecimal():
            return
        kind, exc, tb = record.exc_info or (None, None, None)
        stack = []
        while tb:
            code = tb.tb_frame.f_code
            stack.append(
                {
                    "file": Path(code.co_filename).name,
                    "function": code.co_name,
                    "line": tb.tb_lineno,
                }
            )
            tb = tb.tb_next
        item = {
            "scope": "共通" if guild == "common" else "Guild",
            "created_at": record.created,
            "level": record.levelname,
            "module": record.module,
            "type": kind.__name__ if kind else None,
            "stack": stack,
            "cause": "通信がタイムアウトしました"
            if isinstance(exc, TimeoutError)
            else "詳細不明",
        }
        self.records[guild].append((next(self.sequence), item))

    def recent(self, g):
        with self.lock:
            rows = [*self.records.get(g, ()), *self.records.get("common", ())]
        return [row for _, row in sorted(rows, reverse=True)[: self.limit]]
