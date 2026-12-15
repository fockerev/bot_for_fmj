from datetime import datetime
from zoneinfo import ZoneInfo

from .repository import uid


class Usage:
    def __init__(self, repo, config):
        self.db = repo
        self.config = config

    @staticmethod
    def month(timestamp):
        return datetime.fromtimestamp(timestamp, ZoneInfo("Asia/Tokyo")).strftime(
            "%Y-%m"
        )

    def record(self, g, request_id, purpose, model, inputs, outputs):
        now = self.db.now()
        with self.db.tx():
            self.db.ensure(g)
            self.db.run(
                """INSERT INTO token_usage
                (guild_id,call_id,request_id,purpose,model,month,input_tokens,output_tokens,status,created_at)
                VALUES(?,?,?,?,?,?,?,?,'settled',?)""",
                g,
                uid(),
                request_id,
                purpose,
                model,
                self.month(now),
                inputs,
                outputs,
                now,
            )

    def breakdown(self, g, month):
        return self.db.rows(
            """SELECT purpose,sum(input_tokens),sum(output_tokens)
            FROM token_usage WHERE guild_id=? AND month=? AND status='settled'
            GROUP BY purpose ORDER BY purpose""",
            g,
            month,
        )

    def totals(self, g):
        rows = self.breakdown(g, self.month(self.db.now()))
        return sum(i for _, i, _ in rows), sum(o for _, _, o in rows)

    def summary(self, g):
        month = self.month(self.db.now())
        rows = self.breakdown(g, month)
        inputs = sum(i for _, i, _ in rows)
        outputs = sum(o for _, _, o in rows)
        return "\n".join(
            [
                f"{month}（JST）合計 {inputs + outputs:,} トークン（入力 {inputs:,} / 出力 {outputs:,}）",
                *(f"{p}　入力 {i:,} / 出力 {o:,}" for p, i, o in rows),
            ]
        )
