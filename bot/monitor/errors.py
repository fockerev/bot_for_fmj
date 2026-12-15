import logging
from collections import defaultdict, deque
from itertools import count
from pathlib import Path

if __package__ == "bot.monitor":
    from bot.modules.error_info import describe_error
else:
    from modules.error_info import describe_error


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
        info = getattr(record, "diagnostic", None) or describe_error(exc)
        item = {
            "scope": "共通" if guild == "common" else "Guild",
            "created_at": record.created,
            "level": record.levelname,
            "module": record.module,
            "type": kind.__name__ if kind else getattr(record, "error_type", None),
            "stack": stack,
            "http_status": info.status,
            "error_code": info.code,
            "cause": info.message,
        }
        self.records[guild].append((next(self.sequence), item))

    def recent(self, g):
        with self.lock:
            rows = [*self.records.get(g, ()), *self.records.get("common", ())]
        return [row for _, row in sorted(rows, reverse=True)[: self.limit]]
