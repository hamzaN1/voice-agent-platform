# voice-agent-platform

[![CI](https://github.com/hamzaN1/voice-agent-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/hamzaN1/voice-agent-platform/actions/workflows/ci.yml)

A self-hosted, multi-tenant platform for AI phone agents ("Virtual Employees")
that answer a business's real phone line. Calls come in over SIP to
**Asterisk 22**, stream through a **custom AudioSocket transport** into a
**Pipecat** pipeline (Deepgram streaming STT → Claude with tools → Deepgram
TTS), and the agent books appointments, answers from the business's own
documents, takes messages and transfers to humans. Owners build and test
agents in a Next.js app, and every agent can be checked by **simulated
callers** before it goes live.

Personal portfolio project, built solo. The businesses, people and phone
numbers in it are fictional.

## Highlights

- **Telephony from the wire up.** Asterisk 22.11 compiled from source in
  Docker, a dialplan that hands each call to the agent, and an AudioSocket
  transport for Pipecat that I wrote because Pipecat 1.18 doesn't ship one
  ([`src/vap/audiosocket/`](src/vap/audiosocket/)).
- **Evals built in.** Scripted or LLM-played callers run against the real
  tool runtime, in text or over a real SIP call. A "promise check" fails any
  call where the agent says "you're booked" without a successful booking
  tool call, and a publish gate can block releases until a suite passes.
- **Measured, not assumed.** Word error rate of local Whisper on 8 kHz phone
  audio played through the real SIP path, and retrieval recall for the
  knowledge base. Numbers that need paid API keys are marked as pending.
- **Multi-tenant by design.** Workspace isolation in the API and in Postgres
  row-level security underneath, so a query that forgets its tenant filter
  still can't leak another tenant's rows.
- **Tested without API keys.** 132 Python tests (fake STT, LLM and TTS built
  on Pipecat's base classes drive full calls), Vitest and Playwright for the
  web app, and CI that boots the Asterisk image and checks its config.

## Demo

<!-- TODO(hamzaN1): add a short screen recording or GIF of a phone call here,
     e.g. docs/demo.gif, or a link to a hosted video. -->
> **Demo recording coming soon.** A short call to a published employee,
> with the transcript and latency streaming into the browser.

Screenshots from the running stack (fictional business):

| | |
|---|---|
| ![Skills: transfer targets and press 0](docs/screenshots/employee-skills.png) | ![Rules: guardrails, after hours, call length, silence](docs/screenshots/employee-rules.png) |
| Skills: transfer targets, "press 0" and how long a transfer rings before the caller comes back | Rules: guardrails, after-hours handling, time limit and silence check-in |
| ![The compiled prompt](docs/screenshots/employee-prompt.png) | ![Phone numbers and the workspace SIP trunk](docs/screenshots/settings-phone.png) |
| The prompt compiled from the employee's config, exactly as the model sees it | Settings → Phone: numbers mapped to employees, and the workspace's own SIP trunk |

More in [`docs/screenshots/`](docs/screenshots/).

## What it does

1. **Describe the business**: hours, services, booking rules, FAQs, or
   import them from the business's website (Claude drafts a profile with
   citations to the crawled pages).
2. **Create an employee** from one of five roles (receptionist, appointment
   setter, lead qualifier, after-hours, support) and adjust its persona,
   skills and rules.
3. **Test it** in the browser over WebRTC, or with simulated callers.
4. **Publish** a version to a phone extension or a carrier number.
5. **Review calls**: transcripts, per-turn latency, tool calls, stereo
   recordings, post-call summary and QA score, and signed webhooks to other
   systems.

## Architecture

```mermaid
flowchart LR
    caller["Caller<br/>softphone or SIP trunk"] -- "SIP + RTP (G.711 µ-law)" --> ast["Asterisk 22.11<br/>PJSIP + dialplan"]

    subgraph voice["Voice runtime (Python)"]
      http["HTTP: call-start / call-next /<br/>transfer-failed / call-end"]
      sock["AudioSocket server<br/>(custom Pipecat transport)"]
      pipe["Pipecat pipeline<br/>Silero VAD + Smart Turn v3<br/>STT → LLM + tools → TTS"]
      lat["Per-turn latency observer"]
    end

    ast -- "func_curl" --> http
    ast -- "AudioSocket over TCP<br/>8 kHz, 20 ms frames" --> sock
    sock <--> pipe
    pipe --> lat
    pipe <--> cloud["Deepgram STT / TTS<br/>Claude (other LLMs pluggable)"]

    browser["Next.js web app"] -- "/api" --> api["FastAPI control plane"]
    browser -- "WebRTC test calls" --> pipe
    api --> worker["arq worker<br/>crawls, simulations, analysis,<br/>webhooks, trunks"]

    pipe --> pg[("Postgres with RLS")]
    lat --> pg
    api --> pg
    pipe -- "search_knowledge" --> qd[("Qdrant")]
    worker --> qd
    api <--> df[("Dragonfly<br/>sessions, cache, jobs, SSE")]
    worker -- "ARI: reload trunks" --> ast
```

One phone call:

1. A caller dials an extension (`7000–7999`) or a carrier number. The
   dialplan asks the voice runtime (`/asterisk/call-start`) which workspace
   and employee own it, and the runtime loads that employee's **published
   version** and opens a conversation. Unknown or paused numbers get an
   empty answer and a not-in-service message.
2. Asterisk opens an AudioSocket TCP connection carrying the conversation id,
   then 20 ms frames of 8 kHz audio, keypad presses and hang-up.
3. The employee greets the caller from TTS (no LLM round trip), then listens.
   Silero VAD handles barge-in, Smart Turn v3 decides when the caller has
   finished, and the LLM replies and calls tools (availability, booking,
   messages, leads, knowledge search, transfer).
4. Turns, transcript and tool calls are saved as they happen and streamed to
   the browser. On hang-up the dialplan asks `/asterisk/call-next` whether to
   end the call or transfer it, and an unanswered transfer comes back to the
   same conversation.

## Key engineering decisions

- **AudioSocket instead of ARI + externalMedia.** One TCP connection per call
  carries audio, DTMF and hang-up, with no RTP parsing, jitter buffer or UDP
  port allocation. The dialplan stays in charge, so transfers are plain
  dialplan rather than an ARI state machine. AudioSocket has no flow control,
  so the transport paces output to one 20 ms frame every 20 ms on a monotonic
  clock, which also keeps barge-in tight.
- **Keepalive frames.** Asterisk 22 drops an AudioSocket that is silent for
  2 seconds, so the runtime sends silence every half second from the moment
  the socket is accepted, before the pipeline has finished building.
- **8 kHz end to end.** Phone audio arrives at 8 kHz and TTS is requested at
  8 kHz, since the line can't carry more. Whether STT gets 8 kHz or upsampled
  16 kHz audio is a setting, decided by the benchmark below.
- **A prompt compiler, not hand-written prompts.** An employee's config and
  the business profile compile deterministically into a system prompt,
  greeting and tool schemas, snapshot-tested per role. Per-call facts (date,
  caller ID, open or closed) are added at call time, so a published version
  never goes stale.
- **Immutable published versions.** Edits go to a draft. Publishing validates
  the draft and freezes config, profile, prompt and tools into a version that
  can be restored later.
- **Tenant isolation in two layers.** The API returns 404 for workspaces you
  aren't a member of, and the app's database role only sees rows for the
  workspace set on the current transaction.
- **Safe website import.** Every fetch, redirect and `robots.txt` hop is
  resolved and refused if it points at a private or reserved address, and the
  connection is pinned to the checked IP to close the DNS-rebinding window.

The full reasoning, the Docker SIP/RTP networking notes and each phase's
design are in [docs/ENGINEERING.md](docs/ENGINEERING.md).

## Measured results

**STT on phone audio.** Each clip is played through a real loopback SIP call
(G.711 µ-law RTP and AudioSocket), so the model hears exactly what the agent
hears. 163 clips, 2,026 words: LibriSpeech read speech plus synthetic booking
sentences full of names, numbers and times.

| Model (local, CPU) | 16 kHz WER | Phone audio WER | Change |
|---|---|---|---|
| whisper-base.en | 6.2% | 9.6% | +3.3 pts |
| whisper-small.en | 4.4% | 5.0% | +0.6 pts |

Narrowband audio hurts the smaller model much more. Cloud providers
(Deepgram, OpenAI, Gemini) are added by the same script once keys are set.

**Knowledge retrieval.** 30 caller-style questions over 12 clinic documents
([evals/knowledge](evals/knowledge/RESULTS.md)):

| Embedder | Recall@1 | Recall@5 | MRR | Search p50 |
|---|---|---|---|---|
| Lexical hash baseline | 0.33 | 0.67 | 0.47 | 3 ms |
| bge-small-en-v1.5 (local, CPU) | 0.83 | 1.00 | 0.90 | 8 ms |

**Pending API keys:** simulation pass rates on Claude, time to first audio
and barge-in over SIP with Deepgram, and post-call analysis accuracy. The
scripts are in place (`scripts/`, `src/vap/sims/`).

## Tests and evals

| What | Where | Needs |
|---|---|---|
| Unit, API, tenant-isolation and full-pipeline tests (fake STT, LLM, TTS) | `tests/`, `pytest` | Postgres, Dragonfly and Qdrant for the database tests |
| AudioSocket transport against a fake Asterisk over TCP: audio round trip, 20 ms pacing, DTMF, hang-up both ways | `tests/test_transport.py` | nothing |
| Web unit tests and end-to-end flows (build, publish, restore, browser test call) | `apps/web/`, Vitest and Playwright | the API for Playwright |
| Asterisk image boots with the expected endpoints, dialplan and modules | CI job `asterisk-config` | Docker |
| Two-way audio over a real SIP call | `scripts/telephony_check.py` | the running stack |
| Simulated callers, text or SIP mode | `src/vap/sims/`, run from the web app | an Anthropic key |
| STT benchmark and retrieval eval | `scripts/stt_bench.py`, `scripts/knowledge_eval.py` | the `bench` extras |

## Quick start

Needs Docker on Linux (the stack uses host networking for SIP and RTP; see
[docs/ENGINEERING.md](docs/ENGINEERING.md#docker-networking-for-siprtp) for
Docker Desktop).

```bash
cp .env.example .env          # add ANTHROPIC_API_KEY and DEEPGRAM_API_KEY, change the passwords
docker compose up -d --build  # first build compiles Asterisk from source
```

Open http://localhost:3070, sign up and create a workspace. Without keys the
app still runs, and test calls report that providers aren't configured.

Ports avoid the usual defaults: web 3070, API 8700, voice runtime 8701 and
9093, SIP 5070, Postgres 5442, Dragonfly 6389, Qdrant 6343.

To call an employee from a softphone (Linphone, Zoiper), register as user
`6001` with `SOFTPHONE_PASSWORD` from `.env`, server `<host LAN IP>:5070`,
UDP. Publish an employee and dial its extension (the first is **7000**).
**600** is an Asterisk echo test and **601** echoes through the voice
runtime.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e '.[dev]'   # add ,bench for the STT benchmark
docker compose up -d postgres dragonfly qdrant
.venv/bin/alembic upgrade head
.venv/bin/pytest                      # database tests skip if Postgres isn't up
.venv/bin/ruff check . && .venv/bin/ruff format --check .

cd apps/web && npm ci
npm run dev                           # http://localhost:3000, with .venv/bin/vap-api running
npm run lint && npm run typecheck && npm test
npm run e2e                           # Playwright starts its own API and web servers
```

After API changes: `python scripts/export_openapi.py && (cd apps/web && npm run gen:api)`.
CI fails if the committed OpenAPI spec is stale.

## Tech stack

Python 3.11+, Pipecat 1.18, FastAPI, SQLAlchemy and Alembic, Postgres 17,
Qdrant, Dragonfly, arq, fastembed · Asterisk 22.11 (PJSIP, AudioSocket, ARI) ·
Deepgram, Claude (OpenRouter, Gemini, OpenAI and Grok pluggable) · Next.js 16,
React 19, TypeScript, Tailwind, TanStack Query · Docker Compose, GitHub
Actions.

## Project layout

```
src/vap/audiosocket   AudioSocket protocol and Pipecat transport
src/vap/voice         voice runtime: call setup, pipeline, tools, recorder, latency, server
src/vap/telephony     ARI client, loopback SIP calls, workspace trunks → PJSIP config
src/vap/employees     profile and config models, role templates, prompt compiler
src/vap/scheduling    availability and booking against Postgres
src/vap/knowledge     SSRF-safe crawler, parsers, chunker, embedders, Qdrant index
src/vap/sims          scenarios, simulated callers, promise check, text and SIP runners
src/vap/analytics     post-call analysis, QA scoring, dashboard
src/vap/api           FastAPI control plane
src/vap/core          database sessions with RLS, cache, event streams, tokens
src/vap/bench         STT benchmark helpers (G.711, WER)
apps/web              Next.js app, Vitest and Playwright tests
asterisk              Asterisk 22 Dockerfile and config templates
migrations            Alembic migrations, including RLS policies
evals, bench          labelled eval sets and benchmark results
scripts               telephony check, STT benchmark, evals, softphone simulator
docs                  engineering notes, plan, screenshots
```

## Status

Phases 1 to 7 of the [plan](docs/PLAN.md) are done: telephony core, platform
foundation, Virtual Employees, knowledge, simulations, analytics and
telephony features (transfers that come back, keypad input, silence and time
limits, per-workspace SIP trunks and numbers). Next: the measurements that
need paid API keys, listed above.

License: MIT (declared in `pyproject.toml`).
