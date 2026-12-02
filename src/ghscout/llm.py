"""One interface over LLM providers: send a prompt, get schema-shaped JSON.

Providers are called the same safe way: no tools, JSON output constrained by
a schema, and the result validated again by the caller.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Optional, Tuple

import httpx

# Approximate list prices, USD per million tokens (input, output), as of
# November 2026. Used only to print a cost estimate; check the pricing pages.
# Gemini's free tier costs nothing within its rate limits.
# xAI also returns cost_in_usd_ticks (1 tick = 1e-10 USD); that wins when present.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "gemini-4-hydrogen": (1.50, 7.50),
    "grok-4.20-0309-non-reasoning": (0.20, 0.50),
    "grok-4.3": (3.00, 15.00),
}

DEFAULTS = {
    # provider: (screen model, triage model)
    "claude": ("claude-haiku-5-5", "claude-sonnet-5-5"),
    # gemini-4-hydrogen is often overloaded on the free tier (HTTP 503);
    # gemini-3.5-flash-lite answered reliably in testing (November 2026).
    "gemini": ("gemini-3.5-flash-lite", "gemini-3.5-flash-lite"),
    "grok": ("grok-4.20-0309-non-reasoning", "grok-4.20-0309-non-reasoning"),
    "deepseek": ("deepseek-flash", "deepseek-flash"),
}

GEMINI_TIMEOUT_MS = 120_000
OPENAI_COMPAT_TIMEOUT_S = 120.0
# xAI reports cost as integer ticks; 1 USD = 10_000_000_000 ticks.
XAI_USD_TICKS = 10_000_000_000

_CLAUDE_FALLBACK_BETA ="server-side-fallback-2026-07-01"
# Server-side refusal fallbacks exist for these models, not for Haiku.
_CLAUDE_FALLBACK_MODELS = ("claude-sonnet-5-5", "claude-opus-5-5", "claude-opus-5",
                           "claude-fable-5-2", "claude-fable-5-1")


class LLMError(RuntimeError):
    def __init__(self, message: str, *, fatal: bool = False):
        super().__init__(message)
        self.fatal = fatal  # True: retrying other items is pointless (auth, quota)


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0

    @classmethod
    def of(cls, model: str, input_tokens: int, output_tokens: int) -> "Usage":
        price_in, price_out = PRICES.get(model, (0.0, 0.0))
        return cls(input_tokens, output_tokens,
                   (input_tokens * price_in + output_tokens * price_out) / 1_000_000)

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(self.input_tokens + other.input_tokens,
                     self.output_tokens + other.output_tokens,
                     self.cost_usd + other.cost_usd)


def detect_provider() -> str:
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "claude"
    if os.environ.get("DEEPSEEK_API_KEY"):
        return "deepseek"
    if os.environ.get("XAI_API_KEY"):
        return "grok"
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
        return "gemini"
    return "claude"


def make_llm(provider: str, model: str, *, client=None, sleep=time.sleep):
    if provider == "claude":
        return ClaudeLLM(model, client=client)
    if provider == "gemini":
        return GeminiLLM(model, client=client, sleep=sleep)
    if provider == "grok":
        return GrokLLM(model, client=client, sleep=sleep)
    if provider == "deepseek":
        return DeepSeekLLM(model, client=client, sleep=sleep)
    raise ValueError(f"unknown provider: {provider}")


def _json_from(text: Optional[str]) -> dict:
    if not text or not text.strip():
        raise LLMError("model returned no text")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMError(f"model returned invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise LLMError("model returned JSON that is not an object")
    return data


# -- Claude ------------------------------------------------------------------


class ClaudeLLM:
    provider = "claude"

    def __init__(self, model: str, *, client=None):
        import anthropic

        self.model = model
        self.client = client or anthropic.Anthropic(max_retries=3)

    def complete_json(self, system: str, user: str, schema: dict, *, effort: str,
                      max_tokens: int) -> Tuple[dict, Usage]:
        kwargs = dict(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            output_config={"effort": effort,
                           "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": user}],
        )
        with _claude_errors():
            if self.model in _CLAUDE_FALLBACK_MODELS:
                # On a safety decline, the API retries on a fallback model.
                response = self.client.beta.messages.create(
                    betas=[_CLAUDE_FALLBACK_BETA], fallbacks="default", **kwargs)
            else:
                response = self.client.messages.create(**kwargs)

        u = getattr(response, "usage", None)
        usage = Usage.of(self.model, int(getattr(u, "input_tokens", 0) or 0),
                         int(getattr(u, "output_tokens", 0) or 0))
        if response.stop_reason == "refusal":
            raise LLMError("model declined the request")
        if response.stop_reason == "max_tokens":
            raise LLMError("model output was cut off")
        text = next((b.text for b in response.content if getattr(b, "type", None) == "text"),
                    None)
        return _json_from(text), usage


@contextmanager
def _claude_errors():
    import anthropic

    try:
        yield
    except anthropic.AuthenticationError as exc:
        raise LLMError("Anthropic rejected the credentials; check ANTHROPIC_API_KEY",
                       fatal=True) from exc
    except anthropic.PermissionDeniedError as exc:
        raise LLMError("this API key may not use this model", fatal=True) from exc
    except anthropic.RateLimitError as exc:
        raise LLMError("Anthropic rate limit hit; try again later or lower the limits",
                       fatal=True) from exc
    except anthropic.BadRequestError as exc:
        raise LLMError(f"Anthropic rejected the request: {exc.message}") from exc
    except anthropic.APIStatusError as exc:
        raise LLMError(f"Anthropic API error {exc.status_code}") from exc
    except anthropic.APIConnectionError as exc:
        raise LLMError("cannot reach the Anthropic API", fatal=True) from exc
    except TypeError as exc:
        # The SDK raises TypeError when it finds no credentials at all.
        if "authentication method" not in str(exc):
            raise
        raise LLMError("no Anthropic credentials: set ANTHROPIC_API_KEY", fatal=True) from exc


# -- Gemini ------------------------------------------------------------------


class GeminiLLM:
    """Gemini via the official google-genai SDK, paced for the free tier."""

    provider = "gemini"
    requests_per_minute = 5  # Google AI Studio free tier for Gemini 4 Hydrogen

    def __init__(self, model: str, *, client=None, sleep=time.sleep):
        self.model = model
        self._sleep = sleep
        self._last = 0.0
        if client is None:
            try:
                from google import genai
            except ImportError as exc:
                raise LLMError('Gemini support is not installed: pip install -e ".[gemini]"',
                               fatal=True) from exc
            if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
                raise LLMError("no Gemini credentials: set GEMINI_API_KEY", fatal=True)
            from google.genai import types

            # Reads GEMINI_API_KEY from the environment. Without a timeout a
            # request to an overloaded model can hang for many minutes.
            client = genai.Client(http_options=types.HttpOptions(timeout=GEMINI_TIMEOUT_MS))
            # The SDK warns about thinking "signature" parts on every reply; we
            # only read the text, so that warning is noise.
            logging.getLogger("google_genai.types").setLevel(logging.ERROR)
        self.client = client

    def _pace(self) -> None:
        interval = 60.0 / self.requests_per_minute + 0.5
        wait = self._last + interval - time.monotonic()
        if self._last and wait > 0:
            self._sleep(wait)
        self._last = time.monotonic()

    def complete_json(self, system: str, user: str, schema: dict, *, effort: str,
                      max_tokens: int) -> Tuple[dict, Usage]:
        from google.genai import errors, types

        config = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_json_schema=gemini_schema(schema),
            max_output_tokens=max_tokens,
        )
        for attempt in range(3):
            self._pace()
            try:
                response = self.client.models.generate_content(
                    model=self.model, contents=user, config=config)
                break
            except errors.ClientError as exc:
                if exc.code == 429 and _is_daily_quota(exc):
                    # Waiting a minute cannot help until the quota resets tomorrow.
                    raise LLMError("Gemini daily quota exhausted; try again tomorrow",
                                   fatal=True) from exc
                if exc.code == 429 and attempt < 2:
                    self._sleep(60)  # per-minute quota: wait for the window to reset
                    continue
                if exc.code == 429:
                    raise LLMError("Gemini quota exhausted (free tier limit?)", fatal=True) from exc
                if exc.code in (401, 403):
                    raise LLMError("Gemini rejected the key; check GEMINI_API_KEY",
                                   fatal=True) from exc
                if exc.code == 404:
                    raise LLMError(f"Gemini has no model {self.model!r}", fatal=True) from exc
                raise LLMError(f"Gemini rejected the request: HTTP {exc.code}") from exc
            except errors.ServerError as exc:
                if attempt < 2:
                    self._sleep(20 * (attempt + 1))  # overload spikes last tens of seconds
                    continue
                if exc.code == 503:
                    # Overload is Google-wide, so the next items would fail too.
                    raise LLMError("Gemini is overloaded (HTTP 503); try again later",
                                   fatal=True) from exc
                raise LLMError(f"Gemini server error {exc.code}") from exc
            except errors.APIError as exc:
                raise LLMError(f"Gemini API error {exc.code}") from exc
            except httpx.TransportError as exc:  # timeouts and dropped connections
                if attempt < 2:
                    self._sleep(20 * (attempt + 1))
                    continue
                raise LLMError("Gemini is not responding; try again later", fatal=True) from exc

        meta = getattr(response, "usage_metadata", None)
        out = (getattr(meta, "candidates_token_count", 0) or 0) + \
              (getattr(meta, "thoughts_token_count", 0) or 0)  # thinking bills as output
        usage = Usage.of(self.model, int(getattr(meta, "prompt_token_count", 0) or 0), int(out))

        feedback = getattr(response, "prompt_feedback", None)
        if feedback is not None and getattr(feedback, "block_reason", None):
            raise LLMError("Gemini blocked the prompt")
        candidates = getattr(response, "candidates", None) or []
        reason = str(getattr(candidates[0], "finish_reason", "") or "") if candidates else ""
        if "MAX_TOKENS" in reason:
            raise LLMError("model output was cut off")
        if reason and "STOP" not in reason:
            raise LLMError(f"Gemini stopped early: {reason}")
        return _json_from(response.text), usage


def _is_daily_quota(exc) -> bool:
    """True when a 429 is about a per-day quota (Google names it '...PerDay...')."""
    text = f"{exc} {getattr(exc, 'details', '')}".lower()
    return "perday" in text or "per day" in text or "daily" in text


def gemini_schema(schema: dict) -> dict:
    """Our JSON schema minus the keywords Gemini may reject.

    ``additionalProperties`` and integer enums are dropped; the caller
    validates the result with pydantic anyway, so nothing is lost.
    """
    schema = copy.deepcopy(schema)

    def walk(node):
        if isinstance(node, dict):
            node.pop("additionalProperties", None)
            if node.get("type") == "integer":
                node.pop("enum", None)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema)
    return schema


# -- OpenAI-compatible Chat Completions (Grok, DeepSeek) ----------------------


class _OpenAICompatLLM:
    """A vendor's OpenAI-compatible HTTP API. No tools; JSON schema only."""

    provider = ""
    vendor = ""
    api_url = ""
    key_env = ""
    requests_per_minute = 60

    def __init__(self, model: str, *, client=None, sleep=time.sleep, api_key: Optional[str] = None):
        self.model = model
        self._sleep = sleep
        self._last = 0.0
        self.api_key = api_key or os.environ.get(self.key_env) or ""
        if not self.api_key and client is None:
            raise LLMError(f"no {self.vendor} credentials: set {self.key_env}", fatal=True)
        self.client = client or httpx.Client(timeout=OPENAI_COMPAT_TIMEOUT_S)

    def _pace(self) -> None:
        interval = 60.0 / self.requests_per_minute
        wait = self._last + interval - time.monotonic()
        if self._last and wait > 0:
            self._sleep(wait)
        self._last = time.monotonic()

    def complete_json(self, system: str, user: str, schema: dict, *, effort: str,
                      max_tokens: int) -> Tuple[dict, Usage]:
        del effort  # chat completions have no Claude-style effort knob
        # JSON mode occasionally returns blank content; a fresh attempt usually works.
        for attempt in range(3):
            try:
                return self._complete_once(system, user, schema, max_tokens)
            except LLMError as exc:
                blank = str(exc).startswith(("model returned no text",
                                             "model returned invalid JSON"))
                if exc.fatal or not blank or attempt == 2:
                    raise
        raise AssertionError("unreachable")

    def _complete_once(self, system: str, user: str, schema: dict,
                       max_tokens: int) -> Tuple[dict, Usage]:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": max_tokens,
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "ghscout_result",
                    "schema": schema,
                    "strict": True,
                },
            },
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        data = None
        for attempt in range(3):
            self._pace()
            try:
                response = self.client.post(self.api_url, headers=headers, json=payload)
            except httpx.TransportError as exc:
                if attempt < 2:
                    self._sleep(5 * (attempt + 1))
                    continue
                raise LLMError(f"cannot reach the {self.vendor} API", fatal=True) from exc
            if response.status_code == 429 and attempt < 2:
                self._sleep(30)
                continue
            if response.status_code in (401, 403):
                raise LLMError(f"{self.vendor} rejected the key; check {self.key_env}", fatal=True)
            if response.status_code == 402:
                raise LLMError(f"{self.vendor} account is out of credits", fatal=True)
            if response.status_code == 404:
                raise LLMError(f"{self.vendor} has no model {self.model!r}", fatal=True)
            if response.status_code == 429:
                raise LLMError(f"{self.vendor} rate limit hit; try again later", fatal=True)
            if response.status_code >= 500 and attempt < 2:
                self._sleep(10 * (attempt + 1))
                continue
            if response.status_code >= 400:
                detail = _openai_error_message(response)
                raise LLMError(f"{self.vendor} rejected the request: "
                               f"HTTP {response.status_code}: {detail}")
            try:
                data = response.json()
            except json.JSONDecodeError as exc:
                raise LLMError(f"{self.vendor} returned invalid JSON envelope") from exc
            break
        if data is None:
            raise LLMError(f"{self.vendor} request failed after retries", fatal=True)

        usage_raw = data.get("usage") or {}
        in_tok = int(usage_raw.get("prompt_tokens") or 0)
        out_tok = int(usage_raw.get("completion_tokens") or 0)
        ticks = usage_raw.get("cost_in_usd_ticks")
        if ticks is not None:
            usage = Usage(in_tok, out_tok, float(ticks) / XAI_USD_TICKS)
        else:
            usage = Usage.of(self.model, in_tok, out_tok)

        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"{self.vendor} returned no choices")
        choice = choices[0]
        finish = choice.get("finish_reason") or ""
        if finish == "content_filter":
            raise LLMError(f"{self.vendor} blocked the response")
        if finish == "length":
            raise LLMError("model output was cut off")
        message = choice.get("message") or {}
        if message.get("refusal"):
            raise LLMError("model declined the request")
        # No tools: reject tool_calls if a model ever emits them.
        if message.get("tool_calls"):
            raise LLMError("model attempted a tool call (not allowed)")
        return _json_from(message.get("content")), usage


class GrokLLM(_OpenAICompatLLM):
    provider = "grok"
    vendor = "xAI"
    api_url = "https://api.x.ai/v1/chat/completions"
    key_env = "XAI_API_KEY"


class DeepSeekLLM(_OpenAICompatLLM):
    provider = "deepseek"
    vendor = "DeepSeek"
    api_url = "https://api.deepseek.com/chat/completions"
    key_env = "DEEPSEEK_API_KEY"


def _openai_error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except json.JSONDecodeError:
        return (response.text or "")[:200]
    err = body.get("error")
    if isinstance(err, dict):
        return str(err.get("message") or err)[:200]
    if isinstance(err, str):
        return err[:200]
    return (response.text or "")[:200]
