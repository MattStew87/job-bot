from types import SimpleNamespace

import pytest
from openai_codex.generated.v2_all import GetAccountRateLimitsResponse

from jobbot import signed_codex as sdk
from jobbot.db import Problem

SCHEMA = {
    "type": "object",
    "properties": {"decision": {"type": "string", "enum": ["yes", "no"]}},
    "required": ["decision"],
    "additionalProperties": False,
}


def usage(primary=20, secondary=30, *, allowed=True, reached=None):
    bucket = {
        "limitId": "codex",
        "primary": {"usedPercent": primary, "resetsAt": 2000000000},
        "secondary": {"usedPercent": secondary, "resetsAt": 2000000001},
        "rateLimitReachedType": reached,
    }
    return GetAccountRateLimitsResponse.model_validate(
        {
            "ordinaryUsageAllowed": allowed,
            "rateLimits": bucket,
            "rateLimitsByLimitId": {"codex": bucket},
        }
    )


@pytest.mark.parametrize(
    "primary,secondary,reset", [(80, 1, 2000000000), (0, 81, 2000000001), (82, 83, 2000000001)]
)
def test_buffer_and_override(primary, secondary, reset):
    data = usage(primary, secondary)
    with pytest.raises(sdk.UsagePause) as caught:
        sdk._check_usage(data, override=False)
    assert caught.value.resets_at == reset
    sdk._check_usage(data, override=True)


@pytest.mark.parametrize(
    "data",
    [
        usage(100, 5),
        usage(1, 100),
        usage(0, 0, allowed=False),
        usage(0, 0, allowed=None),
        usage(2, 3, reached="rate_limit_reached"),
    ],
)
def test_override_cannot_bypass_real_or_unknown_limit(data):
    with pytest.raises(sdk.UsagePause):
        sdk._check_usage(data, override=True)


def test_unknown_window_is_paused_even_with_override():
    data = usage()
    data.rate_limits.secondary = None
    with pytest.raises(sdk.UsagePause):
        sdk._check_usage(data, override=True)


def test_output_strict_schema_and_tool_actions():
    valid = SimpleNamespace(
        status=SimpleNamespace(value="completed"),
        items=[SimpleNamespace(root=SimpleNamespace(type="agentMessage"))],
        final_response='{"decision":"yes"}',
    )
    assert sdk._decision(valid, SCHEMA) == {"decision": "yes"}
    for invalid in [
        '{"decision":"maybe"}',
        '{"decision":"yes","extra":0}',
        "[]",
        "{}",
        '{"decision":"no","decision":"yes"}',
    ]:
        valid.final_response = invalid
        with pytest.raises(Problem):
            sdk._decision(valid, SCHEMA)
    valid.final_response = '{"decision":"yes"}'
    valid.items.append(SimpleNamespace(root=SimpleNamespace(type="commandExecution")))
    with pytest.raises(Problem):
        sdk._decision(valid, SCHEMA)


def test_deny_handler_never_grants_access():
    assert sdk._deny_request("item/commandExecution/requestApproval", None) == {"decision": "decline"}
    assert sdk._deny_request("item/fileChange/requestApproval", None) == {"decision": "decline"}
    assert sdk._deny_request("item/permissions/requestApproval", None)["permissions"] == {}


def test_subscription_requests_never_select_the_api_endpoint(tmp_path):
    config = sdk._new_client(str(tmp_path)).config
    assert not config.env.get("OPENAI_BASE_URL")
    assert not any(value.startswith("openai_base_url=") for value in config.config_overrides)
    assert config.env["OPENAI_API_KEY"] == config.env["CODEX_API_KEY"] == ""


def test_subscription_rejects_inherited_api_override(tmp_path, monkeypatch):
    home = tmp_path / "sdk-home"
    home.mkdir()
    (home / "config.toml").write_text('openai_base_url="https://api.example.test/v1"\n')
    monkeypatch.setenv("CODEX_HOME", str(home))
    with pytest.raises(Problem, match="signed-in"), sdk._isolated_client(str(tmp_path)):
        pytest.fail("An API endpoint overrode subscription routing.")


def test_sdk_thread_is_ephemeral_and_inherited_servers_are_disabled(tmp_path, monkeypatch):
    home = tmp_path / "sdk-home"
    home.mkdir()
    (home / "config.toml").write_text(
        '[mcp_servers."synthetic.fake"]\ncommand="does-not-exist"\n', encoding="utf8"
    )
    cwd = tmp_path / "work"
    cwd.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    with sdk._isolated_client(str(cwd)) as client:
        config = sdk._read_config(client, str(cwd))
        assert not sdk._enabled_servers(config)
        assert sdk._start(client, str(cwd)).id
    assert 'command="does-not-exist"' in (home / "config.toml").read_text(encoding="utf8")


def test_ask_checks_quota_before_start_and_validates_output(monkeypatch):
    from contextlib import contextmanager

    from openai_codex.generated.v2_all import GetAccountResponse

    account = GetAccountResponse.model_validate(
        {
            "account": {"type": "chatgpt", "email": None, "planType": "plus"},
            "requiresOpenaiAuth": True,
        }
    )
    client = SimpleNamespace(account_read=lambda: account, request=lambda *args, **kwargs: usage(100))

    @contextmanager
    def isolated(_cwd):
        yield client

    monkeypatch.setattr(sdk, "_isolated_client", isolated)
    started = []

    def start(_client, _cwd):
        started.append(True)
        return SimpleNamespace(
            run=lambda prompt, output_schema: SimpleNamespace(
                status=SimpleNamespace(value="completed"),
                items=[],
                final_response='{"decision":"yes"}',
            )
        )

    monkeypatch.setattr(sdk, "_start", start)
    with pytest.raises(sdk.UsagePause):
        sdk.ask("Synthetic prompt", SCHEMA, override=True)
    assert not started
    client.request = lambda *args, **kwargs: usage(10)
    assert sdk.ask("Synthetic prompt", SCHEMA) == {"decision": "yes"}
    assert started == [True]
