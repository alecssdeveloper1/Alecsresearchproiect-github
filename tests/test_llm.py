import json
import os
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from ghscout.cli import load_env_file
from ghscout.llm import (
    ClaudeLLM, DeepSeekLLM, GeminiLLM, GrokLLM, LLMError, Usage, detect_provider, gemini_schema,
)

SCHEMA = {
    "type": "object",
    "properties": {"n": {"type": "integer", "enum": [1, 2]}, "s": {"type": "string"}},
    "required": ["n", "s"],
    "additionalProperties": False,
}


# -- Claude: exercised through the real SDK with a mocked HTTP transport -------

def claude(model, reply_text, stop="end_turn"):
    sent = {}

    def handler(request):
        sent["headers"] = dict(request.headers)
        sent["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": model,
            "content": [{"type": "text", "text": reply_text}],
            "stop_reason": stop, "stop_sequence": None,
            "usage": {"input_tokens": 1000, "output_tokens": 100},
        })

    client = anthropic.Anthropic(api_key="test-key", max_retries=0,
                                 http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    return ClaudeLLM(model, client=client), sent


def test_claude_sonnet_request_has_no_tools_strict_schema_and_fallbacks():
    llm, sent = claude("claude-sonnet-5-5", '{"n": 1, "s": "x"}')
    data, usage = llm.complete_json("sys", "user", SCHEMA, effort="medium", max_tokens=100)
    body = sent["body"]
    assert data == {"n": 1, "s": "x"}
    assert "tools" not in body
    assert body["output_config"] == {"effort": "medium",
                                     "format": {"type": "json_schema", "schema": SCHEMA}}
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in sent["headers"]["anthropic-beta"]
    assert usage.cost_usd == pytest.approx((1000 * 2.0 + 100 * 10.0) / 1e6)


def test_claude_haiku_request_has_no_fallbacks():
    llm, sent = claude("claude-haiku-5-5", '{"n": 1, "s": "x"}')
    llm.complete_json("sys", "user", SCHEMA, effort="low", max_tokens=100)
    assert "fallbacks" not in sent["body"]
    assert "tools" not in sent["body"]


@pytest.mark.parametrize("stop,text", [("refusal", ""), ("max_tokens", "{"),
                                       ("end_turn", "not json"), ("end_turn", "[1]")])
def test_claude_bad_replies_raise(stop, text):
    llm, _ = claude("claude-haiku-5-5", text, stop)
    with pytest.raises(LLMError):
        llm.complete_json("sys", "user", SCHEMA, effort="low", max_tokens=100)


# -- Gemini: fake client, real error classes -----------------------------------

class FakeModels:
    def __init__(self, outcomes):
        self.outcomes, self.calls = list(outcomes), []

    def generate_content(self, *, model, contents, config):
        self.calls.append(dict(model=model, contents=contents, config=config))
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def gemini_reply(text, finish="FinishReason.STOP", block=None):
    return SimpleNamespace(
        text=text,
        candidates=[SimpleNamespace(finish_reason=finish)],
        prompt_feedback=SimpleNamespace(block_reason=block) if block else None,
        usage_metadata=SimpleNamespace(prompt_token_count=1000, candidates_token_count=100,
                                       thoughts_token_count=50),
    )


def gemini(outcomes):
    models = FakeModels(outcomes)
    slept = []
    llm = GeminiLLM("gemini-4-hydrogen", client=SimpleNamespace(models=models),
                    sleep=slept.append)
    return llm, models, slept


def client_error(code):
    from google.genai import errors

    return errors.ClientError(code, {"error": {"code": code, "message": "x", "status": "X"}})


def test_gemini_request_has_no_tools_and_json_schema():
    llm, models, _ = gemini([gemini_reply('{"n": 1, "s": "x"}')])
    data, usage = llm.complete_json("sys", "user", SCHEMA, effort="low", max_tokens=100)
    cfg = models.calls[0]["config"]
    assert data == {"n": 1, "s": "x"}
    assert not cfg.tools
    assert cfg.system_instruction == "sys"
    assert cfg.response_mime_type == "application/json"
    assert "additionalProperties" not in cfg.response_json_schema
    # thinking tokens are billed as output
    assert usage == Usage.of("gemini-4-hydrogen", 1000, 150)


def test_gemini_paces_requests_for_the_free_tier():
    llm, _, slept = gemini([gemini_reply('{"n": 1, "s": "a"}'), gemini_reply('{"n": 2, "s": "b"}')])
    llm.complete_json("s", "u", SCHEMA, effort="low", max_tokens=10)
    llm.complete_json("s", "u", SCHEMA, effort="low", max_tokens=10)
    assert len(slept) == 1 and slept[0] > 12  # 5 requests per minute


def test_gemini_retries_after_429_then_succeeds():
    llm, models, slept = gemini([client_error(429), gemini_reply('{"n": 1, "s": "x"}')])
    data, _ = llm.complete_json("s", "u", SCHEMA, effort="low", max_tokens=10)
    assert data["n"] == 1 and 60 in slept and len(models.calls) == 2


@pytest.mark.parametrize("code", [401, 403, 404])
def test_gemini_auth_and_model_errors_are_fatal(code):
    llm, _, _ = gemini([client_error(code)])
    with pytest.raises(LLMError) as exc:
        llm.complete_json("s", "u", SCHEMA, effort="low", max_tokens=10)
    assert exc.value.fatal


def test_gemini_quota_exhausted_is_fatal():
    llm, _, _ = gemini([client_error(429)] * 3)
    with pytest.raises(LLMError) as exc:
        llm.complete_json("s", "u", SCHEMA, effort="low", max_tokens=10)
    assert exc.value.fatal


@pytest.mark.parametrize("reply", [
    gemini_reply("", block="SAFETY"),
    gemini_reply('{"n": 1', finish="FinishReason.MAX_TOKENS"),
    gemini_reply("{}", finish="FinishReason.SAFETY"),
    gemini_reply("not json"),
])
def test_gemini_bad_replies_raise(reply):
    llm, _, _ = gemini([reply])
    with pytest.raises(LLMError):
        llm.complete_json("s", "u", SCHEMA, effort="low", max_tokens=10)


def test_gemini_without_a_key_fails_cleanly(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(LLMError) as exc:
        GeminiLLM("gemini-4-hydrogen")
    assert exc.value.fatal


def test_gemini_schema_drops_unsupported_keywords_without_touching_the_original():
    out = gemini_schema(SCHEMA)
    assert "additionalProperties" not in out and "enum" not in out["properties"]["n"]
    assert SCHEMA["additionalProperties"] is False


# -- provider choice and .env loading ------------------------------------------

def test_detect_provider(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "XAI_API_KEY",
              "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    assert detect_provider() == "gemini"
    monkeypatch.setenv("XAI_API_KEY", "x")
    assert detect_provider() == "grok"
    monkeypatch.setenv("DEEPSEEK_API_KEY", "d")
    assert detect_provider() == "deepseek"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    assert detect_provider() == "claude"


# -- Grok / xAI: mocked OpenAI-compatible HTTP ---------------------------------

def grok(reply_text, *, status=200, finish="stop", usage=None, refusal=None,
         tool_calls=None, body_error=None, cls=GrokLLM, model="grok-4.20-0309-non-reasoning"):
    sent = {}

    def handler(request):
        sent["headers"] = dict(request.headers)
        sent["url"] = str(request.url)
        sent["body"] = json.loads(request.content)
        if status >= 400:
            payload = body_error or {"error": {"message": "x", "type": "invalid_request"}}
            return httpx.Response(status, json=payload)
        return httpx.Response(200, json={
            "id": "chat_1", "object": "chat.completion", "model": "grok-test",
            "choices": [{
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": reply_text,
                    "refusal": refusal,
                    "tool_calls": tool_calls,
                },
                "finish_reason": finish,
            }],
            "usage": usage or {
                "prompt_tokens": 1000, "completion_tokens": 100,
                "cost_in_usd_ticks": 5_000_000_000,  # $0.50
            },
        })

    client = httpx.Client(transport=httpx.MockTransport(handler))
    llm = cls(model, client=client, api_key="test-key", sleep=lambda _: None)
    return llm, sent


def test_grok_request_has_no_tools_and_json_schema():
    llm, sent = grok('{"n": 1, "s": "x"}')
    data, usage = llm.complete_json("sys", "user", SCHEMA, effort="low", max_tokens=100)
    body = sent["body"]
    assert data == {"n": 1, "s": "x"}
    assert "tools" not in body
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA
    assert body["response_format"]["json_schema"]["strict"] is True
    auth = sent["headers"].get("Authorization") or sent["headers"].get("authorization")
    assert auth == "Bearer test-key"
    assert "api.x.ai" in sent["url"]
    assert usage.cost_usd == pytest.approx(0.5)


def test_grok_auth_errors_are_fatal():
    llm, _ = grok("", status=401)
    with pytest.raises(LLMError) as exc:
        llm.complete_json("s", "u", SCHEMA, effort="low", max_tokens=10)
    assert exc.value.fatal


@pytest.mark.parametrize("finish,text,refusal,tools", [
    ("length", "{", None, None),
    ("stop", "not json", None, None),
    ("content_filter", "", None, None),
    ("stop", "", "nope", None),
    ("stop", "{}", None, [{"id": "1"}]),
])
def test_grok_bad_replies_raise(finish, text, refusal, tools):
    llm, _ = grok(text, finish=finish, refusal=refusal, tool_calls=tools)
    with pytest.raises(LLMError):
        llm.complete_json("s", "u", SCHEMA, effort="low", max_tokens=10)


def test_grok_without_a_key_fails_cleanly(monkeypatch):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    with pytest.raises(LLMError) as exc:
        GrokLLM("grok-4.20-0309-non-reasoning")
    assert exc.value.fatal


def test_deepseek_uses_its_endpoint_and_json_schema():
    llm, sent = grok('{"n": 2, "s": "y"}', cls=DeepSeekLLM, model="deepseek-flash",
                     usage={"prompt_tokens": 10, "completion_tokens": 5})
    data, usage = llm.complete_json("sys", "user", SCHEMA, effort="low", max_tokens=100)
    assert data == {"n": 2, "s": "y"}
    assert sent["url"] == "https://api.deepseek.com/chat/completions"
    assert sent["body"]["model"] == "deepseek-flash"
    assert sent["body"]["response_format"]["type"] == "json_schema"
    assert "tools" not in sent["body"]
    assert (usage.input_tokens, usage.output_tokens) == (10, 5)


def test_blank_json_reply_is_retried():
    replies = iter(["\n\n", '{"n": 3, "s": "z"}'])
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": next(replies)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        })

    client = httpx.Client(transport=httpx.MockTransport(handler))
    llm = DeepSeekLLM("deepseek-flash", client=client, api_key="k", sleep=lambda _: None)
    data, _ = llm.complete_json("s", "u", SCHEMA, effort="low", max_tokens=10)
    assert data == {"n": 3, "s": "z"}
    assert len(calls) == 2


def test_out_of_credits_is_fatal():
    llm, _ = grok("", status=402, cls=DeepSeekLLM, model="deepseek-flash")
    with pytest.raises(LLMError) as exc:
        llm.complete_json("s", "u", SCHEMA, effort="low", max_tokens=10)
    assert exc.value.fatal and "out of credits" in str(exc.value)


def test_deepseek_without_a_key_fails_cleanly(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(LLMError) as exc:
        DeepSeekLLM("deepseek-flash")
    assert exc.value.fatal and "DEEPSEEK_API_KEY" in str(exc.value)


def test_env_file_is_loaded_without_overriding(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# comment\nGITHUB_TOKEN=from_file\nANTHROPIC_API_KEY=from_file\n"
                   "GEMINI_API_KEY=\nXAI_API_KEY=from_file\n")
    env.chmod(0o600)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from_shell")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    load_env_file(str(env))
    assert os.environ["GITHUB_TOKEN"] == "from_file"
    assert os.environ["ANTHROPIC_API_KEY"] == "from_shell"
    assert "GEMINI_API_KEY" not in os.environ
    assert os.environ["XAI_API_KEY"] == "from_file"
    monkeypatch.delenv("GITHUB_TOKEN")
    monkeypatch.delenv("XAI_API_KEY")


def test_world_readable_env_file_is_refused(tmp_path, monkeypatch, capsys):
    env = tmp_path / ".env"
    env.write_text("GITHUB_TOKEN=secret\n")
    env.chmod(0o644)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    if os.name == "nt":
        # Windows ignores Unix mode bits; file should still load.
        load_env_file(str(env))
        assert os.environ.get("GITHUB_TOKEN") == "secret"
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        return
    load_env_file(str(env))
    assert "GITHUB_TOKEN" not in os.environ
    assert "chmod 600" in capsys.readouterr().err


def test_gemini_overload_retries_then_stops_the_run():
    from google.genai import errors

    overloaded = errors.ServerError(503, {"error": {"code": 503, "message": "high demand",
                                                    "status": "UNAVAILABLE"}})
    llm, models, slept = gemini([overloaded] * 3)
    with pytest.raises(LLMError) as exc:
        llm.complete_json("s", "u", SCHEMA, effort="low", max_tokens=10)
    assert exc.value.fatal and "overloaded" in str(exc.value)
    assert len(models.calls) == 3 and 20 in slept and 40 in slept


def test_gemini_hanging_requests_time_out_and_stop_the_run():
    hang = httpx.ReadTimeout("timed out")
    llm, models, slept = gemini([hang] * 3)
    with pytest.raises(LLMError) as exc:
        llm.complete_json("s", "u", SCHEMA, effort="low", max_tokens=10)
    assert exc.value.fatal and "not responding" in str(exc.value)
    assert len(models.calls) == 3
