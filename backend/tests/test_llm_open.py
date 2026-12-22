"""Free open-weight provider transport (backend.llm_open) under the real LLM gateway.

The provider side is an httpx.MockTransport that speaks OpenAI ``/chat/completions`` and
checks every request it receives, so these tests prove the translation both ways, the
fallback order, the bench, the key handling and that redaction still happens before any
byte leaves Ari. They are NOT live proof of model quality: ``test_live_open_tool_loop`` is
the opt-in real call (RUN_LIVE_LLM_EVAL=1 and GROQ_API_KEY or OPENROUTER_API_KEY).
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, Field

from backend.llm import LLMError, Tool, build_gateway, cost_usd, llm_mode
from backend.llm_open import OpenChainTransport, parse_chain, to_openai_request
from backend.settings import Settings
from shared.assessment import ToolCallOutcome
from shared.errors import ErrorCode

GROQ = "https://api.groq.com/openai/v1/chat/completions"
OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"


class ReadFile(BaseModel):
    path: str = Field(max_length=200)


class Verdict(BaseModel):
    vulnerable: bool
    reason: str = Field(max_length=300)


@pytest.fixture(autouse=True)
def _clear_bench():
    OpenChainTransport._benched_until.clear()
    yield
    OpenChainTransport._benched_until.clear()


def _settings(**kw: Any) -> Settings:
    base: dict[str, Any] = {
        "_env_file": None,
        "anthropic_api_key": None,
        "llm_provider": "open",
        "groq_api_key": "gsk_test_groq_key_0000000000",
        "openrouter_api_key": "sk-or-v1-test-openrouter-0000000000",
    }
    base.update(kw)
    return Settings(**base)


def _reply(*, text: str | None = None, calls: list[tuple[str, str, dict]] | None = None,
           finish: str | None = None) -> dict[str, Any]:  # fmt: skip
    msg: dict[str, Any] = {"role": "assistant", "content": text}
    if calls:
        msg["tool_calls"] = [
            {"id": cid, "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
            for cid, n, a in calls
        ]
    return {
        "id": "chatcmpl-1",
        "choices": [{"index": 0, "message": msg, "finish_reason": finish or ("tool_calls" if calls else "stop")}],
        "usage": {"prompt_tokens": 900, "completion_tokens": 120},
    }  # fmt: skip


class Provider:
    """Recording OpenAI-compatible stand-in; ``handler`` decides each answer."""

    def __init__(self, handler: Callable[[str, dict[str, Any], int], httpx.Response]) -> None:
        self.handler = handler
        self.requests: list[tuple[str, dict[str, Any], dict[str, str]]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append((str(request.url), body, dict(request.headers)))
        return self.handler(str(request.url), body, len(self.requests))

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def _gateway(provider: Provider, **kw: Any):
    s = _settings(**kw)
    return build_gateway(settings=s, transport=OpenChainTransport(s, client=provider.client()))


def test_tool_loop_round_trips_through_openai_shapes() -> None:
    files = {"app/invoices.py": "def get_invoice(id, user): return db.get(id)"}

    def handler(url: str, body: dict[str, Any], n: int) -> httpx.Response:
        assert url == GROQ and body["model"] == "openai/gpt-oss-120b"
        assert body["messages"][0]["role"] == "system"
        assert body["messages"][0]["content"].startswith("You are Scout.")
        names = [t["function"]["name"] for t in body["tools"]]
        assert names == ["read_file", "submit_result"] and body["tool_choice"] == "auto"
        assert body["reasoning_effort"] == "high" and body["max_tokens"] <= 32_000
        if n == 1:
            return httpx.Response(
                200, json=_reply(calls=[("c1", "read_file", {"path": "app/invoices.py"})])
            )
        # The tool call and its result came back in OpenAI order: assistant, then tool.
        assistant, tool = body["messages"][-2], body["messages"][-1]
        assert assistant["tool_calls"][0]["id"] == "c1"
        assert tool == {"role": "tool", "tool_call_id": "c1", "content": files["app/invoices.py"]}
        return httpx.Response(200, json=_reply(calls=[
            ("c2", "submit_result", {"vulnerable": True, "reason": "no owner check"})]))  # fmt: skip

    provider = Provider(handler)
    gw = _gateway(provider)
    result = gw.run_tool_loop(
        agent="scout",
        system="You are Scout.",
        user_content="Inspect app/invoices.py",
        tools=[Tool("read_file", "Read a repository file", ReadFile, lambda i: files[i.path])],
        output_model=Verdict,
    )
    assert result.final == Verdict(vulnerable=True, reason="no owner check")
    assert result.model == "open:groq:openai/gpt-oss-120b" and result.provider_mode == "live"
    assert [(r.tool_name, r.outcome) for r in result.tool_calls] == [
        ("read_file", ToolCallOutcome.ok),
        ("submit_result", ToolCallOutcome.ok),
    ]
    assert result.usage.input_tokens == 1800 and result.usage.usd == 0.0
    assert provider.requests[0][2]["authorization"] == "Bearer gsk_test_groq_key_0000000000"


def test_daily_limit_falls_back_to_next_provider_and_benches_the_first() -> None:
    def handler(url: str, body: dict[str, Any], n: int) -> httpx.Response:
        if url == GROQ:
            return httpx.Response(
                429,
                headers={"retry-after": "3600"},
                json={"error": {"message": "Rate limit reached: requests per day (RPD)"}},
            )
        assert body["provider"] == {"data_collection": "deny"}  # never a training upstream
        assert body["model"] == "z-ai/glm-5.3:free"
        return httpx.Response(200, json=_reply(text="ok"))

    provider = Provider(handler)
    gw = _gateway(provider)
    first = gw.create_message(
        agent="scout", system="s", messages=[{"role": "user", "content": "hi"}]
    )
    assert first.model == "open:openrouter:z-ai/glm-5.3:free"
    assert first.content == [{"type": "text", "text": "ok"}] and first.stop_reason == "end_turn"
    gw.create_message(agent="scout", system="s", messages=[{"role": "user", "content": "again"}])
    urls = [u for u, _, _ in provider.requests]
    assert urls == [GROQ, OPENROUTER, OPENROUTER]  # Groq benched until its limit resets


def test_groq_daily_cap_on_one_model_still_tries_its_sibling() -> None:
    """Live 2026-12-21: gpt-oss-120b hit Groq's tokens-per-day cap and Ari benched every Groq
    model, so the review failed although gpt-oss-20b on the same key had its own budget."""

    def handler(url: str, body: dict[str, Any], n: int) -> httpx.Response:
        if body["model"] == "openai/gpt-oss-120b":
            return httpx.Response(
                429,
                headers={"retry-after": "3600"},
                json={"error": {"message": "Rate limit reached for model `openai/gpt-oss-120b` "
                                "on tokens per day (TPD): Limit 200000, Used 199500"}},
            )  # fmt: skip
        return httpx.Response(200, json=_reply(text="20b answered"))

    provider = Provider(handler)
    gw = _gateway(provider, llm_open_chain="groq:openai/gpt-oss-120b,groq:openai/gpt-oss-20b")
    resp = gw.create_message(agent="scout", system="s", messages=[{"role": "user", "content": "x"}])
    assert resp.content[0]["text"] == "20b answered"
    assert resp.model == "open:groq:openai/gpt-oss-20b"
    assert [b["model"] for _, b, _ in provider.requests] == [
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
    ]


def test_a_per_minute_token_cap_waits_for_the_reset_instead_of_failing(monkeypatch) -> None:
    """Live 2026-12-21: both Groq models answered 429 on the 8000 tokens-per-minute cap with
    "try again in 21.72s", and the review failed instead of waiting."""
    from backend import llm_open

    slept: list[float] = []

    def fake_sleep(seconds: float) -> None:  # time passes: every bench moves closer
        slept.append(seconds)
        with OpenChainTransport._bench_lock:
            for k in OpenChainTransport._benched_until:
                OpenChainTransport._benched_until[k] -= seconds

    monkeypatch.setattr(llm_open, "_sleep", fake_sleep)

    def handler(url: str, body: dict[str, Any], n: int) -> httpx.Response:
        if n <= 2:
            return httpx.Response(
                429,
                headers={"retry-after": "22"},
                json={"error": {"message": "Rate limit reached on tokens per minute (TPM): "
                                "Limit 8000, Used 6987, Requested 3909. Please try again in "
                                "21.72s."}},
            )  # fmt: skip
        return httpx.Response(200, json=_reply(text="after the wait"))

    provider = Provider(handler)
    gw = _gateway(
        provider, llm_max_retries=0,
        llm_open_chain="groq:openai/gpt-oss-120b,groq:openai/gpt-oss-20b",
    )  # fmt: skip
    resp = gw.create_message(agent="scout", system="s", messages=[{"role": "user", "content": "x"}])
    assert resp.content[0]["text"] == "after the wait"
    assert len(slept) == 1 and 20 < slept[0] < 25
    assert len(provider.requests) == 3


def test_a_long_limit_still_fails_fast_without_waiting(monkeypatch) -> None:
    from backend import llm_open

    slept: list[float] = []
    monkeypatch.setattr(llm_open, "_sleep", slept.append)
    provider = Provider(
        lambda u, b, n: httpx.Response(
            429, headers={"retry-after": "3600"}, json={"error": {"message": "limit"}}
        )
    )
    gw = _gateway(provider, llm_max_retries=0, llm_open_chain="groq:openai/gpt-oss-120b")
    with pytest.raises(LLMError):
        gw.create_message(agent="scout", system="s", messages=[{"role": "user", "content": "x"}])
    assert slept == [] and len(provider.requests) == 1


def test_every_provider_limited_is_a_retryable_unavailable() -> None:
    provider = Provider(lambda u, b, n: httpx.Response(429, json={"error": {"message": "limit"}}))
    gw = _gateway(provider, llm_max_retries=0)
    with pytest.raises(LLMError) as e:
        gw.create_message(agent="scout", system="s", messages=[{"role": "user", "content": "x"}])
    assert e.value.code is ErrorCode.LLM_UNAVAILABLE and "every free model" in str(e.value)


def test_secrets_are_redacted_before_reaching_the_free_provider() -> None:
    seen: list[str] = []

    def handler(url: str, body: dict[str, Any], n: int) -> httpx.Response:
        seen.append(json.dumps(body))
        return httpx.Response(200, json=_reply(text="fine"))

    gw = _gateway(Provider(handler))
    leaked = "AKIAIOSFODNN7EXAMPLE"
    gw.create_message(
        agent="scout", system="s", messages=[{"role": "user", "content": f"key={leaked}"}]
    )
    assert seen and leaked not in seen[0] and "REDACTED" in seen[0]


def test_bad_request_is_not_retried_and_malformed_tool_call_is() -> None:
    calls = {"n": 0}

    def handler(url: str, body: dict[str, Any], n: int) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(400, json={"error": {"code": "tool_use_failed"}})
        return httpx.Response(200, json=_reply(text="second sample"))

    gw = _gateway(Provider(handler), openrouter_api_key=None)
    gw.sleep = lambda s: None
    resp = gw.create_message(agent="scout", system="s", messages=[{"role": "user", "content": "x"}])
    assert resp.content[0]["text"] == "second sample"

    gw2 = _gateway(Provider(lambda u, b, n: httpx.Response(400, json={"error": "bad"})))
    with pytest.raises(LLMError) as e:
        gw2.create_message(agent="scout", system="s", messages=[{"role": "user", "content": "x"}])
    assert e.value.code is ErrorCode.SCHEMA_INVALID


def test_unparseable_tool_arguments_reach_the_model_as_a_validation_error() -> None:
    def handler(url: str, body: dict[str, Any], n: int) -> httpx.Response:
        if n == 1:
            bad = _reply(calls=[("c1", "submit_result", {})])
            bad["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"] = "{not json"
            return httpx.Response(200, json=bad)
        assert "SCHEMA_INVALID" in body["messages"][-1]["content"]
        return httpx.Response(200, json=_reply(calls=[
            ("c2", "submit_result", {"vulnerable": False, "reason": "owner checked"})]))  # fmt: skip

    gw = _gateway(Provider(handler))
    result = gw.run_tool_loop(
        agent="scout", system="s", user_content="go", tools=[], output_model=Verdict
    )
    assert result.final.vulnerable is False


def test_mode_keys_and_chain_parsing() -> None:
    assert llm_mode(_settings()) == "live"
    none = _settings(groq_api_key=None, openrouter_api_key=None)
    assert llm_mode(none) == "unavailable"
    with pytest.raises(LLMError) as e:
        build_gateway(settings=none)
    assert e.value.code is ErrorCode.LLM_UNAVAILABLE and "GROQ_API_KEY" in str(e.value)
    # Only providers with a key are in the chain; Claude stays the default provider.
    only_or = OpenChainTransport(_settings(groq_api_key=None))
    assert [c.label for c in only_or._chain] == [
        "openrouter:z-ai/glm-5.3:free",
        "openrouter:nvidia/nemotron-3-ultra-550b-a55b:free",
        "openrouter:prime-intellect/intellect-4:free",
    ]
    assert Settings(_env_file=None).llm_provider == "anthropic"
    assert [c.label for c in parse_chain("groq:a/b, cerebras:c")] == ["groq:a/b", "cerebras:c"]
    with pytest.raises(ValueError):
        parse_chain("somewhere:model")
    assert cost_usd("open:groq:openai/gpt-oss-120b", {"input_tokens": 10**6}) == 0.0


@pytest.mark.skipif(
    os.environ.get("RUN_LIVE_LLM_EVAL") != "1"
    or not (os.environ.get("GROQ_API_KEY") or os.environ.get("OPENROUTER_API_KEY")),
    reason="live free-model smoke is opt-in: RUN_LIVE_LLM_EVAL=1 and GROQ_API_KEY/OPENROUTER_API_KEY",
)
def test_live_open_tool_loop() -> None:
    """Real free-model call with a real tool round-trip. Never runs in CI."""
    s = Settings(
        _env_file=None,
        llm_provider="open",
        groq_api_key=os.environ.get("GROQ_API_KEY"),
        openrouter_api_key=os.environ.get("OPENROUTER_API_KEY"),
    )
    gw = build_gateway(settings=s)
    src = "def get_invoice(invoice_id, user):\n    return INVOICES[invoice_id]  # no owner check\n"
    result = gw.run_tool_loop(
        agent="scout",
        system="You review tiny Python snippets for authorization flaws.",
        user_content="Use read_file on app/invoices.py, then submit whether it lets a user read another user's invoice.",
        tools=[Tool("read_file", "Read a file", ReadFile, lambda i: src)],
        output_model=Verdict,
        max_turns=6,
    )
    assert result.final.vulnerable is True
    print(f"LIVE model={result.model} turns={result.turns} usage={result.usage.model_dump()}")


def test_openrouter_alone_runs_a_tool_loop_and_moves_past_a_model_without_endpoints() -> None:
    """No GROQ_API_KEY: only OpenRouter models are tried. A model whose free endpoints all
    keep or train on prompts answers 404 under data_collection=deny; the next one serves."""
    files = {"app/invoices.py": "def get_invoice(id, user): return db.get(id)"}

    def handler(url: str, body: dict[str, Any], n: int) -> httpx.Response:
        assert url == OPENROUTER and body["provider"] == {"data_collection": "deny"}
        if body["model"] == "z-ai/glm-5.3:free":
            return httpx.Response(
                404, json={"error": {"message": "No endpoints found matching your data policy"}}
            )
        assert body["model"] == "nvidia/nemotron-3-ultra-550b-a55b:free"
        if body["messages"][-1]["role"] != "tool":
            return httpx.Response(
                200, json=_reply(calls=[("c1", "read_file", {"path": "app/invoices.py"})])
            )
        return httpx.Response(200, json=_reply(calls=[
            ("c2", "submit_result", {"vulnerable": True, "reason": "no owner check"})]))  # fmt: skip

    provider = Provider(handler)
    gw = _gateway(provider, groq_api_key=None)
    result = gw.run_tool_loop(
        agent="scout",
        system="You are Scout.",
        user_content="Inspect app/invoices.py",
        tools=[Tool("read_file", "Read a repository file", ReadFile, lambda i: files[i.path])],
        output_model=Verdict,
    )
    assert result.final.vulnerable is True
    assert result.model == "open:openrouter:nvidia/nemotron-3-ultra-550b-a55b:free"
    models = [b["model"] for _, b, _ in provider.requests]
    # GLM is tried once, then benched; Groq is never called without its key.
    assert models.count("z-ai/glm-5.3:free") == 1 and all("gpt-oss" not in m for m in models)


def test_openrouter_daily_cap_benches_every_free_model_on_that_key() -> None:
    import time as _time

    reset_ms = str(int((_time.time() + 3600) * 1000))

    def handler(url: str, body: dict[str, Any], n: int) -> httpx.Response:
        if url == OPENROUTER:
            return httpx.Response(
                429,
                headers={"x-ratelimit-reset": reset_ms},
                json={"error": {"message": "Rate limit exceeded: free-models-per-day"}},
            )
        return httpx.Response(200, json=_reply(text="groq answered"))

    provider = Provider(handler)
    gw = _gateway(provider, llm_open_chain="openrouter:z-ai/glm-5.3:free,"
                  "openrouter:prime-intellect/intellect-4:free,groq:openai/gpt-oss-20b")  # fmt: skip
    resp = gw.create_message(agent="scout", system="s", messages=[{"role": "user", "content": "x"}])
    assert resp.content[0]["text"] == "groq answered"
    # One request spent on the capped key, not one per free model.
    assert [u for u, _, _ in provider.requests] == [OPENROUTER, GROQ]
    left = OpenChainTransport._benched_until["openrouter:prime-intellect/intellect-4:free"]
    assert 3000 < left - _time.monotonic() <= 3700


def test_prompt_training_stays_denied_unless_the_owner_allows_it():
    entry = parse_chain("openrouter:z-ai/glm-5.3:free")[0]
    request = {"model": "m", "max_tokens": 100, "messages": [{"role": "user", "content": "hi"}]}
    assert to_openai_request(request, entry, 1000)["provider"] == {"data_collection": "deny"}
    allowed = to_openai_request(request, entry, 1000, allow_training=True)
    assert allowed["provider"] == {"data_collection": "allow"}


def test_a_cerebras_key_puts_cerebras_gpt_oss_first_with_openrouter_behind_it():
    from backend.llm_open import configured_chain

    settings = Settings(cerebras_api_key="csk-test", openrouter_api_key="sk-or-test")
    labels = [f"{e.provider}:{e.model}" for e in configured_chain(settings)]
    assert labels[0] == "cerebras:gpt-oss-120b"
    assert labels[1] == "openrouter:z-ai/glm-5.3:free"
