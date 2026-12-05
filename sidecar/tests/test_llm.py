from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import httpx
import openai
import pytest

SIDECAR_DIR = Path(__file__).resolve().parent.parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

import llm  # noqa: E402

pytestmark = pytest.mark.unit


def settings(**overrides) -> llm.LlmSettings:
    raw = {
        "provider": "openai",
        "base_url": "",
        "api_key": "sk-test",
        "live_model": "gpt-4.1-mini",
        "summary_model": "gpt-4.1-mini",
    }
    raw.update(overrides)
    return llm.parse_settings(raw)


def test_parse_settings_resolves_the_provider_default_address() -> None:
    s = settings(provider="groq")
    assert s.base_url == "https://api.groq.com/openai/v1"


def test_parse_settings_keeps_a_user_address_for_local_servers() -> None:
    s = settings(provider="ollama", base_url="http://192.168.1.20:11434/v1/", api_key="")
    assert s.base_url == "http://192.168.1.20:11434/v1"


def test_parse_settings_rejects_unknown_provider() -> None:
    with pytest.raises(llm.LlmError) as e:
        settings(provider="skynet")
    assert e.value.code == "bad_settings"


def test_custom_provider_requires_an_http_address() -> None:
    with pytest.raises(llm.LlmError) as e:
        settings(provider="custom", base_url="ftp://example.com")
    assert e.value.code == "bad_settings"


def test_cloud_provider_requires_a_key() -> None:
    with pytest.raises(llm.LlmError) as e:
        settings(provider="anthropic", api_key="  ")
    assert e.value.code == "auth"


def test_local_provider_works_without_a_key() -> None:
    assert settings(provider="lmstudio", api_key="").api_key == ""


def test_summary_model_falls_back_to_the_live_model() -> None:
    assert settings(summary_model="").summary_model == "gpt-4.1-mini"


def _transport(routes: dict[str, httpx.Response], seen: list[httpx.Request]):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        for prefix, response in routes.items():
            if str(request.url).startswith(prefix):
                return response
        return httpx.Response(404)
    return httpx.MockTransport(handler)


async def test_openai_listing_drops_non_chat_models_and_recommends(monkeypatch) -> None:
    seen: list[httpx.Request] = []
    body = {"data": [
        {"id": "gpt-4.1-mini", "created": 100},
        {"id": "gpt-5.4-nano", "created": 300},
        {"id": "text-embedding-3-small", "created": 200},
        {"id": "whisper-1", "created": 50},
        {"id": "gpt-5.5-pro", "created": 400},
        {"id": "tts-1-hd", "created": 60},
    ]}
    monkeypatch.setattr(llm, "_http_transport", _transport(
        {"https://api.openai.com/v1/models": httpx.Response(200, json=body)}, seen))

    result = await llm.list_models(settings())

    ids = [m.id for m in result.models]
    assert set(ids) == {"gpt-4.1-mini", "gpt-5.4-nano"}
    assert seen[0].headers["authorization"] == "Bearer sk-test"


async def test_openai_recommends_the_newest_luna_over_deprecated_minis(monkeypatch) -> None:
    body = {"data": [
        {"id": "gpt-4.1-mini", "created": 100},
        {"id": "gpt-4o-mini", "created": 90},
        {"id": "gpt-5.6-luna", "created": 500},
        {"id": "gpt-6-luna", "created": 600},
        {"id": "gpt-6.1-terra", "created": 650},
    ]}
    monkeypatch.setattr(llm, "_http_transport", _transport(
        {"https://api.openai.com/v1/models": httpx.Response(200, json=body)}, []))

    result = await llm.list_models(settings())

    assert result.recommended_live == "gpt-6-luna"
    assert result.recommended_summary == "gpt-6-luna"


async def test_anthropic_listing_uses_native_auth_and_display_names(monkeypatch) -> None:
    seen: list[httpx.Request] = []
    body = {"data": [
        {"id": "claude-haiku-4-5-20251001", "display_name": "Claude Haiku 4.5",
         "created_at": "2025-10-01T00:00:00Z"},
        {"id": "claude-sonnet-4-5-20250929", "display_name": "Claude Sonnet 4.5",
         "created_at": "2025-09-29T00:00:00Z"},
    ]}
    monkeypatch.setattr(llm, "_http_transport", _transport(
        {"https://api.anthropic.com/v1/models": httpx.Response(200, json=body)}, seen))

    result = await llm.list_models(settings(provider="anthropic", api_key="ak"))

    assert [m.label for m in result.models][0] == "Claude Haiku 4.5"
    assert result.recommended_live == "claude-haiku-4-5-20251001"
    assert result.recommended_summary == "claude-sonnet-4-5-20250929"
    assert seen[0].headers["x-api-key"] == "ak"
    assert "anthropic-version" in seen[0].headers


async def test_gemini_listing_keeps_only_generate_content_models(monkeypatch) -> None:
    seen: list[httpx.Request] = []
    body = {"models": [
        {"name": "models/gemini-2.5-flash", "displayName": "Gemini 2.5 Flash",
         "supportedGenerationMethods": ["generateContent", "countTokens"]},
        {"name": "models/gemini-2.5-flash-lite", "displayName": "Gemini 2.5 Flash-Lite",
         "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/text-embedding-004", "displayName": "Embedding",
         "supportedGenerationMethods": ["embedContent"]},
    ]}
    monkeypatch.setattr(llm, "_http_transport", _transport(
        {"https://generativelanguage.googleapis.com/v1beta/models": httpx.Response(200, json=body)},
        seen))

    result = await llm.list_models(settings(provider="gemini", api_key="gk"))

    assert {m.id for m in result.models} == {"gemini-2.5-flash", "gemini-2.5-flash-lite"}
    assert result.recommended_live == "gemini-2.5-flash-lite"
    assert seen[0].headers["x-goog-api-key"] == "gk"


async def test_listing_maps_a_rejected_key_to_auth(monkeypatch) -> None:
    monkeypatch.setattr(llm, "_http_transport", _transport(
        {"https://api.openai.com/v1/models": httpx.Response(401, json={})}, []))
    with pytest.raises(llm.LlmError) as e:
        await llm.list_models(settings())
    assert e.value.code == "auth"


async def test_listing_an_offline_local_server_says_unreachable(monkeypatch) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)
    monkeypatch.setattr(llm, "_http_transport", httpx.MockTransport(refuse))
    with pytest.raises(llm.LlmError) as e:
        await llm.list_models(settings(provider="ollama", api_key=""))
    assert e.value.code == "unreachable"
    assert "localhost:11434" in str(e.value)


class _Chunk:
    def __init__(self, text: str | None) -> None:
        if text is None:
            self.choices = []
        else:
            delta = type("D", (), {"content": text})()
            self.choices = [type("C", (), {"delta": delta})()]


class _Stream:
    def __init__(self, parts: list[str | None]) -> None:
        self._parts = parts

    def __aiter__(self):
        async def gen():
            for p in self._parts:
                yield _Chunk(p)
        return gen()


def _bad_request(message: str) -> openai.BadRequestError:
    req = httpx.Request("POST", "https://x/chat/completions")
    return openai.BadRequestError(message, response=httpx.Response(400, request=req), body=None)


def _status_error(cls, status: int, code: str | None = None):
    req = httpx.Request("POST", "https://x/chat/completions")
    body = {"error": {"code": code}} if code else None
    return cls("boom", response=httpx.Response(status, request=req), body=body)


class _FakeCompletions:
    def __init__(self, outcomes: list) -> None:
        self.outcomes = outcomes
        self.calls: list[dict] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _client_with(monkeypatch, outcomes: list, **overrides) -> tuple[llm.LlmClient, _FakeCompletions]:
    llm._PARAM_QUIRKS.clear()
    fake = _FakeCompletions(outcomes)
    client = llm.LlmClient(settings(**overrides))
    monkeypatch.setattr(client, "_completions", lambda fail_fast: fake)
    return client, fake


async def test_stream_skips_empty_and_choice_less_chunks(monkeypatch) -> None:
    client, _ = _client_with(monkeypatch, [_Stream(["Hel", None, "", "lo"])])
    tokens = [t async for t in client.stream_text("gpt-4.1-mini", [], max_tokens=10, temperature=0.1)]
    assert "".join(tokens) == "Hello"


async def test_reasoning_model_parameter_errors_are_retried_once_and_remembered(monkeypatch) -> None:
    client, fake = _client_with(monkeypatch, [
        _bad_request("Unsupported parameter: 'max_tokens' is not supported with this model. "
                     "Use 'max_completion_tokens' instead."),
        _bad_request("Unsupported value: 'temperature' does not support 0.1 with this model."),
        _Stream(["ok"]),
        _Stream(["again"]),
    ])
    first = [t async for t in client.stream_text("gpt-5.4-nano", [], max_tokens=10, temperature=0.1)]
    second = [t async for t in client.stream_text("gpt-5.4-nano", [], max_tokens=10, temperature=0.1)]

    assert first == ["ok"] and second == ["again"]
    final = fake.calls[-1]
    assert final["max_completion_tokens"] == 10
    assert "max_tokens" not in final and "temperature" not in final
    assert len(fake.calls) == 4


async def test_any_temperature_rejection_retries_without_temperature(monkeypatch) -> None:
    client, fake = _client_with(monkeypatch, [
        _bad_request("temperature: values below 1 are not allowed for this model"),
        _Stream(["ok"]),
    ], provider="anthropic", live_model="claude-haiku-5-5")
    tokens = [t async for t in client.stream_text("claude-haiku-5-5", [], max_tokens=10, temperature=0.1)]

    assert tokens == ["ok"]
    assert "temperature" not in fake.calls[-1]


async def test_unrelated_bad_request_is_not_retried(monkeypatch) -> None:
    client, fake = _client_with(monkeypatch, [_bad_request("messages: too long")])
    with pytest.raises(llm.LlmError) as e:
        [t async for t in client.stream_text("m", [], max_tokens=10, temperature=0.1)]
    assert e.value.code == "bad_request"
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (_status_error(openai.AuthenticationError, 401), "auth"),
        (_status_error(openai.NotFoundError, 404), "model_not_found"),
        (_status_error(openai.RateLimitError, 429, "insufficient_quota"), "no_credits"),
        (_status_error(openai.RateLimitError, 429), "rate_limited"),
    ],
)
async def test_provider_errors_map_to_codes_the_ui_can_act_on(monkeypatch, error, code) -> None:
    client, _ = _client_with(monkeypatch, [error])
    with pytest.raises(llm.LlmError) as e:
        await client.complete_text("gpt-4.1-mini", [], max_tokens=10, temperature=0.1)
    assert e.value.code == code


async def test_speed_test_reports_the_faster_of_two_runs(monkeypatch) -> None:
    client, fake = _client_with(monkeypatch, [_Stream(["ready"]), _Stream(["ready"])])
    clock = iter([0.0, 0.9, 1.0, 10.0, 10.3, 10.4])
    monkeypatch.setattr(llm.time, "perf_counter", lambda: next(clock))

    result = await llm.measure_speed(client, "gpt-4.1-mini")

    assert result.ttft_ms == 300
    assert len(fake.calls) == 2


def test_ui_and_sidecar_list_the_same_providers() -> None:
    ts = (SIDECAR_DIR.parent / "src" / "lib" / "providers.ts").read_text(encoding="utf-8")
    ui_ids = set(re.findall(r'^\s*id: "([a-z]+)",$', ts, flags=re.MULTILINE))
    assert ui_ids == set(llm.PROVIDERS)


def test_every_provider_help_link_is_allowed_to_open() -> None:
    root = SIDECAR_DIR.parent
    ts = (root / "src" / "lib" / "providers.ts").read_text(encoding="utf-8")
    conf = json.loads((root / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    # tauri-plugin-shell compiles the scope as f"^{pattern}$".
    allowed = re.compile(f'^{conf["plugins"]["shell"]["open"]}$')
    links = re.findall(r'^\s*helpUrl: "(https://[^"]+)",$', ts, flags=re.MULTILINE)
    assert len(links) == len(llm.PROVIDERS) - 1
    for url in links:
        assert allowed.match(url), url
