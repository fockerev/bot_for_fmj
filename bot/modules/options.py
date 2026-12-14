import json
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import yaml

DEFAULTS = yaml.safe_load(Path(__file__).with_name("defaults.yaml").read_text())


def items(obj, prefix=""):
    for key, value in obj.items():
        path = prefix + key
        if isinstance(value, dict) and value:
            yield from items(value, path + ".")
        else:
            yield path, value


def assign(obj, path, value):
    *parents, key = path.split(".")
    for p in parents:
        obj = obj[p]
    if key not in obj:
        raise ValueError(path)
    obj[key] = value


def micros(x):
    if x is None:
        return None
    if type(x) not in (int, float):
        raise ValueError("budget")
    n = Decimal(str(x)) * 1000000
    if not n.is_finite() or n < 0 or n != int(n) or n > 10**15:
        raise ValueError("budget")
    return int(n)


def validate_prices(prices):
    if not isinstance(prices, dict):
        raise ValueError("prices")
    for model, rate in prices.items():
        if (
            not isinstance(model, str)
            or not model.strip()
            or not isinstance(rate, dict)
        ):
            raise ValueError("prices.model")
        purposes = rate.get("purposes")
        if (
            not isinstance(purposes, list)
            or not purposes
            or any(p not in DEFAULTS["models"] for p in purposes)
        ):
            raise ValueError(f"prices.{model}.purposes")
        required = ["input", "output", "max_input"]
        if "web_search" in purposes:
            required.append("search")
        for field in required:
            if type(rate.get(field)) is not int or rate[field] < 0:
                raise ValueError(f"prices.{model}.{field}")
        if rate["max_input"] == 0 or type(rate.get("temperature", True)) is not bool:
            raise ValueError(f"prices.{model}")


class Options:
    def configure(self, data):
        self.options = deepcopy(DEFAULTS)
        self.explicit = set()
        self.prices = data.get("prices", {})
        validate_prices(self.prices)
        self.price_version = str(data.get("price_version", "local"))
        for section in DEFAULTS:
            if not isinstance(data.get(section, {}), dict):
                raise ValueError(section)
            for path, value in items(data.get(section, {}), section + "."):
                assign(self.options, path, value)
                self.explicit.add(path)
        key = "conversation.short_term_limit"
        if key not in self.explicit and "history_size" in data.get("bot", {}):
            assign(self.options, key, self.bot.history_size)
            self.explicit.add(key)
        self.validate(self.effective(None, None))
        return self

    def effective(self, repo, g):
        opt = deepcopy(self.options or DEFAULTS)
        opt.update(system_prompt=self.bot.default_system_prompt, roles=[])
        if repo:
            row = repo.run(
                "SELECT overrides_json,role_ids_json FROM guild_settings WHERE guild_id=?",
                g,
            ).fetchone()
            if row:
                for key, value in json.loads(row[0]).items():
                    assign(opt, key, value)
                opt["roles"] = json.loads(row[1])
            opt["system_prompt"] = (
                repo.scalar("select system_prompt from characters where guild_id=?", g)
                or self.bot.default_system_prompt
            )
        models = opt["models"]
        if models["chat"] is None:
            models["chat"] = self.agent.model
        for key in models:
            if models[key] is None and key != "embedding":
                models[key] = models["chat"]
        return opt

    def validate(self, opt):
        default = dict(items(DEFAULTS))
        if default.keys() - dict(items(opt)).keys():
            raise ValueError("Missing option")
        for key, val in items(opt):
            expected = default.get(key)
            if type(expected) in (int, bool) and type(val) is not type(expected):
                raise ValueError(key)
            if type(expected) is int and val < (
                0 if key == "conversation.channel_history_limit" else 1
            ):
                raise ValueError(key)
        if (
            opt["conversation"]["channel_history_limit"] > 100
            or opt["memory"]["image_days"] > opt["memory"]["history_days"]
        ):
            raise ValueError("range")
        mon = opt["monitor"]
        if (
            mon["default_theme"] not in ("system", "light", "dark")
            or not 1024 <= mon["port"] <= 65535
            or not 5 <= mon["refresh_interval_seconds"] <= 3600
            or max(mon["history_limit"], mon["error_limit"]) > 100
        ):
            raise ValueError("monitor")
        for key, model in opt["models"].items():
            if not isinstance(model, str) or not model.strip():
                raise ValueError(key)
            if self.prices:
                if key not in self.prices.get(model, {}).get("purposes", []):
                    raise ValueError(key)
            elif model not in (self.agent.model, DEFAULTS["models"]["embedding"]):
                raise ValueError(key)
        for scope in ["guild", "global"]:
            micros(opt["usage"][scope + "_limit_usd"])
        usage = opt["usage"]
        thresholds = usage["thresholds"]
        if (
            not isinstance(thresholds, list)
            or not thresholds
            or not all(type(x) is int and 0 < x <= 100 for x in thresholds)
            or sorted(set(thresholds)) != thresholds
        ):
            raise ValueError("usage.thresholds")
        channel = usage["notification_channel_id"]
        if channel is not None and (
            not str(channel).isascii()
            or not str(channel).isdecimal()
            or not 0 < int(channel) < 2**64
        ):
            raise ValueError("usage.notification_channel_id")
        if usage["timezone"] != "Asia/Tokyo":
            raise ValueError("usage.timezone")
