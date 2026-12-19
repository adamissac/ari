# Running Ari on free open-weight models

Ari's agents normally run on Claude (`LLM_PROVIDER=anthropic`). With `LLM_PROVIDER=open`,
the same gateway (`backend/backend/llm.py`) sends every agent call to a free hosted
open-weight model instead, through `backend/backend/llm_open.py`. Redaction, the tool
allowlist, the token budget and the result validation are the same either way. Claude
comes back by setting `LLM_PROVIDER=anthropic` once the account has credits.

## Setup (Railway, service ari-ai)

OpenRouter alone is enough; Groq is optional.

1. Make a free account at openrouter.ai and create an API key.
2. In openrouter.ai, under Settings → Privacy, leave the options that allow providers to train
   on or keep prompts **off**. Ari also asks every request for `data_collection: deny`.
3. In Railway, add these variables to `ari-ai`:
   - `OPENROUTER_API_KEY`: the key. Put it in Railway only, never in chat or the repo.
   - `LLM_PROVIDER=open`
4. Recommended: a Cerebras key as `CEREBRAS_API_KEY` puts Cerebras's gpt-oss-120b first
   (see "Cerebras" below). Optional: a GroqCloud key as `GROQ_API_KEY`.
5. Redeploy. The boot log says
   `LLM_PROVIDER=open: agents run on free open-weight models (...)`, and
   `/api/v1/ops/diagnostics` shows `llm.model`.

## Cerebras

As of late 2026 Cerebras has no always-free tier: a new account gets a one-time $5 trial
credit (good for 30 days) after adding a payment method. Ari's calls draw on that credit.
Trial limits for gpt-oss-120b are about 5 requests a minute and 1M tokens a day. A 429
benches Cerebras until its reset and the chain moves to OpenRouter.

1. Sign up at cloud.cerebras.ai and add a payment method to receive the trial credit.
2. Create an API key under API Keys.
3. In Railway, on `ari-ai`, add `CEREBRAS_API_KEY` (keep `LLM_PROVIDER=open`). Do not set
   `LLM_OPEN_CHAIN` unless you want a different order.

## The chain

`LLM_OPEN_CHAIN` lists `provider:model` entries in the order they are tried. Entries whose
provider has no key are skipped, so with only `OPENROUTER_API_KEY` the chain starts at GLM 5.3.

| Order | Entry | Why |
|---|---|---|
| 1 | `cerebras:gpt-oss-120b` | Used only with a Cerebras key. Tool calling (one call per turn), 131k context, no training on prompts. |
| 1b | `groq:openai/gpt-oss-120b` | Used only with a Groq key. No card needed, and no training on inputs per Groq's terms. |
| 2 | `openrouter:z-ai/glm-5.3:free` | Z.ai's model built for software engineering and long agent tasks. Free on OpenRouter with tool calling and a 1M-token context. |
| 3 | `openrouter:nvidia/nemotron-3-ultra-550b-a55b:free` | NVIDIA's largest open reasoning model, with tool calling. |
| 4 | `openrouter:prime-intellect/intellect-4:free` | An agentic model built on DeepSeek V4 Flash, with tool calling. |
| 5 | `groq:openai/gpt-oss-20b` | Last resort when a Groq key is set. Groq's limits are per model. |

These were checked against OpenRouter's model list on 2026-12-19. OpenRouter's free
`gpt-oss-120b` is gone.

Every OpenRouter request carries `provider.data_collection=deny`. A model whose free hosts
all keep or train on prompts answers 404 ("No endpoints found matching your data policy"),
gets benched for 6 hours, and the next model is tried.

Fallback rules:
- A 429 is benched until the provider's reset time. OpenRouter's daily free cap covers every free model on the key, so that 429 benches all OpenRouter entries at once.
- A 5xx or 413 is benched briefly.
- When everything is benched, the call fails as `LLM_UNAVAILABLE`, and the gateway retries with backoff.

Free calls cost $0 in Ari's ledger. `LLM_MAX_TOKENS_PER_ASSESSMENT` still caps each check.

## Limits to expect (free tiers, late 2026)

Third-party guides list these limits. Groq and OpenRouter change them often, so check their own pages.

- **Groq `gpt-oss-120b`:** about 30 requests a minute, 1,000 a day, 8,000 tokens a minute and 200,000 tokens a day.
  - The tokens-per-day cap binds first. Expect a handful of full checks a day before the chain moves on.
- **OpenRouter free models:** 20 requests a minute, and 50 a day for the whole key until the account has bought $10 of credit, then 1,000 a day.
  - One full check makes many model calls (each agent turn is one), so 50 a day is about one check.
  - Buying the $10 of credit is Adam's call.

## What the first live run showed (2026-12-19)

With only `OPENROUTER_API_KEY` and the default privacy setting, no free model answered:

- `z-ai/glm-5.3:free` returned 429 "temporarily rate-limited upstream" (a shared pool,
  not this key's limit) on every try.
- `nvidia/nemotron-3-ultra-550b-a55b:free` and `prime-intellect/intellect-4:free`
  returned 404 "No endpoints found matching your data policy (Free model training)":
  their only free endpoints may train on prompts, and Ari refuses those.

The PR review then posts and says the check is incomplete. The deterministic config
checks still run. To get the AI step working, the owner has three options:

1. Buy $10 of OpenRouter credit (raises the free cap to 1000/day and usually gets past
   the shared-pool 429s), or point the chain at a cheap paid model.
2. For test repos only: set `LLM_OPEN_ALLOW_PROMPT_TRAINING=true` in Railway and turn
   on "free model training" in OpenRouter's privacy settings. Prompts (the repo's
   code) may then be logged or used for training by the model host.
3. Add a Groq or Cerebras key (both keep prompts private on their free tiers).

## Quality

These free models are below Claude on code repair. Findings from the deterministic rules don't depend on the model. Fix it still proves every fix on a throwaway database, so a weaker draft fails proof rather than shipping. This is a testing-phase setup, not the production model.
