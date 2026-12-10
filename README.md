# voice-agent-platform

A self-hosted, multi-tenant platform for **Virtual Employees**: AI staff
(receptionist, appointment setter, lead qualifier, after-hours, support) that
answer a business's phone. Owners build them in a Next.js app from a role
template, test them in the browser, and publish them to a phone extension.
Callers reach them over SIP through Asterisk. Audio flows over
**AudioSocket** into a **Pipecat** pipeline (streaming STT → LLM with tools →
TTS), and every call gets a per-turn latency trace.

Personal portfolio project. The businesses, people and phone numbers are fictional.

> **Status:** phases 1 (telephony core), 2 (platform foundation), 3
> (Virtual Employees: builder, versioned publishing, config-driven voice
> runtime, conversations), 4 (knowledge: website import, documents,
> local embeddings, `search_knowledge`), 5 (simulated callers, checks,
> publish gate), 6 (post-call analysis, QA, recordings, webhooks,
> dashboard) and 7 (transfers that come back, keypad, silence and time
> limits, per-workspace SIP trunks and numbers) are done. Measurements that need paid API keys
> (cloud STT accuracy, live-call latency) are marked as pending until keys
> are added. The design and phase plan are in [docs/PLAN.md](docs/PLAN.md).

## Screenshots

Fictional business, captured from the running stack (`docker compose up`).

| | |
|---|---|
| ![Transfer skill with press 0 and ring time](docs/screenshots/employee-skills.png) | ![Phone numbers and the workspace SIP trunk](docs/screenshots/settings-phone.png) |
| Skills: transfer targets, “press 0” and how long a transfer rings before the caller comes back | Settings → Phone: carrier numbers mapped to employees, and the workspace's own SIP trunk |
| ![Rules: guardrails, after hours, call length, silence](docs/screenshots/employee-rules.png) | ![Recording and the QA scorecard](docs/screenshots/settings-calls.png) |
| Rules: guardrails, after-hours handling, time limit and silence check-in | Settings → Calls: stereo recording with notice, and the editable QA scorecard |
| ![The compiled prompt](docs/screenshots/employee-prompt.png) | ![Signed webhooks](docs/screenshots/settings-webhooks.png) |
| The prompt compiled from the config, exactly as the model sees it | Settings → Webhooks: signed deliveries with retries and a delivery log |

## Architecture

```mermaid
flowchart LR
    phone["Softphone / SIP trunk"] -- "SIP + RTP (G.711 µ-law)" --> ast
    subgraph docker["docker compose (host network)"]
      ast["Asterisk 22.11<br/>PJSIP, dialplan"]
      subgraph agent["voice runtime (Python)"]
        api["HTTP API<br/>call-start / call-next / call-end<br/>WebRTC test calls"]
        tcp["AudioSocket server<br/>(custom Pipecat transport)"]
        pipe["Pipecat pipeline<br/>STT → turn detection → LLM + tools → TTS"]
        trace["turn latency observer"]
      end
      db[("Postgres (RLS)<br/>employees, versions,<br/>conversations, turns")]
    end
    ast -- "func_curl" --> api
    ast -- "AudioSocket TCP<br/>8 kHz slin, 20 ms frames" --> tcp
    tcp <--> pipe
    pipe -.-> trace --> db
    pipe -- "tools" --> db
    pipe <--> cloud["Deepgram STT/TTS<br/>Claude (Anthropic)"]
```

One call, step by step:

1. A caller dials an extension in `7000–7999`. The dialplan answers and calls
   the voice runtime's `/asterisk/call-start?exten=…` (func_curl). The runtime
   looks up which workspace and employee own the extension, loads the
   employee's **published version** (cached in Dragonfly, dropped on publish
   or pause), creates the conversation and returns its id. Unknown, draft and
   paused extensions get an empty answer, and the caller hears a
   not-in-service message.
2. `AudioSocket(<id>, voice:9093)` opens a TCP connection. Asterisk sends the
   id, then 20 ms frames of 8 kHz 16-bit audio. The runtime builds a pipeline
   from that version: its compiled prompt plus per-call context (date, caller
   ID, whether the business is open), its tools, its voice and model.
3. The employee greets the caller with a fixed TTS line (no LLM round trip),
   then listens. Silero VAD handles barge-in, Smart Turn v3 decides end of
   turn, and the LLM replies, calling tools (availability, booking, messages,
   leads, transfer) against the workspace's data.
4. Turns, transcript and tool calls are written as they happen and streamed
   to the browser (Dragonfly stream → SSE). On hang-up the dialplan asks
   `/asterisk/call-next` what to do: hang up, or `transfer:<target>`, which it
   `Dial()`s.

## Design decisions

**AudioSocket, with a custom Pipecat transport (not ARI + externalMedia).**
Pipecat 1.18 has no AudioSocket transport, so `src/vap/audiosocket/` provides
one (about 300 lines). AudioSocket was chosen over ARI `externalMedia`/RTP because:

- It is one TCP connection per call, carrying audio, DTMF and hang-up. There's
  no RTP to parse, no jitter buffer, no UDP port allocation and no separate
  ARI WebSocket session needed just to keep the media flowing.
- TCP plus the protocol's UUID message ties the media stream to the call
  record with no correlation work: the dialplan creates the UUID and passes it
  to both sides.
- The dialplan stays in charge. AudioSocket is an application, so when the
  agent hangs up the socket the dialplan simply continues: to a transfer, or
  to `Hangup()`. That makes features like transfer plain dialplan, not ARI
  state machines.
- Trade-off: the project uses AudioSocket's 8 kHz slin messages (phone
  audio is 8 kHz anyway; Asterisk 22 adds wideband types), and AudioSocket
  has no flow control. The agent
  must pace its output to real time. The transport sends one 20 ms frame
  every 20 ms on a monotonic clock, which also keeps barge-in tight: when the
  caller interrupts, at most one frame is already in flight.

ARI is still used, but only where it is the right tool: originating test
calls for the evals.

**Audio rates.** Telephony audio arrives at 8 kHz. VAD (Silero) supports
8 kHz natively, and Smart Turn resamples internally to 16 kHz. The STT
benchmark below decides whether to send STT 8 kHz audio or upsampled 16 kHz
audio (`PIPELINE_IN_SAMPLE_RATE`, applied by the transport with a streaming
soxr resampler). TTS is requested at 8 kHz directly from Deepgram, because
the phone line can't carry more anyway. Pipecat's output transport resamples
when a TTS provider can't do that.

**Claude by default, other LLMs pluggable.** `LLM_PROVIDER=anthropic|openrouter|gemini|openai|grok`.
The default is `claude-opus-5-5` at `effort: low`: booking is tool-driven, and
low effort keeps time-to-first-token short. Requests opt into Anthropic's
server-side refusal fallback, so a declined request is retried on another
model instead of leaving the caller in silence.

**Fixed greeting.** The first line is spoken straight from TTS, so the caller
hears a voice without waiting for an LLM round trip.

## Latency trace

`src/vap/agent/latency.py` is a Pipecat observer that writes one row per turn
to the `turns` table:

| field | measured from → to |
|---|---|
| `stt_ms` | caller stopped speaking → final transcript |
| `llm_ttft_ms` | LLM request → first token (text or tool call) |
| `tts_ttfb_ms` | TTS request → first audio chunk |
| `ttfa_ms` | caller stopped speaking → first bot audio frame sent to Asterisk |

"Caller stopped speaking" is the VAD stop event minus its `stop_secs`
confirmation window, so TTFA includes VAD and turn-detection delay, which is
what the caller actually waits through. Pipecat's own per-service TTFB metrics
are stored alongside (`service_ttfb`). The evals (phase 2) also measure TTFA
from the caller's side of a real SIP call.

## STT at 8 kHz: measured word error rate

Narrowband G.711 audio drops everything above ~3.4 kHz, and some STT models
degrade noticeably on it. Before choosing an STT provider, `scripts/stt_bench.py`
measures WER under three conditions:

- **16 kHz**: original wideband audio (upper bound).
- **8 kHz phone**: each clip is played through the **real phone path**. A
  loopback SIP call through Asterisk with G.711 µ-law RTP and AudioSocket at
  both ends. This is the exact audio the agent receives. (The 163 recorded
  clips match an offline G.711 simulation at 0.9998 mean similarity.)
- **8 kHz → 16 kHz**: the same phone audio, upsampled before sending, to test
  whether a provider does better when given 16 kHz input.

Test set: the 73-utterance LibriSpeech dev-clean sample (real read speech) and
30 booking-call sentences (names, phone numbers, dates, times) synthesized with
3 Piper TTS voices (90 clips). Both reference and hypothesis go through
Whisper's English normalizer, with digit runs joined, so "555-201-3344" and
"five five five two zero one…" compare equal.

Measured results, exactly as printed by `python scripts/stt_bench.py table`
(163 clips, 2,026 words; CPU, int8, beam size 5):

| Provider / model | Set | 16 kHz WER | 8 kHz phone WER | 8 kHz upsampled to 16k | Degradation (8k vs 16k) |
|---|---|---|---|---|---|
| whisper-base.en (local) | booking | 3.4% | n/a | 4.4% | +1.0 pts |
| whisper-base.en (local) | librispeech | 8.4% | n/a | 13.4% | +5.0 pts |
| whisper-base.en (local) | all | 6.2% | n/a | 9.6% | +3.3 pts |
| whisper-small.en (local) | booking | 4.4% | n/a | 4.5% | +0.1 pts |
| whisper-small.en (local) | librispeech | 4.3% | n/a | 5.4% | +1.0 pts |
| whisper-small.en (local) | all | 4.4% | n/a | 5.0% | +0.6 pts |

Whisper resamples everything to 16 kHz internally, so "8 kHz phone" (sending
raw 8 kHz) doesn't apply to it.

What this shows so far:

- **Narrowband hurts the smaller model far more.** On real speech
  (LibriSpeech), `base.en` goes from 8.4% to 13.4% WER on phone audio
  (+5.0 points, about 60% more errors). `small.en` only loses 1.0 point.
- **The booking set is dominated by names, not codec loss.** Most remaining
  errors are surnames ("Okonkwo", "Kowalski", "Nguyen") and the spoken
  email address, in both conditions. That's why the agent asks callers to
  spell names, and why the Deepgram setup boosts key terms.
- **Normalization matters.** The first scoring pass counted "2.30" vs "two
  thirty" and "M G" vs "MG" as errors. Fixing the normalizer (equally for all
  providers) dropped `base.en` booking WER from 4.3% to 3.4%.

**Cloud providers: not measured yet.** Deepgram (nova-3, nova-2-phonecall),
OpenAI (gpt-4o-transcribe, gpt-4o-mini-transcribe, whisper-1) and Gemini
rows are added by `python scripts/stt_bench.py run` once their keys are in
`.env`. The STT provider for production is chosen from that full table.
Until then the pipeline defaults to Deepgram nova-3, because it is a
streaming model and the local Whisper models aren't. That default is
provisional.

Caveats: the booking sentences are synthetic speech, which is cleaner than
real callers. LibriSpeech is read audiobook speech, not phone conversation.
The benchmark isolates the codec and bandwidth effect, not accents or noise.

## Docker networking for SIP/RTP

One-way or missing audio is the classic Asterisk-in-Docker failure. It happens
when the SDP inside the SIP messages advertises an address or port the phone
can't reach.

**Default: host networking (Linux).** `docker-compose.yml` runs Asterisk and the
agent with `network_mode: host`. There's no Docker NAT, so Asterisk
advertises its real interface address. Set `LOCAL_NET` to your LAN.

**Bridge mode** (Docker Desktop, or when host networking isn't allowed):

```bash
# .env: EXTERNAL_IP=<host LAN IP>
docker compose -f docker-compose.yml -f docker-compose.bridge.yml up -d
```

- The RTP range is narrow (`30000-30099`, 50 concurrent calls) and published
  1:1. The same `RTP_START`/`RTP_END` variables render `rtp.conf`, so they can't
  drift apart.
- `EXTERNAL_IP` is rendered into PJSIP's `external_media_address` and
  `external_signaling_address`.
- `LOCAL_NET` is **only the Docker network**. This is the subtle one: if your
  LAN is listed as local, Asterisk treats LAN phones as "same network" and
  advertises its container IP (`172.x`) in SDP. Phones then send RTP to an
  address they can't reach, and you get one-way audio.
- `rtp_symmetric`, `force_rport` and `rewrite_contact` are on, so Asterisk replies
  to where packets actually came from.

Ports: SIP on **5070** (UDP+TCP), ARI on **8188** (localhost only), RTP on
**30000–30099/udp**. They are non-default so the project can run next to an
existing Asterisk on 5060.

### Verifying two-way audio

| Check | How | What it proves |
|---|---|---|
| Softphone echo | Dial **600** | Phone ↔ Asterisk RTP both ways |
| Voice-runtime echo | Dial **601** | Phone ↔ Asterisk ↔ AudioSocket ↔ Pipecat ↔ back |
| Automated loopback | `python scripts/telephony_check.py` | Plays a chirp over a real SIP call to 601, reports round-trip similarity |
| Through Docker NAT | `PBX_HOST=<LAN IP> scripts/softphone_sim/run.sh` then `scripts/softphone_sim/check_sdp.sh` | A second Asterisk registers as 6001 via the published ports, calls 600, and prints the media IP the PBX advertises |

Measured on this machine (Ubuntu, Docker 29):

- Host mode: loopback call to the echo extension PASS, similarity 0.9999
  (re-run after the phase 3 runtime rewrite: 19 ms round trip, 0.9999). Test softphone
  registered over the LAN IP, call to 600 PASS.
- Bridge mode, correct config: both echo tests PASS; the PBX advertises
  `c=IN IP4 192.168.18.34` (the host's LAN IP).
- Bridge mode with the LAN wrongly listed in `local_net`: the PBX advertises
  `c=IN IP4 172.28.0.2`. The chirp test still *passed*, because the test
  phone runs on the Docker host, which can route to container IPs. A phone on
  another device couldn't. So use `check_sdp.sh`, not just the audio test, to
  validate a bridge setup.

## Platform foundation (phase 2)

| Piece | How |
|---|---|
| Web app | Next.js 16 (App Router), React 19, TypeScript, Tailwind, Radix primitives, TanStack Query. Talks only to its own origin: `/api/*` is rewritten to FastAPI, so the session cookie is first-party and no CORS is needed. |
| API types | FastAPI's OpenAPI spec → `openapi-typescript` → typed `openapi-fetch` client. CI fails if the committed spec is stale. |
| Auth | argon2id passwords; opaque session tokens in Dragonfly (httpOnly, SameSite=Lax cookie, rolling 14-day expiry); mutations require an `X-Requested-With` header (CSRF); login limited per IP and per email, sign-up per IP; unknown email and wrong password are indistinguishable. |
| Tenancy | A workspace is one business. Members are `owner`, `admin`, `editor` or `viewer`. Invitations are single-use links (only the SHA-256 of the token is stored). The last owner can't leave or be demoted. Publishes, member and settings changes go to an audit log. |
| Isolation | Two layers. The API resolves `/w/{slug}` to a membership or returns 404 (another tenant's workspace looks the same as one that doesn't exist). Underneath, Postgres **row-level security**: the app connects as `vap_app`, which only sees rows of the workspace set for the current transaction. A query that forgets its `WHERE workspace_id` still can't leak. Tests check both layers. |

## Virtual Employees (phase 3)

The flow: describe the business → create an employee from a role → test it
in the browser → publish → dial its extension.

| Piece | How |
|---|---|
| Business profile | Hours (split shifts), services (duration, price, bookable), booking rules, policies, FAQs. Shared by every employee of the workspace. Sample profiles for four industries. |
| Roles | Five templates, each a complete default config: persona (name, voice, tone, greeting), skills (answer questions, booking, messages, transfer, lead capture), rules (never / always / escalate, after-hours behaviour, call length) and model. Validated by Pydantic on the API and typed end to end in the UI. |
| Prompt compiler | Pure and deterministic: config + profile → system prompt, greeting and tool schemas. Snapshot-tested per role. Per-call facts (date, caller ID, open or closed now, the next 14 days) are appended at call time, so a published prompt never goes stale. |
| Versions | Edits go to a draft. Publishing validates it against the profile (e.g. booking needs a bookable service) and freezes config, profile, compiled prompt and tools into an immutable version. Any version can be restored to the draft. The UI flags drafts and profile changes that aren't live yet. |
| Extensions | Each employee gets one from `7000–7999`, globally unique; the dialplan has one pattern for all of them. |
| Test calls | From the browser over WebRTC (Pipecat SmallWebRTC, 16/24 kHz), authorised by a short-lived HMAC token from the API. Draft or live version. Transcript, tool calls and latency stream in live over SSE (resumable with `Last-Event-ID`). |
| Scheduling | Slot grid from opening hours, minimum notice, horizon and per-slot capacity; bookings serialised per workspace and day with a Postgres advisory lock; 6-character confirmation codes. |
| Conversations | Every call (phone or test) with transcript, per-turn latency (STT, LLM first token, TTS first audio, total) and an audit of each tool call with its input and result. Messages, leads and appointments land in an inbox. |

Tests run the real pipeline without keys: fake STT/LLM/TTS built on
Pipecat's own base classes drive a full AudioSocket call through the voice
server against Postgres (routing, greeting audio, turn records, hang-up).
The Playwright suite builds an employee from scratch, publishes two
versions, restores one, and places a browser test call with a synthetic
microphone (it stops at "providers not configured" when no keys are set).

## Knowledge and website import (phase 4)

| Piece | How |
|---|---|
| Sources | A website (up to 30 pages, depth 3, same site, `robots.txt` respected, duplicate pages dropped by content hash), pasted text, or a file (PDF, Markdown, text, HTML, CSV; 5 MB). Main-content extraction with trafilatura, so menus and footers don't pollute answers. |
| SSRF guard | Every hop (redirects and `robots.txt` included) is resolved and refused if any address is private, loopback, link-local, CGNAT, multicast or reserved, IPv4-mapped IPv6 included. The connection is then pinned to the checked IP (Host header and TLS SNI keep the name, so certificates still verify), which closes the DNS-rebinding window. Tested with decimal/hex IP tricks, redirects to internal hosts and mixed DNS answers. |
| Index | ~400-token chunks split on headings with overlap → local `BAAI/bge-small-en-v1.5` (fastembed, CPU, no API key) → Qdrant. The collection uses Qdrant's tenant-aware payload index; the only search function requires a workspace id, so cross-tenant search isn't expressible. Resyncs only re-embed pages whose content changed, and a failed resync keeps the last good index. |
| In calls | Employees with the "Answer questions" skill get a `search_knowledge` tool and are told to answer only from what it returns. The profile (hours, services) stays in the prompt, since it's needed on almost every call. |
| Website → profile | Claude (structured outputs) reads the crawled pages and drafts a business profile. It cites page *numbers*, mapped back to crawled URLs, so a citation can't point anywhere that wasn't read. The draft is re-validated (bad times, overlapping hours, duplicates dropped) and the owner applies it section by section. Onboarding takes a website and starts this immediately. Without an API key the draft step says so and everything else still works. |
| Jobs | arq worker on Dragonfly (`worker` service). Tests run jobs inline. |

Retrieval quality, measured on a labelled set of 30 caller-style questions over 12
clinic documents ([evals/knowledge](evals/knowledge/RESULTS.md)):

| Embedder | Recall@1 | Recall@3 | Recall@5 | MRR | Search p50 |
|---|---|---|---|---|---|
| lexical hash (baseline) | 0.33 | 0.50 | 0.67 | 0.47 | 3 ms |
| bge-small-en-v1.5 (local, CPU) | 0.83 | 0.93 | 1.00 | 0.90 | 8 ms |

The profile extraction is tested against a saved fixture site with a fake model
(validation, citation mapping, section merge). Its accuracy on real sites needs
an API key and hasn't been measured yet.

## Simulations (phase 5)

Every employee can be tested by simulated callers before it goes live, and
the same suites are this project's evals.

| Piece | How |
|---|---|
| Scenario | Who calls, their goal, their details, the caller's lines, and expectations: outcome (booked, message, transferred, lead, cancelled, answered), tools that must or must not be used, phrases it must or must never say, a turn limit, and whether to interrupt. |
| Starter suites | Built from the employee's skills and the business profile: book a real service, change their mind before booking, leave a message, ask for a transfer target, a new enquiry, and always one request for something the business doesn't offer. Owners edit them. |
| Text mode | The compiled prompt and the **real tool runtime** (scheduler, messages, transfers, Postgres writes) with Claude, no audio. Seconds per scenario. Each simulation is a normal conversation (`channel = simulation`) with a transcript. |
| SIP mode | A real call through Asterisk to the employee's extension (SIP, µ-law RTP, the production dialplan and voice runtime). The caller speaks with TTS and listens with STT (Deepgram, or Piper + Whisper locally) and measures from its own side: **TTFA** from the end of its speech to the first audible reply, which includes end-of-turn detection that server metrics miss, and **barge-in time**, from talking over the employee until it goes quiet. |
| Caller | Scripted (deterministic, for regression) or Claude playing the persona and goal (structured outputs: what to say, when to hang up). |
| Promise check | Lines like “you're all booked”, “I've passed your message on”, “let me put you through” are matched against successful tool calls. A claim without one fails the scenario. This catches the failure that hurts a business most: a booking that doesn't exist. |
| Publish gate | An admin can mark a suite as required. Publishing is then refused unless a run of that suite passed on the exact draft being published (config and business profile hashed). Any edit closes the gate again. |

Tested without keys: a deterministic stand-in model drives the real runtime
(the booking lands in Postgres; a model that claims a booking without the
tool fails exactly the outcome and promise checks). SIP timing is tested
against a simulated line with known reply and stop delays. The SIP path was
also run live through Asterisk with local Piper and Whisper, which confirmed
call setup, audio both ways and transcription.

**Results pending API keys:** the starter suites' pass rates on Claude, and
TTFA/barge-in over SIP with Deepgram, will be measured and tabled here.

## Conversations and analytics (phase 6)

| Piece | How |
|---|---|
| Recording | Optional per workspace (admins). The voice pipeline writes a **stereo WAV per call: caller on the left channel, employee on the right**, so each side can be reviewed or re-transcribed on its own. Served only to members of the workspace, with path confinement. Simulations are never recorded. |
| Post-call analysis | Runs as a job when a call ends. **Always:** the promise check (the simulation detector applied to real calls: “you're booked” without a successful `book_appointment` is flagged). **With a Claude key:** summary, CRM note, intent, sentiment, the model's reading of the outcome, up to five labels, and a QA scorecard. Structured outputs fix the shape, and each verdict must quote evidence from the call. |
| QA rubric | Editable per workspace (criteria and weights 1-5). Score = weighted share met (partly = half, n/a excluded). Criteria the model invents are dropped; ones it skips count as n/a. |
| Dashboard | Conversations per day by outcome, booked count, reply time p50/p95 from per-turn TTFA (greeting excluded), QA average, unbacked promises, per-employee table, top intents and labels. Simulations are excluded unless asked for. |
| Usage | This month: minutes and calls per channel, simulation runs, model analyses, messages and leads, knowledge size. |
| Webhooks | `conversation.completed` (with analysis and transcript), `appointment.created`, `message.created`. One delivery row per endpoint and event, signed `X-VAP-Signature: t=…,v1=HMAC-SHA256(secret, "t.body")`. Retries at 30 s, 2 min, 10 min, 1 h and 6 h, with a per-minute sweeper as a safety net. Redelivery keeps the event id so receivers can de-duplicate. Secrets are Fernet-encrypted at rest and shown once. URLs go through the crawler's SSRF guard (public addresses only, IP pinned, no redirects, https). Simulated calls never fire webhooks, and the bookings and messages they create are removed after scoring. |
| Regression from real calls | “Add to simulations” turns a conversation into a scripted scenario (the caller's own lines, expected outcome from what happened). |

Analysis accuracy against simulation ground truth (did the model read the
outcome the tools produced?) is measured by `scripts/analysis_eval.py`.
**Results pending API keys.** Tested without keys: weighted scoring, rubric
filtering, promise flags, webhook signing and verification, retries to
give-up, redelivery, SSRF refusals, tenant isolation, and stereo recording in
the real pipeline (fake STT/LLM/TTS).

## Telephony features (phase 7)

| Feature | How it works |
|---|---|
| Transfer that comes back | `transfer_call` hands the dialplan `transfer:<ring s>:<Dial target>`. If `Dial()` ends without an answer (`NOANSWER`, `BUSY`, `CHANUNAVAIL`…), the dialplan asks `/asterisk/transfer-failed` and reconnects AudioSocket to the **same conversation**. The employee gets the conversation so far plus a note saying who didn't pick up, speaks first, and won't try that person again. Up to two returns, then “nobody is available”. Turn numbering, the recording and the transcript continue, and the call is analysed once, after the final hangup. |
| Press 0 | Keypad presses arrive as AudioSocket DTMF frames. `0` on its own transfers to the configured person (recorded as a `transfer_call` like any other). Other digits are collected until the caller pauses for 1.5 s, then given to the employee as one entry (“the caller typed 4471”), for account numbers that speech recognition gets wrong. |
| Recording notice | With recording on and the announcement enabled, a fixed line plays before the greeting. |
| Silence | After N seconds of caller silence (default 10, per employee, 0 = off): “Are you still there?”, then a goodbye on the second silence. Ends as `silence`. Speaking resets the count. |
| Time limit | At the employee's maximum call length, a fixed wrap-up line plays and the call ends as `max_length`. It is a hard stop 20 s later if anything hangs. The limit covers the whole call, including time before a transfer came back. |
| Workspace trunks | Admins add their carrier account (host, port, UDP/TCP, username, write-only password, registration, caller ID) under Settings → Phone. Passwords are Fernet-encrypted. The worker renders every active trunk into one PJSIP include file and reloads `res_pjsip` over ARI, only when the file changes. Values are validated (hostnames, public IPs only, usernames) and escaped before rendering. |
| Numbers (DIDs) | Global and unique, each mapped to an employee or to nobody (“not in service”). Calls arrive in `[from-trunk]`. Each workspace trunk tags its calls with `VAP_TRUNK`, and the runtime routes a workspace's trunk only to that workspace's numbers, so one tenant's carrier can't ring another tenant's employees. Carriers that send national format (`5550100142` for `+15550100142`) are matched on the last 10 digits, within the trunk's workspace only. Transfers to outside numbers leave through the workspace's own trunk. |
| AudioSocket keepalive | Asterisk 22 drops an AudioSocket with no traffic for 2 s. The runtime sends 20 ms of silence every half second while it has nothing to say, starting the moment the socket is accepted (building the pipeline can take longer than 2 s). |

### Asterisk 22.11.0 LTS

The image compiles Asterisk **22.11.0** from the official release tarball
(SHA-256 pinned, bundled pjproject) in a two-stage build. The runtime stage
installs only the libraries the built binaries link (found with `ldd`), and
the build fails if any module the project relies on is missing. 22.x is
required because 20.6 (the Ubuntu 24.04 package) doesn't forward DTMF over
AudioSocket. Distro packages lag behind (Ubuntu 26.04 ships 22.5), hence the
source build. CI caches the compile layers.

Rerun on 22.11.0, all passing, with no API keys:

| Check | Result |
|---|---|
| Config boot (CI checks): endpoints, dialplan, AudioSocket, `func_curl`, ARI | pass |
| `telephony_check.py`: SIP loopback → AudioSocket → voice runtime echo (601) | two-way audio, 5 ms round trip |
| Softphone sim registered as 6001 over the LAN address → PBX echo (600) and runtime echo (601) | two-way audio, 1 ms and 5 ms |
| Bridge networking: SDP media address advertised to the softphone | the host LAN IP, not a container IP; audio both ways |
| Workspace trunk: render, ARI reload, `pjsip show endpoint` with `VAP_TRUNK`, then removal | pass |
| Live call: keypad `0` over SIP → transfer to an unregistered extension (`CHANUNAVAIL`) → back to the employee in the same conversation, held 85 s (keepalive) | pass |

The live transfer check found a race in the runtime. 22.11 fails a `Dial()` to
an unregistered phone within a millisecond, so `transfer-failed` could arrive
before the first leg had finished shutting down, and the caller heard
“nobody is available”. The runtime now waits up to 5 s for the first leg, and
a test covers it. Dial `603` with `DIAG_DTMF` set to script the live check.

## Quick start

```bash
cp .env.example .env        # add ANTHROPIC_API_KEY + DEEPGRAM_API_KEY, change the passwords
docker compose up -d --build
open http://localhost:3070  # sign up, create a workspace
python scripts/telephony_check.py   # optional: automated two-way audio check
```

Ports (all chosen to avoid the usual defaults): web 3070, API 8700, voice
8701/9093, Postgres 5442, Dragonfly 6389, Qdrant 6343, SIP 5070.

Register a softphone (Linphone, Zoiper):

| setting | value |
|---|---|
| username / auth id | `6001` |
| password | `SOFTPHONE_PASSWORD` from `.env` |
| domain / server | `<host LAN IP>:5070` |
| transport | UDP |

Create and publish an employee in the web app, then dial its extension
(the first one is **7000**). **600** is an Asterisk echo test and **601**
echoes through the voice runtime.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e '.[dev,bench]'
docker compose up -d postgres dragonfly qdrant && .venv/bin/alembic upgrade head
.venv/bin/pytest            # unit, transport, API and tenant-isolation tests (no API keys)
.venv/bin/ruff check . && .venv/bin/ruff format --check .

cd apps/web && npm ci
npm run dev                 # http://localhost:3000, with .venv/bin/vap-api running
npm run lint && npm run typecheck && npm test
npm run e2e                 # Playwright: starts its own API + web servers
python ../../scripts/export_openapi.py && npm run gen:api   # after API changes
```

Database tests use a separate `vap_test` database and skip themselves when
Postgres isn't running (CI sets `VAP_REQUIRE_DB=1` so they fail instead).

The transport tests run a real Pipecat pipeline against a fake Asterisk over
TCP. They check that audio comes back intact, output is paced at about 20 ms
per frame, DTMF is delivered, and hang-ups work in both directions. CI also
boots the Asterisk image and checks the endpoints, dialplan and AudioSocket
module.

## Layout

```
apps/web/            Next.js app: auth, onboarding, employees (wizard, editor, test call,
                     versions), business profile, conversations, inbox; Vitest + Playwright
src/vap/api          FastAPI control plane: auth, workspaces, employees, profile, conversations
src/vap/employees    profile + config models, role templates, presets, prompt compiler
src/vap/scheduling   availability and booking against Postgres
src/vap/knowledge    SSRF-safe fetcher, crawler, parsers, chunker, embedders, Qdrant index,
                     profile extraction, sync jobs
src/vap/worker.py    arq worker (knowledge syncs, profile drafts)
src/vap/sims         scenarios, starter suites, promise check, text and SIP runners, run job
src/vap/analytics    post-call analysis (QA, summary, labels), dashboard and usage queries
src/vap/webhooks.py  signed deliveries with retries
src/vap/telephony    ARI client, workspace trunks -> PJSIP config
evals/knowledge      labelled retrieval set and results
src/vap/voice        voice runtime: call setup, pipeline, tools, recorder, latency, server
src/vap/core         DB engines (RLS tenant sessions), Dragonfly, event streams, tokens, UUIDv7
src/vap/models       SQLAlchemy models
migrations/          Alembic migrations, incl. RLS policies
asterisk/            Dockerfile, config templates (pjsip, dialplan, rtp, ari), trunk template
src/vap/audiosocket  AudioSocket protocol + Pipecat transport
src/vap/telephony    ARI client, loopback SIP calls from Python
src/vap/bench        STT benchmark helpers (G.711, WER)
scripts/             telephony_check, stt_bench, knowledge_eval, analysis_eval, softphone_sim,
                     export_openapi
```
