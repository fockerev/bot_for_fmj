import json
from copy import deepcopy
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


class Options:
    def configure(self, data):
        self.options = deepcopy(DEFAULTS)
        self.explicit = set()
        limits = data.get("output_limits", {})
        if not isinstance(limits, dict):
            raise ValueError("output_limits")
        for purpose, limit in limits.items():
            if (
                purpose not in DEFAULTS["models"]
                or purpose == "embedding"
                or type(limit) is not int
                or limit < 1
            ):
                raise ValueError(f"output_limits.{purpose}")
        self.output_limits = limits.copy()
        self.model_options = data.get("model_options", data.get("prices", {}))
        if not isinstance(self.model_options, dict):
            raise ValueError("model_options")
        for model, settings in self.model_options.items():
            if (
                not isinstance(model, str)
                or not model.strip()
                or not isinstance(settings, dict)
                or (
                    "purposes" in settings
                    and (
                        not isinstance(settings["purposes"], list)
                        or not settings["purposes"]
                        or any(
                            p not in DEFAULTS["models"] and p != "image_generation"
                            for p in settings["purposes"]
                        )
                    )
                )
                or type(settings.get("temperature", True)) is not bool
                or type(settings.get("max_input", 128000)) is not int
                or settings.get("max_input", 128000) <= 0
            ):
                raise ValueError("model_options")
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

    def supports(self, purpose, model):
        purposes = self.model_options.get(model, {}).get("purposes")
        if purposes is not None:
            return purpose in purposes
        if purpose == "image_generation":
            return model == self.agent.image_model
        if purpose == "embedding":
            return (
                model == self.options["models"]["embedding"]
                or model not in self.model_options
            )
        return purpose in DEFAULTS["models"]

    def allows_model(self, purpose, model):
        settings = self.model_options.get(model)
        if settings is None and purpose != "image_generation":
            return model == self.effective(None, None)["models"][purpose]
        return self.supports(purpose, model)

    def effective(self, repo, g):
        opt = deepcopy(self.options or DEFAULTS)
        opt.update(
            system_prompt=self.bot.default_system_prompt,
            roles=[],
            output_limits={
                p: self.output_limit(p) for p in opt["models"] if p != "embedding"
            },
            agent={
                "temperature": self.agent.temperature,
                "image_model": self.agent.image_model,
            },
            x_mcp=self.mcp.enabled and any(s.name == "xapi" for s in self.mcp.servers),
        )
        if repo:
            row = repo.run(
                "SELECT overrides_json,role_ids_json FROM guild_settings WHERE guild_id=?",
                g,
            ).fetchone()
            if row:
                for key, value in json.loads(row[0]).items():
                    if key.startswith("usage."):
                        continue
                    if key.startswith("models.") and not self.supports(
                        key.split(".", 1)[1], value
                    ):
                        continue
                    if key == "agent.image_model" and not self.supports(
                        "image_generation", value
                    ):
                        continue
                    if key == "x_mcp" and not opt["x_mcp"]:
                        continue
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
                if not self.supports(key, models[key]):
                    models[key] = self.options["models"]["chat"] or self.agent.model
                    if not self.supports(key, models[key]):
                        models[key] = self.agent.model
        return opt

    def save_guild(self, repo, g, overrides, *, roles=None, character=None):
        """Commit validated overrides and invalidate in-flight work atomically."""
        with repo.tx():
            repo.ensure(g)
            if character is not None:
                if character:
                    repo.run(
                        "INSERT OR REPLACE INTO characters VALUES(?,?,?)",
                        g,
                        character,
                        repo.now(),
                    )
                else:
                    repo.run("DELETE FROM characters WHERE guild_id=?", g)
            repo.run(
                """UPDATE guild_settings SET overrides_json=?,
                role_ids_json=coalesce(?,role_ids_json),updated_at=? WHERE guild_id=?""",
                json.dumps(overrides),
                json.dumps(sorted(roles)) if roles is not None else None,
                repo.now(),
                g,
            )
            effective = self.effective(repo, g)
            self.validate(effective)
            if "output_limits.chat" in overrides:
                model = effective["models"]["chat"]
                budget = self.model_options.get(model, {}).get("max_input", 128000)
                if effective["output_limits"]["chat"] + 1500 >= budget:
                    raise ValueError("output_limits.chat")
            repo.bump(g)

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
            if (
                not isinstance(model, str)
                or not model.strip()
                or not self.supports(key, model)
            ):
                raise ValueError(key)
