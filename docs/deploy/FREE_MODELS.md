# Running Ari on free open-weight models

Ari's agents normally run on Claude (`LLM_PROVIDER=anthropic`). With `LLM_PROVIDER=open`,
the same gateway (`backend/backend/llm.py`) sends every agent call to a free hosted
open-weight model instead, through `backend/backend/llm_open.py`. Redaction, the tool
allowlist, the token budget and the result validation are the same either way. Claude
comes back by setting `LLM_PROVIDER=anthropic` once the account has credits.

## Setup (Railway, service ari-ai)

1. Make a free GroqCloud account at console.groq.com. No card is needed. Create an API key.
2. In Railway, add these variables to `ari-ai`:
   - `GROQ_API_KEY`: the key. Put it in Railway only, never in chat or the repo.
   - `LLM_PROVIDER=open`
3. Optional backup for when Groq's daily limit runs out: make an openrouter.ai account,
   create a key, and add it as `OPENROUTER_API_KEY`.
4. Redeploy. The boot log says
   `LLM_PROVIDER=open: agents run on free open-weight models (...)`, and
   `/api/v1/ops/diagnostics` shows `llm.model` as `open:groq:openai/gpt-oss-120b`.

## The chain

`LLM_OPEN_CHAIN` lists `provider:model` entries in the order they are tried. The default is:

| Order | Entry | Why |
|---|---|---|
| 1 | `groq:openai/gpt-oss-120b` | Strongest free model with reliable tool calling. Groq's free plan needs no card, and per its services agreement Groq does not train on inputs or outputs. |
| 2 | `openrouter:openai/gpt-oss-120b:free` | Backup when Groq's daily limit runs out. Ari asks OpenRouter for `data_collection: deny`, so it never routes to an upstream that stores or trains on prompts. If none qualifies, the call fails over to the next entry. |
| 3 | `groq:openai/gpt-oss-20b` | Last resort. Groq's limits are per model, so this still answers when 120b is spent. |

- Entries without a key are skipped.
- An entry that answers 429 (rate or daily limit) is benched until its `retry-after`, up to 6 hours.
- An entry that answers 5xx, 404 (model left the free tier) or 413 (too many tokens per minute) is benched briefly.
- If every entry is benched, the call fails as `LLM_UNAVAILABLE`, and the gateway retries with backoff.

Free calls cost $0 in Ari's ledger. `LLM_MAX_TOKENS_PER_ASSESSMENT` still caps each check.

## Limits to expect (free tiers, late 2026)

Third-party guides list these limits. Groq and OpenRouter change them often, so check their own pages.

- **Groq `gpt-oss-120b`:** about 30 requests a minute, 1,000 a day, 8,000 tokens a minute and 200,000 tokens a day.
  - The tokens-per-day cap binds first. Expect a handful of full checks a day before the chain moves on.
- **OpenRouter free models:** 20 requests a minute, and 50 a day until the account has bought $10 of credit, then 1,000 a day.

## Quality

gpt-oss-120b is strong but below Claude on code repair; it scores around 62% on SWE-bench Verified. Findings from the deterministic rules don't depend on the model. Fix it still proves every fix on a throwaway database, so a weaker draft fails proof rather than shipping. This is a testing-phase setup, not the production model.
