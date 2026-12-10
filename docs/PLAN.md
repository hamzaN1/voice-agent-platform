# Plan: Virtual Employees platform

A multi-tenant platform where a business (a **workspace**) creates **Virtual
Employees**: AI staff members who answer the business's phone, book
appointments, answer questions from the business's own knowledge, take
messages and hand off to humans. The telephony core built in phase 1
(Asterisk + AudioSocket + Pipecat) becomes the voice runtime. Everything
around it (accounts, employees, knowledge, testing, conversations) is the
product.

Decisions (agreed):

| Area | Choice |
|---|---|
| Frontend | TypeScript, React, **Next.js** (App Router) |
| Backend | Python, **FastAPI** (control plane API), same codebase as the voice runtime |
| Relational data | **Postgres** |
| Vector search | **Qdrant** |
| Cache / sessions / queues / pub-sub | **Dragonfly** (Redis protocol) |
| Tenancy | **Client workspaces** first. Schema leaves room for an agency layer above workspaces later |
| Channels | **Phone** (Asterisk), plus in-browser test calls for the builder |
| Roles | Generic role templates, with industry presets as examples |

---

## 1. Product

### 1.1 Concepts

- **Workspace**: one business (tenant). It owns everything below. Members
  have roles: `owner`, `admin`, `editor`, `viewer`.
- **Business profile**: what every employee in the workspace knows about the
  business: name, address, hours, services and prices, policies, FAQs.
  Edited once, shared by all employees.
- **Virtual Employee**: a configured AI staff member:
  - **Role** (template): what job it does.
  - **Persona**: name, voice, language, tone, greeting.
  - **Skills**: what it can *do* (book, answer from knowledge, take a message,
    transfer, capture a lead, call a webhook).
  - **Rules**: what it must never do, when to escalate, how to behave
    after hours, maximum call length.
  - **Knowledge**: which knowledge sources it may draw on.
  - **Phone**: the extension or number that reaches it.
- **Version**: edits happen on a draft. Publishing freezes an immutable
  version. Live calls always use the published version, and every
  conversation records which version handled it, so a regression can be
  traced to an edit and rolled back.
- **Conversation**: one call. It carries the recording, transcript, per-turn
  latency, tool calls (an audit trail of every action), summary, QA
  scorecard and outcome.
- **Simulation**: a scripted test caller (persona + goal + expected
  outcome) run against an employee version, over real SIP or in a fast
  text mode.

### 1.2 Generic roles

Each role is a template: default skills, default rules, prompt scaffolding,
suggested simulations. The owner can change any of it.

| Role | Does | Default skills |
|---|---|---|
| **Receptionist** | Greets, answers questions, routes, takes messages | knowledge, take_message, transfer |
| **Appointment Setter** | Books, reschedules, cancels | booking, knowledge, take_message |
| **Lead Qualifier** | Captures who / what / when / budget, books a callback | lead_capture, booking, knowledge |
| **After-hours Answering** | Takes messages, flags urgent issues, tells callers the hours | take_message, knowledge, transfer (urgent only) |
| **Support Agent** | Answers from knowledge, logs issues, escalates | knowledge, take_message, webhook (ticket), transfer |

**Industry presets** are a role plus a sample business profile and
vocabulary. They're used for demos and to pre-fill the wizard: dental clinic
(the phase 1 Maple Grove Dental), restaurant reservations, home services,
salon. All fictional.

### 1.3 The user flow

**Sign-up to first test call, target about 5 minutes:**

1. **Sign up**: email + password, then create the workspace (business name,
   timezone, industry).
2. **Business profile**: paste the website URL. A crawl (≤ 30 pages,
   same-origin, robots.txt respected) feeds an LLM that drafts the profile:
   hours, services with prices and durations, address, policies, FAQs. Each
   field links to the page it came from. The owner reviews and edits. They
   can skip and fill it by hand.
3. **New employee wizard**:
   1. *Role*: pick a template card.
   2. *Persona*: name, voice (play a preview sentence), language, tone,
      greeting.
   3. *Skills*: toggle skills. Each has a small form (booking: which
      services; transfer: name + number; lead capture: which fields).
   4. *Rules*: preset guardrails plus free-text "never" and "always" rules.
   5. *Review*: a readable summary of what the employee will do.
4. **Test it**: a "Call in browser" button runs the draft over WebRTC. A live
   transcript, tool calls and per-turn latency appear next to the call. One
   click runs the role's starter simulations.
5. **Go live**: publish v1 and get the employee's extension (dial it from the
   registered softphone). Later phases add numbers on a SIP trunk.

**Day 2+:**

- **Overview**: calls today, bookings made, messages taken, transfers,
  handled-without-human rate, TTFA p50/p95, QA average, conversations that
  need review.
- **Conversations**: filter by employee, outcome, score or date. The detail
  view has an audio player with the transcript synced, a latency bar per
  turn, the tool-call audit trail, summary, CRM note, scorecard, and "unbacked
  promise" flags.
- **Employees**: tabs for Persona · Skills · Rules · Knowledge · Phone · Test ·
  Simulations · Versions (diff and roll back).
- **Knowledge**: sources (website, files, text/FAQ), sync status, "ask the
  knowledge base" test box.
- **Calendar**: the built-in scheduler's appointments, services and business
  hours.
- **Contacts**: callers recognized by number; the employee greets returning
  callers by name.
- **Settings**: members and invites, phone numbers, QA rubric, webhooks,
  usage.

---

## 2. Architecture

```mermaid
flowchart LR
    subgraph browser["Browser"]
      web["Next.js app<br/>(builder, dashboard)"]
    end
    phone["Softphone / SIP trunk"] -- SIP/RTP --> ast["Asterisk<br/>PJSIP + dialplan"]

    web -- "/api/* (same-origin proxy)" --> api["FastAPI<br/>control plane"]
    web -- "WebRTC test call" --> voice

    ast -- "func_curl call-start" --> voice["Voice runtime<br/>Pipecat pipelines"]
    ast -- "AudioSocket" --> voice

    api --> pg[("Postgres")]
    api --> qd[("Qdrant")]
    api --> df[("Dragonfly")]
    voice --> pg
    voice --> qd
    voice --> df
    worker["Worker<br/>(arq jobs)"] --> pg
    worker --> qd
    worker --> df
    df -. "jobs, pub/sub" .-> worker
    voice --> llm["Claude · Deepgram"]
    worker --> llm
```

### 2.1 Services

| Service | Tech | Role | Port (host) |
|---|---|---|---|
| `web` | Next.js 16, React 19, TypeScript | UI; proxies `/api/*` to `api` so cookies stay same-origin | 3070 |
| `api` | FastAPI, SQLAlchemy 2 (async), Alembic | Auth, workspaces, employees, knowledge, conversations, simulations, SSE | 8700 |
| `voice` | Python, Pipecat (phase 1 `agent`) | Runs calls: AudioSocket (phone) + SmallWebRTC (browser); loads published config | 8701 (HTTP), 9093 (AudioSocket) |
| `worker` | Python, arq on Dragonfly | Crawl + extract, embeddings, post-call analytics, simulations, webhooks | — |
| `asterisk` | Asterisk 22.11.0 LTS (built from source) | SIP, dialplan, recordings | 5070, 8188 (ARI), 30000-30099/udp |
| `postgres` | Postgres 17 | All relational data | 5442 |
| `qdrant` | Qdrant | Knowledge chunks | 6343 (HTTP), 6344 (gRPC) |
| `dragonfly` | Dragonfly | Sessions, rate limits, job queue, pub/sub, config cache | 6389 |

The ports avoid the services already on this machine (Postgres 5432, Qdrant
6333, Asterisk 5060). Data stores bind to `127.0.0.1` only.

### 2.2 Why this split

- **The API and the voice runtime are separate processes.** A slow dashboard
  query or a crawl must never stall a live call's event loop. They share the
  Python package (models, config schema, prompt compiler), so there's no
  duplicated logic.
- **The voice runtime is stateless per call.** At `call-start` it resolves
  the dialed number to an employee, then loads the published config from the
  Dragonfly cache, falling back to Postgres. Several runtimes can run behind
  Asterisk.
- **FastAPI owns auth.** Tenant authorization lives in one place, next to the
  data. Next.js is a client of the API and stores no data itself. The TS API
  client is generated from FastAPI's OpenAPI spec (`openapi-typescript` +
  `openapi-fetch`), so request and response types can't drift.
- **Worker on arq/Dragonfly.** Crawls, analytics and simulations are minutes
  long, need retries, and report progress over pub/sub → SSE.

### 2.3 Repository layout

```
apps/web/                    Next.js app (TypeScript)
  app/(auth)/                login, signup, invite
  app/onboarding/            workspace + business profile
  app/w/[slug]/...           workspace pages
  components/                shadcn/ui based components
  lib/api/                   generated OpenAPI types + client
src/vap/
  core/                      settings, db session, tenancy context, ids
  models/                    SQLAlchemy models
  schemas/                   Pydantic: EmployeeConfig, BusinessProfile, API I/O
  employees/                 role templates, presets, prompt compiler, versioning
  knowledge/                 crawl, extract, chunk, embed, search
  scheduling/                generic built-in scheduler (generalized from clinic/)
  api/                       FastAPI routers (auth, workspaces, employees, ...)
  voice/                     runtime: pipelines, tools, transports, latency (phase 1 agent/)
  audiosocket/               (phase 1, unchanged)
  telephony/                 ARI, loopback calls (phase 1)
  worker/                    arq tasks
  analytics/                 post-call: transcript, summary, QA, promise check
  sims/                      simulation engine (SIP + fast mode)
  bench/                     STT benchmark (phase 1)
migrations/                  Alembic
asterisk/                    image + config templates
tests/                       pytest (unit, integration, tenant isolation)
apps/web/e2e/                Playwright
docs/                        PLAN.md, architecture notes, screenshots
```

---

## 3. Data model (Postgres)

Every tenant-owned table has `workspace_id`. IDs are UUIDv7 (time-ordered).
Timestamps are `timestamptz`.

**Identity and tenancy**
- `users`: id, email (unique, citext), password_hash (argon2id), name, created_at
- `workspaces`: id, name, slug (unique), timezone, locale, industry, settings jsonb, created_at
- `memberships`: workspace_id, user_id, role, created_at, PK(workspace_id, user_id)
- `invitations`: id, workspace_id, email, role, token_hash, expires_at, accepted_at
- `audit_log`: id, workspace_id, actor_user_id, action, target_type, target_id, data jsonb, at

**Business and employees**
- `business_profiles`: workspace_id (PK), profile jsonb (validated `BusinessProfile`), sources jsonb (field → URL), updated_at
- `employees`: id, workspace_id, name, role, status (`draft`|`live`|`paused`), draft_config jsonb, published_version_id, created_by, created_at, updated_at
- `employee_versions`: id, employee_id, workspace_id, version int, config jsonb (immutable), compiled_prompt text, published_by, published_at, notes, UNIQUE(employee_id, version)
- `phone_endpoints`: id, workspace_id, kind (`extension`|`did`), value (unique), employee_id, trunk_id null

**Knowledge** (text and vectors in Qdrant, metadata in Postgres)
- `knowledge_sources`: id, workspace_id, kind (`website`|`file`|`text`), title, uri, status (`pending`|`syncing`|`ready`|`error`), error, pages int, chunks int, last_synced_at
- `knowledge_documents`: id, source_id, workspace_id, url/title, content_hash, text (for display and re-chunking)
- `employee_knowledge`: employee_id, source_id

**Scheduling** (generic built-in calendar; external calendars later)
- `services`: id, workspace_id, name, duration_min, price_cents null, active
- `business_hours`: workspace_id, weekday, opens, closes (several rows per day allowed)
- `appointments`: id, workspace_id, contact_id, service_id, starts_at, ends_at, status, confirmation_code, conversation_id null, created_by_employee_id null

**Contacts**
- `contacts`: id, workspace_id, phone_e164, name, email, notes, first_seen_at, last_seen_at, UNIQUE(workspace_id, phone_e164)
- `messages`: id, workspace_id, conversation_id, contact_id, body, urgency, status (`new`|`done`), created_at (from the take_message skill)

**Conversations**
- `conversations`: id, workspace_id, employee_id, employee_version_id, channel (`phone`|`webcall`|`simulation`), direction, from_number, to_number, contact_id, started_at, answered_at, ended_at, end_reason, outcome, transfer_target, recording_path, duration_s, asterisk_uniqueid
- `turns`: conversation_id, idx, user_text, bot_text, interrupted, stt_ms, llm_ttft_ms, tts_ttfb_ms, ttfa_ms, service_ttfb jsonb
- `tool_calls`: id, conversation_id, turn_idx, name, args jsonb, result jsonb, ok, ms, at (the audit trail of every action)
- `transcript_segments`: conversation_id, ts, role, text, source (`live`|`post`)
- `conversation_analytics`: conversation_id, summary, crm_note, scorecard jsonb, rubric_version_id, labels jsonb, promise_flags jsonb, model, created_at
- `qa_rubrics`: id, workspace_id, version, criteria jsonb, active

**Simulations**
- `sim_scenarios`: id, workspace_id, employee_id null, name, persona jsonb, goal, facts jsonb, expectations jsonb, tags
- `sim_runs`: id, workspace_id, employee_version_id, mode (`sip`|`fast`), status, started_at, finished_at, summary jsonb
- `sim_results`: run_id, scenario_id, conversation_id, passed, checks jsonb, ttfa_p50, ttfa_p95, hallucinated_bookings int, interruptions jsonb

**Integrations and usage**
- `webhooks`: id, workspace_id, url, events text[], secret_enc, active
- `webhook_deliveries`: id, webhook_id, event, payload jsonb, status, attempts, last_error, next_attempt_at
- `usage_daily`: workspace_id, day, call_seconds, llm_input_tokens, llm_output_tokens, stt_seconds, tts_chars

**Agency layer later:** an `organizations` table above `workspaces`
(`workspaces.organization_id` nullable). Nothing else changes, because
authorization always resolves to a workspace.

### 3.1 Tenant isolation, in depth

1. **API layer**: every workspace route resolves `/w/{slug}` →
   `WorkspaceContext(workspace_id, user, role)` via the membership table.
   Repositories take the context and always filter by `workspace_id`. There's
   no query helper without it.
2. **Postgres row-level security**: on every tenant table, as a safety net.
   Each transaction runs `SET LOCAL app.workspace_id = ...`, and the policy is
   `workspace_id = current_setting('app.workspace_id')::uuid`. The app
   connects as a non-owner role, so RLS applies. Migrations and the worker's
   cross-tenant jobs use a separate role.
3. **Qdrant**: one collection, `knowledge`. Every point has `workspace_id` in
   its payload (indexed). The only search function requires a
   `workspace_id` and always adds the filter.
4. **Dragonfly**: keys are namespaced `ws:{id}:…`. Session keys map to the
   user, never to a workspace.
5. **Files**: recordings live at `recordings/{workspace_id}/{conversation_id}.wav`
   and are only served through an authorized API endpoint, never statically.
6. **Tests**: an isolation suite creates two workspaces and asserts that every
   list, get, update and search endpoint returns 404 or empty across tenants,
   including Qdrant search and recordings.

---

## 4. The employee config and prompt compiler

`EmployeeConfig` (Pydantic; its JSON Schema feeds the web forms):

```yaml
role: appointment_setter          # receptionist | appointment_setter | lead_qualifier | after_hours | support
persona:
  name: Robin
  voice: aura-2-thalia-en
  language: en-US
  tone: warm                      # warm | professional | upbeat | calm
  greeting: "Thanks for calling {business}, this is {name}. How can I help?"
skills:
  - type: booking
    services: [all]               # or a list of service ids
    allow_reschedule: true
    allow_cancel: true
  - type: knowledge
    sources: [all]
  - type: take_message
    urgent_keywords: [pain, swelling, bleeding]
  - type: transfer
    targets: [{label: Front desk, extension: "6002"}]
    when: [caller asks for a human, billing questions]
  - type: lead_capture
    fields: [name, phone, need, timeframe]
  - type: webhook
    name: create_ticket
    description: Log a support issue
    url: https://...
    parameters: {...json schema...}
rules:
  never: [give medical advice, quote prices not in the profile]
  always: [confirm phone numbers digit by digit]
  max_call_minutes: 10
  after_hours: take_message       # take_message | answer_normally | transfer
llm: {provider: anthropic, model: claude-opus-5-5, effort: low}
```

**Prompt compiler**: `compile(config, profile, now) -> (system_prompt, tools)`.
It is deterministic and pure: the same input gives a byte-identical output.
It assembles role scaffolding, persona, a business-facts block, a skills
section (only enabled skills), rules, and voice style. Tools come from
enabled skills only, so a skill that's off isn't even offered to the model.
The compiled prompt is stored on the version, so a published employee is
reproducible. Snapshot tests cover each role.

**Tool runtime**: skills map to Python handlers bound to (workspace,
conversation). Every call is written to `tool_calls` with its arguments,
result and duration. That table is the audit trail and the ground truth for
the promise check.

---

## 5. Voice runtime changes

1. **Routing**: the dialplan becomes generic. `call-start?to=${EXTEN}&from=…`
   → look up `phone_endpoints` → employee → published version (cached in
   Dragonfly as `employee:{id}:published`, invalidated on publish). An
   unknown number plays a fixed "not in service" message.
2. **Extensions**: each employee gets `7000–7999`. Diagnostics move to `600`
   (Asterisk echo) and `601` (agent-path echo). The test softphone stays
   `6001`.
3. **Config-driven pipeline**: the hard-coded dental prompt and tools are
   replaced by the compiler output. Voice, language and LLM come from the
   config.
4. **Caller memory**: the caller's number → `contacts`. Name and last visit
   are injected as context ("returning caller: …").
5. **Browser test calls**: Pipecat's SmallWebRTC transport runs the same
   pipeline at 16/48 kHz. The API issues a short-lived signed token for
   (workspace, employee, draft or version). The voice runtime accepts the
   WebRTC offer only with a valid token. Live transcript and latency events
   are published to Dragonfly and streamed to the builder over SSE.
6. **Storage**: SQLite → Postgres (asyncpg). Turn and tool-call writes are
   batched off the audio path.

---

## 6. Knowledge pipeline

1. **Crawl** (worker): httpx + robots.txt; same origin, at most 30 pages and
   depth 3; main-content extraction (trafilatura); content-hash dedupe.
2. **Extract profile**: Claude with structured outputs returns a
   `BusinessProfile` draft with per-field source URLs. The owner reviews it;
   nothing is applied silently.
3. **Chunk**: about 400 tokens with overlap, split on headings.
4. **Embed**: local `fastembed` (BAAI/bge-small-en-v1.5, CPU, no API key) by
   default, behind an interface so OpenAI or Voyage can be swapped in.
5. **Index** in Qdrant with `{workspace_id, source_id, document_id, url, title}`.
6. **Use**: the `knowledge` skill exposes `search_knowledge(query)`, which
   returns the top-k snippets with titles. The business profile (hours,
   services) goes into the prompt directly, since it's small and needed on
   almost every call.
7. **Freshness**: manual resync plus an optional daily resync. A source in
   `syncing` keeps its last good index.

---

## 7. Simulations (product feature and the project's evals)

- **Scenario** = persona (who, mood, speaking style) + goal ("book a
  cleaning next week, mornings only") + facts (name, phone) + expectations
  (typed checks):
  - `appointment_booked{service, day_range}`, `no_appointment`,
    `message_taken{contains}`, `transferred{target}`, `said{regex}`,
    `not_said{regex}`
  - `max_ttfa_ms`
  - `no_unbacked_promises`: the bot claims a booking, message or transfer
    that has no matching `tool_calls` row
- **Simulated caller**: Claude plays the caller from the scenario. In SIP mode
  it speaks through TTS and listens through STT over a real loopback call
  (`vap.telephony.loopback`, built in phase 1). It can barge in on purpose
  ("interrupt after the bot's 2nd sentence") to test interruption handling.
- **Fast mode**: text in, text out against the same compiled prompt and tool
  handlers, with no audio or SIP. Seconds per scenario, for prompt
  iteration.
- **Metrics per run**: task success rate, TTFA p50/p95 (measured from the
  caller side over SIP), interruption handling (did the bot stop within N ms,
  did it recover), hallucinated bookings, and cost per run.
- **Starter suites** per role are generated from the template. Users can
  turn a real conversation into a scenario.
- **Publish gate** (optional per workspace): publishing warns when the latest
  suite run on the draft is failing.
- **Analytics evaluation**: simulations know the true outcome, so post-call
  summaries, labels and scorecards are checked against it (accuracy table in
  the README).

---

## 8. Conversations and analytics

After each call, a worker job:

1. Transcribes the recording with batch STT, aligned per speaker. MixMonitor
   records each leg separately (`r()`/`t()` options) plus a mixed file, so
   the speaker of every word is known without diarization.
2. Writes a summary, a CRM note and labels (outcome, intent, sentiment) with
   Claude structured outputs.
3. Scores the call against the workspace's QA rubric. Each criterion gets a
   score, evidence quotes and a pass/fail.
4. Runs the promise check: commitments the bot made, compared with
   `tool_calls`.
5. Updates the contact and usage counters, and fires `conversation.completed`
   webhooks (HMAC signed, retried with backoff).

Dashboards (Next.js, Recharts): calls per day by outcome; handled-without-human
rate; TTFA p50/p95 trend per employee and version; QA averages by criterion;
the slowest turns.

---

## 9. Telephony features

- **Transfer**: the `transfer` skill sets `next_action=transfer:<target>`, the
  bot says a handoff line, then the AudioSocket session closes and the
  dialplan `Dial()`s the target. If the target doesn't answer, the call
  returns to the employee, which offers to take a message. The conversation
  records the result.
- **DTMF**: "press 0 for a person" works at any point, through AudioSocket
  DTMF frames. It's configurable per employee.
- **Recording**: per-workspace on/off, with an optional announcement
  ("this call may be recorded"), stored per workspace.
- **SIP trunk per workspace**: the trunk template from phase 1, rendered per
  workspace into an included config and reloaded with
  `pjsip reload`. DIDs map to employees through `phone_endpoints`.
- **Hang-up handling**: max call length, silence timeouts with a "are you
  still there?" prompt, a clean goodbye, and `end_reason` recorded.

---

## 10. Security

- Passwords are hashed with argon2id. Sessions are opaque tokens in
  Dragonfly, sent as an `httpOnly`, `Secure`, `SameSite=Lax` cookie with
  rolling expiry.
- CSRF: the API is same-origin through the Next.js proxy, and every mutation
  requires the `X-Requested-With` header plus a JSON content type.
- Rate limits in Dragonfly: login and signup per IP and per email; crawl
  jobs per workspace; test calls per workspace.
- Secrets that belong to a workspace (webhook secrets, trunk passwords) are
  encrypted at rest with a master key from the environment (Fernet).
- The crawler blocks private, loopback and link-local addresses, which
  prevents SSRF. Webhook URLs are validated the same way.
- Roles: `viewer` is read-only; `editor` can edit employees and knowledge;
  `admin` also manages members, numbers and webhooks; `owner` can do
  everything, including deleting the workspace.
- The audit log records publishes, member changes, number changes and
  deletions.

---

## 11. Testing and CI

| Layer | Tooling | What it covers |
|---|---|---|
| Python unit | pytest | prompt compiler snapshots, scheduling, protocol, latency, config validation |
| Python integration | pytest + compose services (Postgres, Qdrant, Dragonfly) | API flows, RLS, **tenant isolation suite**, knowledge search, job runs |
| Voice | pytest | AudioSocket transport (phase 1), config-driven pipeline with fake STT/LLM/TTS |
| Web unit | Vitest + Testing Library | wizard steps, forms, schema-driven inputs |
| End to end | Playwright against `docker compose` | sign up → create workspace → wizard → publish → employee shows its extension |
| Telephony | `telephony_check.py`, Asterisk boot job | two-way audio, dialplan loads |
| Live (manual, keys) | pytest `-m live` | real calls with Claude + Deepgram, simulation suites |

GitHub Actions jobs: `python` (ruff, pytest unit), `python-integration`
(service containers), `web` (eslint, tsc, vitest, next build), `e2e`
(compose + Playwright), `asterisk-config`, `docker-build`.

---

## 12. Phases

Each phase ends finished, tested and committed (then pushed), with the README
updated to match. Anything that needs API keys runs once keys are available
and is listed as pending until then. No numbers are written before they're
measured.

### Phase 1: telephony core (done; keyed checks pending)
Asterisk in Docker, AudioSocket transport, booking agent, latency trace,
host and bridge networking with two-way audio verified, STT benchmark harness
with local results. **Pending keys:** cloud STT WER rows, live call to the
agent.

### Phase 2: platform foundation (done)
- Monorepo layout: `apps/web` and the `src/vap` reorganisation (`agent` →
  `voice`, `clinic` → `scheduling` generalized).
- Compose: Postgres, Qdrant, Dragonfly (own ports), `api`, `worker`, `web`.
- SQLAlchemy models + Alembic migrations for identity, tenancy, employees,
  conversations, scheduling, contacts; RLS policies.
- Auth: sign up, log in, log out, sessions, invite members, roles.
- Workspaces: create, switch, settings; the audit log.
- Next.js shell: auth pages, onboarding, workspace layout with sidebar, the
  generated API client, shadcn/ui theme.
- Tests: auth flows, RLS, the tenant isolation suite (started here and
  extended every phase), Playwright sign-up → onboarding.

**Done when:** two users in two workspaces can't see each other's anything,
and CI is green.

### Phase 3: Virtual Employees (done)
- `EmployeeConfig`, role templates, industry presets, prompt compiler with
  snapshot tests.
- Employee CRUD, draft editing, publish, versions list, diff and roll back.
- Builder UI: the wizard (role → persona → skills → rules → review) and the
  employee tabs.
- Voice runtime: config-driven pipeline, routing by extension, Postgres
  storage, caller memory, generic scheduler and tools.
- Browser test calls (SmallWebRTC + signed token) with a live transcript and
  latency panel over SSE.
- Extension assignment; dialing 7xxx from the softphone reaches the right
  employee.

**Done when:** an employee created in the UI answers its extension with its
own persona and skills. A pipeline test with fake services proves routing
and tool wiring without keys.

### Phase 4: knowledge and AI-assisted setup (done)
- Website crawl + extraction into a business profile draft with citations;
  review UI.
- File and text sources; chunking, fastembed, Qdrant indexing with tenant
  filter; `search_knowledge` skill; "ask the knowledge base" box.
- Onboarding wired end to end: URL → profile → first employee in under 5
  minutes.
- Tests: SSRF guard, extraction against saved fixture pages, Qdrant tenant
  isolation, retrieval quality on a small labelled set (recall@k in the
  README).

### Phase 5: simulations (done)
- Scenario model, starter suites per role, the simulated caller (Claude +
  TTS/STT), SIP mode through the Asterisk loopback, fast text mode.
- Checks: task success, TTFA p50/p95 from the caller side, interruption
  handling, hallucinated bookings/promises.
- UI: suites, run, results table, link to each conversation; optional
  publish gate.
- README: the results table from a real run of the starter suites.
- As built: the gate is per suite and set by admins, and it blocks (rather
  than warns) until a run passes on the exact draft. TTFA is a reported
  metric, not a pass/fail check. Results tables wait for API keys.

### Phase 6: conversations and analytics (done)
- Recording per leg, post-call transcript, summary, CRM note, labels, QA
  scorecard against an editable rubric, promise check.
- Conversations list and detail (player + synced transcript + latency +
  tool audit); overview dashboard; usage counters.
- Webhooks (`conversation.completed`, `appointment.created`,
  `message.created`) with signing and retries.
- Analytics accuracy measured against simulation ground truth (README
  table).
- As built: recordings are stereo WAVs from the voice pipeline (caller and
  employee channels) rather than Asterisk MixMonitor legs, so browser test
  calls get them too. The accuracy table waits for API keys.

### Phase 7: telephony features (done)
- Transfer with no-answer fallback, DTMF to a person, recording settings and
  announcement, silence and max-length handling.
- Per-workspace SIP trunk and DID → employee mapping in the UI.
- Screenshots, final README pass.
- As built: Asterisk moved to 22.11.0 LTS, compiled from source in the
  image, because 20.6 doesn't forward DTMF over AudioSocket. 22 also drops quiet AudioSocket sessions
  after 2 s, so the runtime sends a silence keepalive. Non-zero keypad
  digits go to the employee as one typed entry.

### Later (not scheduled)
Agency layer (organizations above workspaces, white-label, plan limits);
Google Calendar / Cal.com sync; SMS follow-ups; web chat channel reusing the
employee config; outbound calls.

---

## 13. Risks and open questions

- **Latency of Claude Opus at low effort for voice.** Measured per turn from
  the start. If TTFA is too high, the config already allows a different model
  per employee, and the README will show the measured trade-off rather than a
  guess.
- **WebRTC vs phone latency are not comparable.** The builder's browser
  calls skip the PSTN/SIP leg. The UI labels them as such; reported latency
  numbers come from SIP simulations.
- **The single Asterisk is shared by all tenants.** Extensions are global
  (7000–7999), and trunk configs are rendered per workspace. Enough for a
  portfolio deployment; scaling out would mean several voice runtimes and
  an Asterisk per region.
- **Website extraction quality varies.** Owners always review; nothing
  extracted goes live without a person accepting it.
- **Local embeddings on CPU** are fine for small knowledge bases (hundreds of
  pages per workspace). Bigger tenants would switch to an API embedding
  model behind the same interface.
