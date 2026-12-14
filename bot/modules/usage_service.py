import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from .options import micros
from .repository import uid


class Usage:
    def __init__(self, repo, config):
        self.db = repo
        self.config = config

    def month(self):
        return datetime.fromtimestamp(self.db.now(), ZoneInfo("Asia/Tokyo")).strftime(
            "%Y-%m"
        )

    def spent(self, g, month=None, include_pending=True):
        return self.db.scalar(
            """SELECT coalesce(sum(case status when 'settled' then actual else reserved end),0)
    FROM token_usage WHERE month=? AND (?='global' OR guild_id=?) AND status!='cancelled' AND (? OR status!='reserved')""",
            month or self.month(),
            g,
            g,
            include_pending,
        )

    def limit(self, g):
        key = "global" if g == "global" else "guild"
        return micros(self.config.effective(self.db, g)["usage"][key + "_limit_usd"])

    def summary(self, g):
        actual = self.db.scalar(
            "SELECT coalesce(sum(actual),0) FROM token_usage WHERE month=? AND guild_id=?",
            self.month(),
            g,
        )
        used = self.spent(g)
        limit = self.limit(g)
        rest = "未設定" if limit is None else f"${(limit - used) / 1e6:.6f}"
        lines = [
            f"{self.month()} JST 実績 ${actual / 1e6:.6f} 未確定 ${(used - actual) / 1e6:.6f} 残額 {rest}（翌月1日更新）"
        ]
        for purpose, n in self.db.rows(
            "select purpose,sum(actual) from token_usage where guild_id=? and month=? group by purpose",
            g,
            self.month(),
        ):
            lines.append(f"{purpose}: ${(n or 0) / 1e6:.6f}")
        return "\n".join(lines)

    def reserve(self, g, r, purpose, model, amount):
        if type(amount) is not int or amount <= 0:
            raise PermissionError("quote")
        call = uid()
        with self.db.tx():
            self.db.ensure(g)
            month = self.month()
            for scope in ("global", g):
                if self.spent(scope, month) + amount > (self.limit(scope) or 0):
                    raise PermissionError("budget")
            self.db.run(
                "INSERT INTO token_usage VALUES(?,?,?,?,?,?,NULL,NULL,?,NULL,'reserved',?,?)",
                g,
                call,
                r,
                purpose,
                model,
                month,
                amount,
                self.config.price_version,
                self.db.now(),
            )
        return call

    def settle(self, call, actual=None, inputs=None, outputs=None):
        with self.db.tx():
            row = self.db.run(
                "UPDATE token_usage SET actual=?,input_tokens=?,output_tokens=?,status=? WHERE call_id=? AND status='reserved' RETURNING guild_id,month,reserved",
                actual,
                inputs,
                outputs,
                "settled" if actual is not None else "unknown",
                call,
            ).fetchone()
            if not row:
                return
            g, month, reserved = row
            if actual and actual > reserved:
                logging.getLogger("bot_for_fmj").warning(
                    "Usage exceeded reservation", extra={"guild_id": g}
                )
            self.record_thresholds(g, month)

    def restore_alerts(self):
        with self.db.tx():
            for g, month in self.db.rows(
                "select distinct guild_id, month from token_usage where status='unknown' and month=?",
                self.month(),
            ):
                self.record_thresholds(g, month)

    def record_thresholds(self, g, month):
        for scope in ("global", g):
            used = self.spent(scope, month, False)
            for threshold in self.config.options["usage"]["thresholds"]:
                if used * 100 >= threshold * (self.limit(scope) or 0):
                    self.db.run(
                        "INSERT OR IGNORE INTO alerts VALUES(?,?,?,NULL)",
                        scope,
                        month,
                        threshold,
                    )

    async def notify(self, bot):
        for g, month, threshold, _ in self.db.rows(
            "select * from alerts where sent_at is null"
        ):
            channel = self.config.effective(self.db, g)["usage"][
                "notification_channel_id"
            ]
            text = f"{month} API予算の{threshold}%に到達しました"
            if channel and g != "global":
                target = bot.get_channel(int(channel))
                if not target or str(target.guild.id) != g:
                    continue
                try:
                    await target.send(text)
                except Exception:
                    logging.getLogger("bot_for_fmj").warning(
                        "Budget notification failed", extra={"guild_id": g}
                    )
                    continue
            else:
                logging.getLogger("bot_for_fmj").warning("%s: %s", g, text)
            self.db.run(
                "update alerts set sent_at=? where scope_key=? and month=? and threshold=?",
                self.db.now(),
                g,
                month,
                threshold,
            )
