from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import AsyncIterator, Iterable, Literal, Mapping

import httpx

ModelLister = Literal["openai", "anthropic", "gemini", "openrouter"]

ErrorCode = Literal[
    "bad_settings",
    "auth",
    "model_not_found",
    "no_credits",
    "rate_limited",
    "unreachable",
    "bad_request",
    "provider_error",
    "not_configured",
]

ANTHROPIC_VERSION = "2023-06-01"
_LIST_TIMEOUT_S = 12.0


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    base_url: str
    needs_key: bool
    lister: ModelLister
    models_url: str = ""
    live_prefs: tuple[str, ...] = ()
    summary_prefs: tuple[str, ...] = ()
    deny: tuple[str, ...] = ()

    @property
    def is_local(self) -> bool:
        return not self.needs_key


PROVIDERS: dict[str, Provider] = {p.id: p for p in (
    Provider(
        "openai", "OpenAI", "https://api.openai.com/v1", True, "openai",
        # OpenAI's named successor to gpt-4.1-nano and gpt-4.1-mini is the luna
        # family (developers.openai.com/api/docs/deprecations).
        live_prefs=(r"^gpt-[\d.]+-luna$", r"^gpt-[\d.]+-nano$"),
        summary_prefs=(r"^gpt-[\d.]+-luna$", r"^gpt-[\d.]+-mini$"),
        # Responses-API-only families: they reject chat completions.
        deny=(r"-pro(-|$)", r"codex", r"deep-research"),
    ),
    Provider(
        "anthropic", "Anthropic", "https://api.anthropic.com/v1", True, "anthropic",
        models_url="https://api.anthropic.com/v1/models?limit=1000",
        live_prefs=(r"^claude-haiku",),
        summary_prefs=(r"^claude-sonnet", r"^claude-haiku"),
    ),
    Provider(
        "gemini", "Gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai", True, "gemini",
        models_url="https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000",
        live_prefs=(r"^gemini-[\d.]+-flash-lite$", r"^gemini-[\d.]+-flash$"),
        summary_prefs=(r"^gemini-[\d.]+-flash$", r"^gemini-[\d.]+-pro$"),
    ),
    Provider(
        "groq", "Groq", "https://api.groq.com/openai/v1", True, "openai",
        live_prefs=(r"^llama-3\.1-8b-instant$", r"instant"),
        summary_prefs=(r"^llama-3\.3-70b", r"gpt-oss-120b"),
    ),
    Provider(
        "openrouter", "OpenRouter", "https://openrouter.ai/api/v1", True, "openrouter",
        live_prefs=(r"^google/gemini-[\d.]+-flash-lite$", r"^openai/gpt-4\.1-mini$"),
        summary_prefs=(r"^google/gemini-[\d.]+-flash$", r"^anthropic/claude-.*haiku"),
    ),
    Provider(
        "mistral", "Mistral", "https://api.mistral.ai/v1", True, "openai",
        live_prefs=(r"^mistral-small-latest$",),
        summary_prefs=(r"^mistral-medium-latest$", r"^mistral-small-latest$"),
    ),
    Provider(
        "deepseek", "DeepSeek", "https://api.deepseek.com", True, "openai",
        live_prefs=(r"^deepseek-chat$",),
        summary_prefs=(r"^deepseek-chat$",),
    ),
    Provider(
        "xai", "xAI", "https://api.x.ai/v1", True, "openai",
        live_prefs=(r"fast",),
        summary_prefs=(r"fast", r"mini"),
    ),
    Provider("ollama", "Ollama", "http://localhost:11434/v1", False, "openai"),
    Provider("lmstudio", "LM Studio", "http://localhost:1234/v1", False, "openai"),
    Provider("custom", "Custom server", "", False, "openai"),
)}

_NON_CHAT = re.compile(
    r"embed|whisper|tts|dall-e|imagen|veo|-image|image-|audio|realtime|transcribe"
    r"|moderation|davinci|babbage|computer-use|sora|guard|rerank|search|lyria|aqa"
    r"|(^|-)live(-|$)",
    re.IGNORECASE,
)


class LlmError(RuntimeError):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code: ErrorCode = code


@dataclass(frozen=True)
class LlmSettings:
    provider: str
    base_url: str
    api_key: str
    live_model: str
    summary_model: str

    @property
    def spec(self) -> Provider:
        return PROVIDERS[self.provider]


@dataclass(frozen=True)
class ModelInfo:
    id: str
    label: str
    created: float


@dataclass(frozen=True)
class ModelList:
    models: list[ModelInfo]
    recommended_live: str | None
    recommended_summary: str | None


@dataclass(frozen=True)
class SpeedResult:
    ttft_ms: int
    total_ms: int


def parse_settings(raw: Mapping[str, object]) -> LlmSettings:
    provider_id = str(raw.get("provider") or "").strip()
    spec = PROVIDERS.get(provider_id)
    if spec is None:
        raise LlmError("bad_settings", f"Unknown answer provider '{provider_id}'.")

    base_url = (str(raw.get("base_url") or "").strip() or spec.base_url).rstrip("/")
    if not re.match(r"^https?://[^\s/]+", base_url):
        raise LlmError(
            "bad_settings",
            "Enter the server address, for example http://localhost:8000/v1.",
        )

    api_key = str(raw.get("api_key") or "").strip()
    if spec.needs_key and not api_key:
        raise LlmError("auth", f"Enter your {spec.label} API key.")

    live = str(raw.get("live_model") or "").strip()
    summary = str(raw.get("summary_model") or "").strip() or live
    return LlmSettings(spec.id, base_url, api_key, live, summary)


_http_transport: httpx.AsyncBaseTransport | None = None


def _listing_request(s: LlmSettings) -> tuple[str, dict[str, str]]:
    spec = s.spec
    url = spec.models_url or f"{s.base_url}/models"
    if spec.lister == "anthropic":
        return url, {"x-api-key": s.api_key, "anthropic-version": ANTHROPIC_VERSION}
    if spec.lister == "gemini":
        return url, {"x-goog-api-key": s.api_key}
    return url, ({"Authorization": f"Bearer {s.api_key}"} if s.api_key else {})


def _iso_seconds(value: object) -> float:
    if not isinstance(value, str):
        return 0.0
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _parse_models(lister: ModelLister, body: object) -> Iterable[ModelInfo]:
    if not isinstance(body, dict):
        return []
    if lister == "gemini":
        return (
            ModelInfo(str(m["name"]).removeprefix("models/"),
                      str(m.get("displayName") or m["name"]), 0.0)
            for m in body.get("models", [])
            if isinstance(m, dict) and "name" in m
            and "generateContent" in m.get("supportedGenerationMethods", [])
        )
    rows = [m for m in body.get("data", []) if isinstance(m, dict) and m.get("id")]
    if lister == "anthropic":
        return (
            ModelInfo(m["id"], str(m.get("display_name") or m["id"]),
                      _iso_seconds(m.get("created_at")))
            for m in rows
        )
    if lister == "openrouter":
        return (
            ModelInfo(m["id"], str(m.get("name") or m["id"]), float(m.get("created") or 0))
            for m in rows
            if "text" in (m.get("architecture") or {}).get("output_modalities", ["text"])
        )
    return (
        ModelInfo(m["id"], m["id"], float(m.get("created") or 0))
        for m in rows
        if (m.get("capabilities") or {}).get("completion_chat", True)
    )


def _is_chat_model(spec: Provider, model_id: str) -> bool:
    if _NON_CHAT.search(model_id):
        return False
    return not any(re.search(p, model_id) for p in spec.deny)


def _recommend(models: list[ModelInfo], prefs: tuple[str, ...]) -> str | None:
    for pattern in prefs:
        for m in models:
            if re.search(pattern, m.id):
                return m.id
    return None


def organise_models(spec: Provider, found: Iterable[ModelInfo]) -> ModelList:
    unique = {m.id: m for m in found if _is_chat_model(spec, m.id)}
    models = sorted(unique.values(), key=lambda m: (-m.created, m.id))
    return ModelList(
        models,
        _recommend(models, spec.live_prefs),
        _recommend(models, spec.summary_prefs),
    )


def _unreachable(s: LlmSettings) -> LlmError:
    where = s.spec.label
    if s.spec.is_local:
        return LlmError("unreachable", f"Couldn't reach {where} at {s.base_url}. Is it running?")
    return LlmError("unreachable", f"Couldn't reach {where}. Check your internet connection.")


async def list_models(s: LlmSettings) -> ModelList:
    url, headers = _listing_request(s)
    try:
        async with httpx.AsyncClient(
            timeout=_LIST_TIMEOUT_S, transport=_http_transport,
            headers={"User-Agent": "Banyan"},
        ) as http:
            resp = await http.get(url, headers=headers)
    except httpx.TransportError as e:
        raise _unreachable(s) from e

    if resp.status_code == 401 or (resp.status_code == 400 and "api key" in resp.text.lower()):
        raise LlmError("auth", f"{s.spec.label} rejected this API key.")
    if resp.status_code == 403:
        # Restricted keys (e.g. OpenAI project keys without "Models: Read")
        # can answer chat yet not list models. Don't call the key wrong.
        raise LlmError(
            "provider_error",
            f"{s.spec.label} won't list models for this key. "
            "Type the model name, then test it.",
        )
    if resp.status_code == 404:
        raise LlmError(
            "provider_error",
            f"{s.spec.label} at {s.base_url} doesn't list its models. "
            "Type the model name instead.",
        )
    if resp.status_code >= 400:
        raise LlmError(
            "provider_error",
            f"{s.spec.label} couldn't list models (HTTP {resp.status_code}).",
        )
    try:
        body = resp.json()
    except ValueError as e:
        raise LlmError("provider_error", f"{s.spec.label} sent an unreadable model list.") from e
    return organise_models(s.spec, _parse_models(s.spec.lister, body))


# Reasoning models reject `max_tokens` and any non-default `temperature`.
_PARAM_QUIRKS: dict[tuple[str, str], set[str]] = {}


def _quirk_from_error(message: str) -> str | None:
    text = message.lower()
    if "max_tokens" in text and ("max_completion_tokens" in text or "unsupported" in text):
        return "max_completion_tokens"
    if "temperature" in text:
        return "no_temperature"
    return None


def _apply_quirks(params: dict, quirks: set[str]) -> dict:
    out = dict(params)
    if "max_completion_tokens" in quirks and "max_tokens" in out:
        out["max_completion_tokens"] = out.pop("max_tokens")
    if "no_temperature" in quirks:
        out.pop("temperature", None)
    return out


def _map_error(s: LlmSettings, model: str, e: Exception) -> LlmError:
    import openai

    label = s.spec.label
    if isinstance(e, openai.AuthenticationError):
        return LlmError("auth", f"{label} rejected this API key.")
    if isinstance(e, openai.PermissionDeniedError):
        return LlmError("auth", f"{label} denied this key access to '{model}'.")
    if isinstance(e, openai.NotFoundError):
        return LlmError(
            "model_not_found",
            f"{label} doesn't offer '{model}' to this key. It may have been retired; "
            "pick another model.",
        )
    out_of_credits = (
        isinstance(e, openai.APIStatusError) and e.status_code == 402
    ) or "insufficient_quota" in str(getattr(e, "body", "") or "")
    if out_of_credits:
        return LlmError(
            "no_credits",
            f"Your {label} account is out of credits. Add credits with {label}, then ask again.",
        )
    if isinstance(e, openai.RateLimitError):
        return LlmError(
            "rate_limited",
            f"{label} is rate-limiting requests right now. Wait about 30 seconds and ask again.",
        )
    if isinstance(e, openai.APIConnectionError):
        return _unreachable(s)
    if isinstance(e, openai.BadRequestError):
        return LlmError("bad_request", f"{label} refused the request: {e}")
    return LlmError("provider_error", f"{label} returned an error: {e}")


class LlmClient:
    def __init__(self, settings: LlmSettings) -> None:
        from openai import AsyncOpenAI

        self.settings = settings
        headers: dict[str, str] = {}
        if settings.spec.lister == "anthropic":
            headers = {"x-api-key": settings.api_key, "anthropic-version": ANTHROPIC_VERSION}
        self._client = AsyncOpenAI(
            # The SDK insists on a key; local servers ignore it.
            api_key=settings.api_key or "local",
            base_url=settings.base_url,
            default_headers=headers or None,
            timeout=httpx.Timeout(30.0, connect=5.0),
        )

    def _completions(self, fail_fast: bool):
        client = self._client.with_options(max_retries=0) if fail_fast else self._client
        return client.chat.completions

    async def _create(self, model: str, fail_fast: bool, **params):
        key = (self.settings.base_url, model)
        quirks = _PARAM_QUIRKS.setdefault(key, set())
        for _ in range(3):
            try:
                return await self._completions(fail_fast).create(
                    model=model, **_apply_quirks(params, quirks)
                )
            except Exception as e:
                import openai

                quirk = _quirk_from_error(str(e)) if isinstance(e, openai.BadRequestError) else None
                if quirk is None or quirk in quirks:
                    raise _map_error(self.settings, model, e) from e
                quirks.add(quirk)
        raise LlmError("bad_request", f"{self.settings.spec.label} kept refusing the request.")

    async def aclose(self) -> None:
        await self._client.close()

    async def stream_text(
        self, model: str, messages: list[dict], *, max_tokens: int,
        temperature: float, fail_fast: bool = True,
    ) -> AsyncIterator[str]:
        stream = await self._create(
            model, fail_fast, messages=messages, max_tokens=max_tokens,
            temperature=temperature, stream=True,
        )
        try:
            async for chunk in stream:
                if not chunk.choices:
                    continue
                text = chunk.choices[0].delta.content
                if text:
                    yield text
        except Exception as e:
            raise _map_error(self.settings, model, e) from e

    async def complete_text(
        self, model: str, messages: list[dict], *, max_tokens: int, temperature: float,
    ) -> str:
        resp = await self._create(
            model, False, messages=messages, max_tokens=max_tokens,
            temperature=temperature, stream=False,
        )
        return (resp.choices[0].message.content or "").strip()


_SPEED_PROMPT = [
    {"role": "system", "content": "Reply with exactly one word."},
    {"role": "user", "content": "Say: ready"},
]


async def measure_speed(client: LlmClient, model: str, runs: int = 2) -> SpeedResult:
    results: list[SpeedResult] = []
    for _ in range(max(1, runs)):
        start = time.perf_counter()
        first: float | None = None
        async for _token in client.stream_text(model, _SPEED_PROMPT, max_tokens=16, temperature=0.0):
            if first is None:
                first = time.perf_counter()
        end = time.perf_counter()
        results.append(
            SpeedResult(round(((first or end) - start) * 1000), round((end - start) * 1000))
        )
    return min(results, key=lambda r: r.ttft_ms)
