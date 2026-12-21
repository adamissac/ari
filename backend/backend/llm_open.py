"""Free hosted open-weight models behind the LLM gateway (``LLM_PROVIDER=open``).

The gateway and every agent speak Anthropic Messages shapes (content blocks, ``tool_use``,
``tool_result``). ``OpenChainTransport`` translates one such request to an OpenAI-compatible
``/chat/completions`` call, translates the answer back, and walks ``LLM_OPEN_CHAIN`` in order:
a provider with no key is skipped, and one that answers with a rate or daily limit, a
server error or no connection is benched until its limit resets while the next is tried.

Safety properties do not change with the provider: the gateway redacts every request
before it reaches a transport, enforces the tool allowlist and the token budget, and
validates the structured result. Nothing here sends a request to a provider that has no
key, and OpenRouter requests forbid routing to an upstream that keeps or trains on data.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx

from backend.llm import LLMError, ProviderResponse
from backend.redaction import redact
from backend.settings import Settings
from shared.errors import ErrorCode

log = logging.getLogger(__name__)

# Provider name -> (OpenAI-compatible base URL, Settings attribute holding its key).
PROVIDERS: dict[str, tuple[str, str]] = {
    "groq": ("https://api.groq.com/openai/v1", "groq_api_key"),
    "openrouter": ("https://openrouter.ai/api/v1", "openrouter_api_key"),
    "cerebras": ("https://api.cerebras.ai/v1", "cerebras_api_key"),
}

# Every model in a chain is a free tier: charged at $0 so the USD budget never trips on a
# free call. The token budget (LLM_MAX_TOKENS_PER_ASSESSMENT) still applies in full.
OPEN_MODEL_PREFIX = "open:"

_STOP = {
    "stop": "end_turn",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "length": "max_tokens",
    "content_filter": "refusal",
}
_EFFORT = {"low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"}
_BENCH_DEFAULT_S = 60.0
_BENCH_MAX_S = 6 * 3600.0
# When every entry is benched but one frees up soon (Groq's per-minute token cap says "try
# again in 21.7s"), wait for it rather than fail the agent: at most this long per wait, and
# at most _WAIT_BUDGET_S in one call. Longer limits (daily caps) still fail fast.
_WAIT_MAX_S = 35.0
_WAIT_BUDGET_S = 100.0


def _sleep(seconds: float) -> None:  # a seam for tests
    time.sleep(seconds)


@dataclass(frozen=True)
class ChainEntry:
    provider: str
    model: str

    @property
    def label(self) -> str:
        return f"{self.provider}:{self.model}"


def parse_chain(spec: str) -> list[ChainEntry]:
    """``"groq:openai/gpt-oss-120b,openrouter:x/y:free"`` -> entries; unknown providers fail."""
    out: list[ChainEntry] = []
    for item in filter(None, (p.strip() for p in spec.split(","))):
        provider, _, model = item.partition(":")
        provider = provider.strip().lower()
        if provider not in PROVIDERS or not model.strip():
            raise ValueError(
                f"LLM_OPEN_CHAIN entry {item!r}: use <groq|openrouter|cerebras>:<model>"
            )
        out.append(ChainEntry(provider, model.strip()))
    return out


def _key(settings: Settings, provider: str) -> str:
    secret = getattr(settings, PROVIDERS[provider][1], None)
    value = secret.get_secret_value() if secret is not None else ""
    return "" if value in ("", "replace-me") else value


def configured_chain(settings: Settings) -> list[ChainEntry]:
    """Chain entries whose provider has a key, in order."""
    return [e for e in parse_chain(settings.llm_open_chain) if _key(settings, e.provider)]


# ------------------------------------------------------------------ request translation


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts: list[str] = []
    for block in content or []:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text", "")))
        elif isinstance(block, dict):
            parts.append(json.dumps(block, default=str))
        else:
            parts.append(str(block))
    return "\n".join(p for p in parts if p)


def to_openai_messages(system: Any, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    sys_text = _text_of(system)
    if sys_text:
        out.append({"role": "system", "content": sys_text})
    for m in messages:
        role, content = m.get("role"), m.get("content")
        if isinstance(content, str):
            out.append({"role": role, "content": content})
            continue
        blocks = [b for b in content or [] if isinstance(b, dict)]
        if role == "assistant":
            text = "\n".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text")
            calls = [
                {
                    "id": b["id"],
                    "type": "function",
                    "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {})},
                }
                for b in blocks
                if b.get("type") == "tool_use"
            ]
            msg: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            if text or calls:
                out.append(msg)
            continue
        # User turn: tool results become "tool" messages (they must follow the assistant's
        # tool calls directly); any other text follows them as one user message.
        rest: list[str] = []
        for b in blocks:
            if b.get("type") == "tool_result":
                body = _text_of(b.get("content"))
                if b.get("is_error"):
                    body = f"ERROR: {body}"
                out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": body})
            elif b.get("type") == "text":
                rest.append(str(b.get("text", "")))
            else:
                rest.append(json.dumps(b, default=str))
        if rest:
            out.append({"role": "user", "content": "\n".join(rest)})
    return out


def to_openai_request(
    request: dict[str, Any], entry: ChainEntry, max_out: int, allow_training: bool = False
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": entry.model,
        "messages": to_openai_messages(request.get("system"), request.get("messages") or []),
        "max_tokens": min(int(request.get("max_tokens") or max_out), max_out),
    }
    tools = request.get("tools") or []
    if tools:
        body["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
                },
            }
            for t in tools
        ]
        body["tool_choice"] = "auto"
    effort = (request.get("output_config") or {}).get("effort")
    if "gpt-oss" in entry.model and effort:
        body["reasoning_effort"] = _EFFORT.get(str(effort), "medium")
    if entry.provider == "openrouter":
        # Never route to an upstream that stores or trains on prompts (customers' code),
        # unless the owner turned that off for test-only repositories.
        body["provider"] = {"data_collection": "allow" if allow_training else "deny"}
    return body


# ----------------------------------------------------------------- response translation


def from_openai_response(data: dict[str, Any], entry: ChainEntry) -> ProviderResponse:
    choices = data.get("choices") or []
    if not choices:
        raise LLMError(
            ErrorCode.LLM_UNAVAILABLE, f"{entry.label} returned no choices", retryable=True
        )
    choice = choices[0]
    msg = choice.get("message") or {}
    content: list[dict[str, Any]] = []
    if msg.get("content"):
        content.append({"type": "text", "text": str(msg["content"])})
    for call in msg.get("tool_calls") or []:
        fn = call.get("function") or {}
        raw = fn.get("arguments") or "{}"
        try:
            args = json.loads(raw) if isinstance(raw, str) else dict(raw)
            if not isinstance(args, dict):
                raise ValueError("arguments are not an object")
        except (ValueError, TypeError):
            # Keep the call so the gateway answers the model with a validation error it
            # can correct, instead of failing the whole run.
            args = {"_invalid_arguments": str(raw)[:2000]}
        content.append(
            {
                "type": "tool_use",
                "id": str(call.get("id") or f"call_{len(content)}"),
                "name": str(fn.get("name", "")),
                "input": args,
            }
        )
    finish = str(choice.get("finish_reason") or "stop")
    stop = _STOP.get(finish, "end_turn")
    if stop == "end_turn" and any(b["type"] == "tool_use" for b in content):
        stop = "tool_use"
    u = data.get("usage") or {}
    return ProviderResponse(
        id=str(data.get("id") or ""),
        model=f"{OPEN_MODEL_PREFIX}{entry.label}",
        content=content,
        stop_reason=stop,
        usage={
            "input_tokens": int(u.get("prompt_tokens") or 0),
            "output_tokens": int(u.get("completion_tokens") or 0),
        },
        stop_details={"category": "content_filter"} if stop == "refusal" else None,
    )


# ---------------------------------------------------------------------- the transport


def _account_wide(provider: str, body: str) -> bool:
    """A limit that covers every model on the key, so trying a sibling only wastes a request.

    Only OpenRouter has one: its free-request cap counts every ``:free`` model together.
    Groq's limits, the daily ones ("tokens per day (TPD)") included, are per model: a capped
    gpt-oss-120b leaves gpt-oss-20b on the same key fully usable.
    """
    text = body.lower()
    return provider == "openrouter" and (
        "per-day" in text or "per day" in text or "free-models-per" in text
    )


def _retry_after_s(resp: httpx.Response) -> float:
    reset = resp.headers.get("x-ratelimit-reset")  # OpenRouter: reset time, epoch milliseconds
    if reset and reset.isdigit() and len(reset) >= 12:
        return min(_BENCH_MAX_S, max(1.0, int(reset) / 1000 - time.time()))
    for header in ("retry-after", "x-ratelimit-reset-requests", "x-ratelimit-reset-tokens"):
        value = resp.headers.get(header)
        if not value:
            continue
        try:
            return min(_BENCH_MAX_S, max(1.0, float(value)))
        except ValueError:
            # Groq writes durations such as "2m59.56s" or "7.66s".
            total, num = 0.0, ""
            for ch in value:
                if ch.isdigit() or ch == ".":
                    num += ch
                elif ch in "hms" and num:
                    total += float(num) * {"h": 3600, "m": 60, "s": 1}[ch]
                    num = ""
            if total:
                return min(_BENCH_MAX_S, max(1.0, total))
    return _BENCH_DEFAULT_S


class OpenChainTransport:
    """Live transport over free OpenAI-compatible providers, with ordered fallback."""

    mode = "live"
    _bench_lock = threading.Lock()
    _benched_until: dict[str, float] = {}  # shared by every gateway in the process

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        self._settings = settings
        self._chain = configured_chain(settings)
        if not self._chain:
            raise LLMError(
                ErrorCode.LLM_UNAVAILABLE,
                "LLM_PROVIDER=open but no provider in LLM_OPEN_CHAIN has a key "
                "(set GROQ_API_KEY or OPENROUTER_API_KEY)",
            )
        self._client = client or httpx.Client(timeout=settings.llm_request_timeout_s)
        self._max_out = settings.llm_open_max_output_tokens

    @classmethod
    def _bench(cls, label: str, seconds: float) -> None:
        with cls._bench_lock:
            cls._benched_until[label] = time.monotonic() + seconds

    def _bench_provider(self, provider: str, seconds: float) -> None:
        for e in self._chain:
            if e.provider == provider:
                self._bench(e.label, seconds)

    @classmethod
    def _available(cls, label: str) -> bool:
        with cls._bench_lock:
            return cls._benched_until.get(label, 0.0) <= time.monotonic()

    def _soonest_free_in(self) -> float:
        """Seconds until the first benched entry of this chain is usable again."""
        now = time.monotonic()
        with self._bench_lock:
            waits = [self._benched_until.get(e.label, 0.0) - now for e in self._chain]
        return max(0.0, min(waits)) if waits else 0.0

    def create(self, request: dict[str, Any]) -> ProviderResponse:
        timeout = request.get("_timeout_s") or self._settings.llm_request_timeout_s
        tried: list[str] = []
        last: LLMError | None = None
        waited = 0.0
        first_pass = True
        while True:
            entries = [e for e in self._chain if self._available(e.label)]
            if not entries and first_pass:
                entries = self._chain[:1]
            first_pass = False
            for i, entry in enumerate(entries):
                if i and not self._available(entry.label):
                    continue  # benched by an earlier answer in this same call (e.g. a daily cap)
                tried.append(entry.label)
                try:
                    return self._call(entry, request, float(timeout))
                except LLMError as e:
                    last = e
                    if not e.retryable:
                        raise
                    continue
            wait = self._soonest_free_in()
            # Nothing benched (e.g. a malformed tool call) means nothing to wait for.
            if wait <= 0.0 or wait > _WAIT_MAX_S or waited + wait > _WAIT_BUDGET_S:
                break
            # A short per-minute limit: the provider named when it frees up, so wait for it.
            log.info("Every free model is briefly limited; waiting %.1fs for the first", wait)
            _sleep(wait + 0.5)
            waited += wait + 0.5
        raise LLMError(
            ErrorCode.LLM_UNAVAILABLE,
            f"every free model is at its limit or down (tried {', '.join(tried)}): {last}",
            retryable=True,
        )

    def _call(self, entry: ChainEntry, request: dict[str, Any], timeout: float) -> ProviderResponse:
        base, _ = PROVIDERS[entry.provider]
        headers = {"Authorization": f"Bearer {_key(self._settings, entry.provider)}"}
        if entry.provider == "openrouter":
            headers["X-Title"] = "Ari"
        body = to_openai_request(
            request, entry, self._max_out, self._settings.llm_open_allow_prompt_training
        )
        try:
            resp = self._client.post(
                f"{base}/chat/completions", json=body, headers=headers, timeout=timeout
            )
        except httpx.HTTPError as e:
            self._bench(entry.label, 30.0)
            raise LLMError(
                ErrorCode.LLM_UNAVAILABLE, f"{entry.label} connection error", retryable=True
            ) from e
        if resp.status_code == 200:
            try:
                return from_openai_response(resp.json(), entry)
            except ValueError as e:
                self._bench(entry.label, 30.0)
                raise LLMError(
                    ErrorCode.LLM_UNAVAILABLE, f"{entry.label} sent unreadable JSON", retryable=True
                ) from e
        reason = redact(resp.text)[:500]
        log.warning(
            "Free model rejected a request (%s, status=%s): %s",
            entry.label,
            resp.status_code,
            reason,
        )
        if resp.status_code in (401, 403):
            # A bad or revoked key: every model behind that key is out; try the next provider.
            self._bench_provider(entry.provider, _BENCH_MAX_S)
            raise LLMError(
                ErrorCode.LLM_UNAVAILABLE,
                f"{entry.label} key rejected ({resp.status_code})",
                retryable=True,
            )
        if resp.status_code in (404, 408, 409, 413, 429) or resp.status_code >= 500:
            # 404: the model left the free tier; 413: request over this model's per-minute
            # token limit. Either way the next entry may still serve it.
            seconds = _retry_after_s(resp) if resp.status_code == 429 else 60.0
            if resp.status_code == 404:
                seconds = _BENCH_MAX_S
            if resp.status_code == 429 and _account_wide(entry.provider, resp.text):
                # OpenRouter's daily free-request cap covers every free model on the key:
                # trying the next free model there would only spend another request.
                self._bench_provider(entry.provider, seconds)
            else:
                self._bench(entry.label, seconds)
            raise LLMError(
                ErrorCode.LLM_UNAVAILABLE,
                f"{entry.label} unavailable ({resp.status_code})",
                retryable=True,
            )
        if "tool_use_failed" in resp.text or "Failed to call a function" in resp.text:
            # Groq answers 400 when the model wrote a malformed tool call: a fresh sample of
            # the same request usually succeeds, so the gateway's retry may try again.
            raise LLMError(
                ErrorCode.LLM_UNAVAILABLE,
                f"{entry.label} wrote a malformed tool call",
                retryable=True,
            )
        raise LLMError(
            ErrorCode.SCHEMA_INVALID, f"{entry.label} rejected the request: {reason}"[:500]
        )
