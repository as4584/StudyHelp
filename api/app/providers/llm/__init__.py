"""LLM providers behind one protocol. Model ids are configuration, never hard-coded."""

import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal, Protocol, cast

from app.core.config import Settings, get_settings


@dataclass(frozen=True)
class ChatTurn:
    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class LLMResult:
    text: str
    model: str
    input_tokens: int | None
    output_tokens: int | None


class LLMError(Exception):
    pass


# The self-hosted gateway is a PC behind a tunnel: when it is off, connecting fails or hangs.
# Connecting gets a few seconds; generating an answer keeps the long read timeout.
GATEWAY_CONNECT_S = 5.0
_PROBE_TTL_S = 30.0
_probe_cache: dict[str, tuple[float, str]] = {}


async def gateway_status(settings: Settings) -> str:
    """'ok' / 'unreachable' for the self-hosted model gateway, 'n/a' for hosted or fake
    providers. Cached for 30 s so /ready stays cheap; any HTTP answer below 500 counts as
    reachable (the gateway may refuse the probe path itself), a 5xx or no answer does not
    (the tunnel answers 502/530 when the PC is off)."""
    uses_gateway = "ollama" in (settings.llm_provider, settings.ocr_provider)
    if not uses_gateway:
        return "n/a"
    base = settings.ollama_base_url.rstrip("/")
    now = time.monotonic()
    hit = _probe_cache.get(base)
    if hit and now - hit[0] < _PROBE_TTL_S:
        return hit[1]
    import httpx

    headers = (
        {"Authorization": f"Bearer {settings.ollama_api_key}"} if settings.ollama_api_key else {}
    )
    try:
        async with httpx.AsyncClient(timeout=3.0, trust_env=False) as client:
            resp = await client.get(f"{base}/api/tags", headers=headers)
        status = "ok" if resp.status_code < 500 else "unreachable"
    except httpx.HTTPError:
        status = "unreachable"
    _probe_cache[base] = (now, status)
    return status


class LLMProvider(Protocol):
    name: str

    async def generate(
        self, *, system: str, turns: list[ChatTurn], max_tokens: int
    ) -> LLMResult: ...


class ClaudeProvider:
    name = "anthropic"

    def __init__(self, settings: Settings) -> None:
        import anthropic

        self._client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key, timeout=30)
        self._model = settings.anthropic_model
        self._errors: tuple[type[Exception], ...] = (anthropic.APIError,)

    async def generate(self, *, system: str, turns: list[ChatTurn], max_tokens: int) -> LLMResult:
        try:
            msg = await self._client.messages.create(
                model=self._model,
                max_tokens=max_tokens,
                system=system,
                messages=cast(Any, [{"role": t.role, "content": t.content} for t in turns]),
            )
        except self._errors as exc:
            raise LLMError(f"anthropic: {type(exc).__name__}") from exc
        text = "".join(getattr(b, "text", "") for b in msg.content)
        return LLMResult(
            text=text,
            model=msg.model,
            input_tokens=msg.usage.input_tokens,
            output_tokens=msg.usage.output_tokens,
        )


class OpenAIProvider:
    name = "openai"

    def __init__(self, settings: Settings) -> None:
        import openai

        self._client = openai.AsyncOpenAI(api_key=settings.openai_api_key, timeout=30)
        self._model = settings.openai_model
        self._errors: tuple[type[Exception], ...] = (openai.OpenAIError,)

    async def generate(self, *, system: str, turns: list[ChatTurn], max_tokens: int) -> LLMResult:
        try:
            resp = await self._client.chat.completions.create(
                model=self._model,
                max_completion_tokens=max_tokens,
                messages=cast(
                    Any,
                    [
                        {"role": "system", "content": system},
                        *({"role": t.role, "content": t.content} for t in turns),
                    ],
                ),
            )
        except self._errors as exc:
            raise LLMError(f"openai: {type(exc).__name__}") from exc
        usage = resp.usage
        return LLMResult(
            text=resp.choices[0].message.content or "",
            model=resp.model,
            input_tokens=usage.prompt_tokens if usage else None,
            output_tokens=usage.completion_tokens if usage else None,
        )


class OllamaProvider:
    """Open-weight model served by Ollama (``POST /api/chat``, non-streaming)."""

    name = "ollama"

    def __init__(self, settings: Settings) -> None:
        import httpx

        headers = (
            {"Authorization": f"Bearer {settings.ollama_api_key}"}
            if settings.ollama_api_key
            else {}
        )
        self._client = httpx.AsyncClient(
            base_url=settings.ollama_base_url.rstrip("/"),
            headers=headers,
            # A gateway that is off fails in seconds; only a real answer may take long.
            timeout=httpx.Timeout(settings.ollama_timeout_s, connect=GATEWAY_CONNECT_S),
            trust_env=False,  # a model endpoint never goes through host proxies
        )
        self._model = settings.ollama_model
        self._errors: tuple[type[Exception], ...] = (httpx.HTTPError, ValueError, KeyError)

    async def generate(self, *, system: str, turns: list[ChatTurn], max_tokens: int) -> LLMResult:
        body = {
            "model": self._model,
            "stream": False,
            "think": False,  # reasoning models: answer directly, no hidden chain of thought
            "options": {"num_predict": max_tokens},
            "messages": [
                {"role": "system", "content": system},
                *({"role": t.role, "content": t.content} for t in turns),
            ],
        }
        try:
            resp = await self._client.post("/api/chat", json=body)
            resp.raise_for_status()
            data = resp.json()
            text = data["message"]["content"]
        except self._errors as exc:
            raise LLMError(f"ollama: {type(exc).__name__}") from exc
        return LLMResult(
            text=text,
            model=data.get("model", self._model),
            input_tokens=data.get("prompt_eval_count"),
            output_tokens=data.get("eval_count"),
        )


class FakeLLMProvider:
    """Deterministic, visibly-labelled adapter for tests and keyless demos."""

    name = "fake"

    async def generate(self, *, system: str, turns: list[ChatTurn], max_tokens: int) -> LLMResult:
        question = (turns[-1].content if turns else "").strip()[:200]
        if system.startswith("SESSION RECAP"):
            # Session recap: the first notes line is "Task: <title>".
            title = question.splitlines()[0].removeprefix("Task:").strip() if question else ""
            text = (
                f"Topics:\n- [Demo recap] {title or 'Your session'}\n"
                "- The key idea behind the problem, worked through step by step\n"
                "Next steps:\n- Redo one similar problem without notes\n"
                "- Write down any step that still feels unclear and bring it next time"
            )
            return LLMResult(text=text, model="fake-tutor-1", input_tokens=None, output_tokens=None)
        # Uses the same section labels the real system prompt asks for, so the structured
        # answer UI renders identically with or without a provider key.
        text = (
            "[Demo AI — no provider key configured] "
            "Key idea: Name the concept first — the method follows from it.\n"
            "Explanation: Let's work through this together. You asked: "
            f"“{question}”. Start by naming the **key idea** the question is really about, "
            "then separate what you are given from what you are asked to find.\n"
            "Example: In a similar problem, write the givens in one column and the unknown in "
            "another — the relationship between them is usually the concept to apply.\n"
            "Try this: Write one line: “I am given ___ and I need ___.”\n"
            "Hint: Try the very first step yourself and tell me exactly where it stops "
            "making sense.\n"
            "Check yourself: Can you explain the idea back in one sentence without notes?\n"
            "Common mistake: Jumping to a formula before deciding which concept applies.\n"
            "Still stuck? Tap “Ask a live expert” and a tutor gets this whole conversation."
        )
        return LLMResult(text=text, model="fake-tutor-1", input_tokens=None, output_tokens=None)


@lru_cache
def get_llm_provider() -> LLMProvider:
    s = get_settings()
    if s.llm_provider == "anthropic":
        return ClaudeProvider(s)
    if s.llm_provider == "openai":
        return OpenAIProvider(s)
    if s.llm_provider == "ollama":
        return OllamaProvider(s)
    return FakeLLMProvider()
