import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.v1.services import managed_llm_service
from core.llm.base.base_llm import resolve_llm_thinking_override
from core.llm.generic_llm import GenericOpenAICompatibleLLM
from core.llm.openai_compatible_url import normalize_models_url


def _model(**overrides):
    base = dict(
        model_id="gpt-5.2",
        name="GPT-5.2",
        provider="OpenAI",
        api_config_id=1,
        max_tokens=128000,
        max_output_tokens=16384,
        supports_thinking=True,
        thinking_effort="high",
        thinking_budget_tokens=None,
        thinking_protocol="auto",
        supports_temperature=True,
        timeout_seconds=180,
        use_max_completion_tokens=False,
        custom_params=None,
        supported_tools=[],
        tags=[],
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _api_config(**overrides):
    base = dict(
        api_key="sk-test-key-123456",
        api_type="openai",
        provider="OpenAI",
        api_url="https://api.openai.com/v1",
        extra_headers=None,
        extra_params=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_thinking_dialects_for_major_providers():
    # OpenAI / reasoning_effort
    p_openai = managed_llm_service.build_thinking_params(
        _model(model_id="gpt-5.2", thinking_effort="high"),
        _api_config(),
    )
    assert p_openai == {"reasoning_effort": "high"}

    p_openai_off = managed_llm_service.build_thinking_params(
        _model(model_id="gpt-5.2", thinking_effort="off"),
        _api_config(),
    )
    assert p_openai_off == {"reasoning_effort": "none"}

    # DeepSeek / thinking.type
    p_ds = managed_llm_service.build_thinking_params(
        _model(model_id="deepseek-v4.1-flash", provider="deepseek", thinking_effort="medium"),
        _api_config(api_type="deepseek", provider="deepseek", api_url="https://api.deepseek.com/v1"),
    )
    assert p_ds == {"thinking": {"type": "enabled"}}

    p_ds_off = managed_llm_service.build_thinking_params(
        _model(model_id="deepseek-v4.1-flash", provider="deepseek", thinking_effort="off"),
        _api_config(api_type="deepseek", provider="deepseek", api_url="https://api.deepseek.com/v1"),
    )
    assert p_ds_off == {"thinking": {"type": "disabled"}}

    # DashScope / Qwen
    p_qwen = managed_llm_service.build_thinking_params(
        _model(model_id="qwen-plus", provider="dashscope", thinking_effort="medium"),
        _api_config(provider="dashscope", api_url="https://dashscope.aliyuncs.com/compatible-mode/v1"),
    )
    assert p_qwen == {"enable_thinking": True, "thinking_budget": 4096}

    # Explicit protocol override (e.g. relay using OpenAI reasoning_effort for deepseek)
    p_override = managed_llm_service.build_thinking_params(
        _model(
            model_id="deepseek-v4.1-flash",
            provider="deepseek",
            thinking_effort="low",
            thinking_protocol="openai_effort",
        ),
        _api_config(provider="deepseek", api_url="https://relay.example.com/v1"),
    )
    assert p_override == {"reasoning_effort": "low"}

    # Anthropic thinking with budget floor
    p_claude = managed_llm_service.build_thinking_params(
        _model(model_id="claude-sonnet-4-6", provider="Anthropic", thinking_effort="minimal"),
        _api_config(provider="Anthropic", api_url="https://relay.example.com/v1"),
    )
    assert p_claude == {"thinking": {"type": "enabled", "budget_tokens": 1024}}


def test_build_llm_wires_thinking_timeout_temperature_and_override(monkeypatch):
    model = _model(
        model_id="gpt-5.2",
        supports_thinking=True,
        thinking_effort="high",
        supports_temperature=False,
        timeout_seconds=180,
    )
    cfg = _api_config()

    async def fake_get_model(_session, _model_id):
        return model

    async def fake_get_config(_session, _config_id):
        return cfg

    monkeypatch.setattr(managed_llm_service, "get_model_by_id", fake_get_model)
    monkeypatch.setattr(managed_llm_service, "get_api_config_by_id", fake_get_config)

    llm, error, _ = asyncio.run(
        managed_llm_service.build_llm_from_managed_model(object(), 1, temperature=0.3)
    )
    assert error is None
    assert isinstance(llm, GenericOpenAICompatibleLLM)
    assert llm.extra_body == {"reasoning_effort": "high"}
    assert llm.send_temperature is False
    assert llm.timeout == 180.0
    assert llm.use_max_completion_tokens is True

    # Per-call thinking override resolver works on the created LLM
    assert resolve_llm_thinking_override(llm, thinking_effort="low") == {"reasoning_effort": "low"}
    assert resolve_llm_thinking_override(llm, thinking_effort="off") == {"reasoning_effort": "none"}


def test_custom_params_thinking_takes_precedence_unless_overridden():
    extra = {"thinking": {"type": "disabled"}}
    injected = managed_llm_service.merge_thinking_into_extra_body(
        extra,
        _model(model_id="deepseek-chat", thinking_effort="high", thinking_protocol="deepseek_thinking"),
        _api_config(provider="deepseek"),
    )
    assert injected == {}
    assert extra == {"thinking": {"type": "disabled"}}

    # Explicit call-site override replaces manual thinking keys
    injected_override = managed_llm_service.merge_thinking_into_extra_body(
        extra,
        _model(model_id="deepseek-chat", thinking_effort="high", thinking_protocol="deepseek_thinking"),
        _api_config(provider="deepseek"),
        effort_override="high",
    )
    assert injected_override == {"thinking": {"type": "enabled"}}
    assert extra == {"thinking": {"type": "enabled"}}


def test_chat_complete_applies_thinking_override_and_omits_temperature(monkeypatch):
    llm = GenericOpenAICompatibleLLM(
        api_key="sk-test",
        model_name="gpt-5.2",
        api_url="https://api.openai.com/v1",
        temperature=0.3,
        send_temperature=False,
        max_tokens=4096,
        use_max_completion_tokens=True,
        extra_body={"reasoning_effort": "high"},
    )
    captured = {}

    def fake_post(self, *, post_url, headers, payload, prompt_for_tracking):
        captured["payload"] = payload
        return MagicMock(content="ok", error=None)

    monkeypatch.setattr(GenericOpenAICompatibleLLM, "_post_chat_completions", fake_post)

    llm.chat_complete(
        [{"role": "user", "content": "hi"}],
        thinking_effort="low",
    )
    assert "temperature" not in captured["payload"]
    assert captured["payload"]["reasoning_effort"] == "low"
    assert captured["payload"]["max_completion_tokens"] == 4096


def test_post_chat_completions_retries_without_temperature_on_400(monkeypatch):
    from core.llm.base import base_llm

    llm = GenericOpenAICompatibleLLM(
        api_key="sk-test",
        model_name="o3",
        api_url="https://api.openai.com/v1",
        temperature=0.3,
        send_temperature=True,
        max_tokens=1024,
        use_max_completion_tokens=True,
        enable_tracking=False,
    )
    seen_payloads = []

    class _FakeResp:
        def __init__(self, status_code, body):
            self.status_code = status_code
            self.headers = {"Content-Type": "application/json"}
            self._body = body
            self.text = str(body)

        def json(self):
            return self._body

    class _FakeSession:
        def post(self, url, headers=None, json=None, timeout=None, proxies=None):
            seen_payloads.append(dict(json))
            if len(seen_payloads) == 1:
                return _FakeResp(400, {"error": {"message": "temperature is not supported for this model"}})
            return _FakeResp(
                200,
                {
                    "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
                },
            )

    monkeypatch.setattr(base_llm, "_get_llm_http_session", lambda: _FakeSession())

    res = llm.chat_complete([{"role": "user", "content": "hi"}])
    assert res.error is None
    assert res.content == "OK"
    assert len(seen_payloads) == 2
    assert "temperature" in seen_payloads[0]
    assert "temperature" not in seen_payloads[1]


def test_normalize_models_url():
    assert normalize_models_url("https://api.openai.com/v1") == "https://api.openai.com/v1/models"
    assert (
        normalize_models_url("https://api.deepseek.com/v1/chat/completions")
        == "https://api.deepseek.com/v1/models"
    )
    assert normalize_models_url("https://www.dmxapi.cn") == "https://www.dmxapi.cn/v1/models"
