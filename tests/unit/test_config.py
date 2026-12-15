from pathlib import Path

import pytest

from bot.modules.config import AppConfig


def test_loads_legacy_gpt_fallback(tmp_path: Path):
    path = tmp_path / "setting.yaml"
    path.write_text(
        """
gpt:
  ai_provider: openai
  openai_model: gpt-test
  max_token: 123
  temperature: 0.5
  image_resolution: 1
bot:
  history_size: 4
  default_system_promt: legacy prompt
""",
        encoding="utf-8",
    )

    config = AppConfig.load(path)

    assert config.agent.model == "gpt-test"
    assert config.agent.max_tokens == 123
    assert config.agent.image_detail == "high"
    assert config.bot.default_system_prompt == "legacy prompt"
    assert config.bot.save_failed_user_message is True


def test_loads_x_mcp_defaults(tmp_path: Path):
    path = tmp_path / "setting.yaml"
    path.write_text(
        """
agent:
  provider: openai
  model: gpt-test
  max_tokens: 100
  temperature: 0.1
  image_detail: low
bot:
  history_size: 4
  save_failed_user_message: true
  default_system_prompt: system
""",
        encoding="utf-8",
    )

    config = AppConfig.load(path)

    assert config.mcp.enabled is False
    assert len(config.mcp.servers) == 1
    server = config.mcp.servers[0]
    assert server.name == "xapi"
    assert server.transport == "stdio"
    assert server.command == "npx"
    assert server.args == ["-y", "@xdevplatform/xurl", "mcp", "https://api.x.com/mcp"]
    assert server.request_timeout == 300
    assert server.headers == {}
    assert config.mcp.search_result_limit == 20


def test_loads_x_mcp_env_mapping(tmp_path: Path):
    path = tmp_path / "setting.yaml"
    path.write_text(
        """
agent:
  provider: openai
  model: gpt-test
  max_tokens: 100
  temperature: 0.1
  image_detail: low
bot:
  history_size: 4
  save_failed_user_message: true
  default_system_prompt: system
mcp:
  enabled: true
  search_result_limit: 30
  servers:
    - name: xapi
      transport: http
      url: https://api.x.com/mcp
      headers:
        Authorization: X_BEARER_TOKEN
    - name: filesystem
      transport: stdio
      command: npx
      args: ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]
""",
        encoding="utf-8",
    )

    config = AppConfig.load(path)

    assert config.mcp.enabled is True
    assert config.mcp.search_result_limit == 30
    assert len(config.mcp.servers) == 2
    assert config.mcp.servers[0].headers == {"Authorization": "X_BEARER_TOKEN"}
    assert config.mcp.servers[1].name == "filesystem"
    assert config.mcp.servers[1].args == [
        "-y",
        "@modelcontextprotocol/server-filesystem",
        "/tmp",
    ]


def test_loads_legacy_single_mcp_server_shape(tmp_path: Path):
    path = tmp_path / "setting.yaml"
    path.write_text(
        """
agent:
  provider: openai
  model: gpt-test
  max_tokens: 100
  temperature: 0.1
  image_detail: low
bot:
  history_size: 4
  save_failed_user_message: true
  default_system_prompt: system
mcp:
  enabled: true
  transport: http
  url: https://api.x.com/mcp
  headers:
    Authorization: X_BEARER_TOKEN
""",
        encoding="utf-8",
    )

    config = AppConfig.load(path)

    assert len(config.mcp.servers) == 1
    assert config.mcp.servers[0].transport == "http"
    assert config.mcp.servers[0].headers == {"Authorization": "X_BEARER_TOKEN"}


def test_distributed_defaults():
    cfg = AppConfig.load("bot/setting.yaml")
    opts = cfg.effective(None, None)
    assert opts["models"]["chat"] == "gpt-6.2-sol"
    assert cfg.agent.max_tokens == 4096
    assert cfg.allows_model("chat", "gpt-5.4-mini")
    assert opts["models"]["embedding"] == "text-embedding-3-small"
    assert cfg.agent.image_detail == "auto"
    assert not cfg.mcp.enabled and not opts["monitor"]["enabled"]
    assert opts["conversation"]["short_term_limit"] == 16
    assert cfg.allows_model("chat", "gpt-4.1")
    assert cfg.mcp.servers[0].request_timeout == 30


@pytest.mark.parametrize(
    "setting",
    [
        'mcp: {enabled: "false"}',
        'bot: {default_system_prompt: test, save_failed_user_message: "false"}',
        "agent: {model: test, max_tokens: 0}",
        "output_limits: {embedding: 1}",
        "output_limits: {vision: 0}",
        "output_limits: {chat: true}",
        "output_limits: {typo: 500}",
        "agent: {model: test, image_detail: typo}",
        "agent: {model: test, temperature: 3}",
    ],
)
def test_invalid_settings_fail_early(tmp_path, setting):
    import yaml

    from bot.modules.config import ConfigError

    path = tmp_path / "setting.yaml"
    data = {"agent": {"model": "test"}, "bot": {"default_system_prompt": "test"}}
    data.update(yaml.safe_load(setting))
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ConfigError):
        AppConfig.load(path)


def test_output_limits_inheritance(tmp_path):
    path = tmp_path / "setting.yaml"
    path.write_text(
        "agent: {model: test, max_tokens: 875}\nbot: {default_system_prompt: test}\noutput_limits: {vision: 999}"
    )
    cfg = AppConfig.load(path)
    assert cfg.output_limit("vision") == 999
    assert cfg.output_limit("summarization") == 875
    assert cfg.output_limit("chat") == 875
