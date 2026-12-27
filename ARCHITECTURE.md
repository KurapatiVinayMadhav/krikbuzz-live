# Krikbuzz Live - Architecture

This document explains how the system is put together, which invariants it protects, and where the sharp edges are. It describes the code that exists in this repository - not aspirations.

---

## 1. Goals and non-goals

**Goals**
- A genuinely live cricket match centre: every ball persisted, broadcast, replayable after reconnect, with no duplicate or out-of-order deliveries.
- Correct competition mechanics: predictions lock atomically when an over starts, over runs include extras, points are awarded once, leaderboard updates live.
- Honest AI: commentary never blocks the score; LLM output is validated; fallback is clearly labelled; Ask AI answers only from stored match facts and refuses everything else.
- Submission-ready engineering: real PostgreSQL tests, load test script with measured results, Docker/Render deployment config, security basics and clear docs.

**Non-goals for this submission**
- Horizontal scaling with Redis (designed below, not implemented).
- Multiple simultaneous matches beyond the seeded `demo` match (the engine and API are keyed by `match_id`, but only `demo` is seeded and simulated).
- Production identity features (email verification, password reset, refresh tokens, OAuth).
- Real cricket data feeds. All teams, players, venue and results are fictional.

---

## 2. System overview

```mermaid
flowchart LR
    subgraph Browser["Browser (React 18 + Vite)"]
        UI[Pages & Components]
        AUTH[AuthContext]
        HOOK[useMatchSocket]
        UI --> AUTH
        UI --> HOOK
    end

    subgraph Server["FastAPI process (single Uvicorn worker)"]
        API[REST routers]
        WS["/ws endpoint"]
        HUB[WebSocketManager]
        SIM[DemoSimulator task]
        MATCH[MatchService + per-match asyncio.Lock]
        CW[CommentaryWorker queue + task]
        PRED[PredictionService]
        CHAT[Chat + moderation]
        ASK[AskService]
        AIS[AIService]
        HUB --> WS
        SIM --> MATCH
        API --> MATCH
        MATCH --> HUB
        MATCH --> CW
        CW --> HUB
        CW --> AIS
        API --> PRED
        API --> CHAT
        API --> ASK
        CHAT --> AIS
        ASK --> AIS
    end

    DB[(PostgreSQL 16)]

    HOOK -- "GET /api/* (history, match, leaderboard, chat)" --> API
    HOOK -- "WS /ws?matchId=demo&since=N" --> HUB
    AUTH -- "signup / login / me" --> API
    UI -- "predict / chat / ask" --> API
    API --> DB
    MATCH --> DB
    PRED --> DB
    CHAT --> DB
    ASK --> DB
    CW --> DB
    AIS -. "HTTPS only if API key configured" .-> LLM[(Groq / Gemini)]
```

Everything except the optional LLM calls runs in one process against one PostgreSQL database.

### Why one process?
WebSocket rooms (`WebSocketManager._rooms`), per-match `asyncio.Lock`s, per-user chat locks, the bounded commentary queue and the simulator task all live in process memory. Running two workers would give clients different room sets, a second simulator and separate chat locks. The Dockerfile and docs therefore pin **one Uvicorn worker** and **one instance**. Scaling out is discussed in section 15.

---

## 3. Data model

Defined in `backend/app/models.py`; tables are created with `Base.metadata.create_all` at startup (no Alembic migrations yet).

| Table | Purpose | Key constraints / notes |
| --- | --- | --- |
| `users` | Fans and admins | unique `email`; `role` in `fan` / `admin`; bcrypt `password_hash` |
| `matches` | Match metadata and squads | `id` text PK (`demo`), teams, venue, `overs_per_innings`, `match_info` |
| `players` | Fictional squads | per-match player rows with `team`, `batting_order`, `role` |
| `match_state` | Single-row authoritative live state | `cycle`, `innings`, `runs`, `wickets`, `legal_balls`, `current_over`, `balls_in_over`, `over_has_delivery`, striker/non-striker positions, `bowler_id`, `status`, `target`, first-innings summary, `last_result`, **`last_seq`** |
| `innings` | One row per cycle + innings number | batting/bowling team, runs, wickets, legal balls, target, status, timestamps |
| `balls` | Immutable delivery history | unique `(match_id, seq)`; stores delivery fields, score snapshot, commentary fields (`commentary`, `commentary_source`, `commentary_status`) and milestone flags |
| `predictions` | Fan over predictions | unique `(match_id, cycle, innings, over_number, user_id)`; `bucket`, `status` (`pending`/`scored`/`void`), `points_awarded`, `actual_bucket`, `actual_runs`, timestamps |
| `chat_messages` | Persisted, moderated fan chat | `user_id`, `user_name`, `text`, `moderation_mode`, `created_at` (indexed for rate-limit queries) |

`Ball` rows double as the authoritative ball-by-ball history for REST and WebSocket replay. Their `seq` is monotonic per match across cycles and is stored in `match_state.last_seq`.

---

## 4. Delivery pipeline (the critical path)

`backend/app/services/match_service.py` owns delivery processing. All entry points - the simulator task and `POST /api/matches/{id}/simulate` - call `MatchService.simulate_delivery(match_id, delivery_or_none)`.

```mermaid
sequenceDiagram
    participant S as Simulator / Admin API
    participant M as MatchService
    participant DB as PostgreSQL
    participant H as WebSocketManager
    participant Q as CommentaryWorker
    S->>M: simulate_delivery(match_id, optional DeliveryInput)
    M->>M: acquire per-match asyncio.Lock
    M->>DB: BEGIN; SELECT match_state FOR UPDATE
    M->>M: engine.apply_delivery(state, delivery)
    Note over M: legal ball, runs, extras, wicket,<br/>strike rotation, over/innings completion
    M->>DB: insert Ball(seq = state.last_seq + 1, snapshot)
    opt over, innings or match completed
        M->>DB: finalize over -> score pending predictions (row locks),<br/>void unstarted overs on innings end, update innings
    end
    M->>DB: update match_state (new seq, cycle/innings reset if needed); COMMIT
    M->>M: release asyncio.Lock
    M->>H: broadcast ball event immediately
    M->>Q: enqueue commentary job (put_nowait, bounded)
    opt over_has first delivery
        M->>H: broadcast prediction_locked
    end
    M->>DB: build fresh match summary (+ leaderboard if points changed)
    M->>H: broadcast match_status (innings_break / match_complete / null)
    M->>H: broadcast leaderboard if changed
    Q-->>H: later: broadcast commentary event
```

Properties this guarantees:
- **Persistence before broadcast.** A ball is committed before any client sees it. Replay can always find it.
- **One ball at a time.** The per-match `asyncio.Lock` serialises simulator and admin deliveries in-process; `SELECT ... FOR UPDATE` on `match_state` protects the row against other database writers.
- **Score is never blocked by AI.** The commentary job is queued after the ball event is queued; the LLM call happens in a separate worker task.
- **Snapshots are coherent.** `Ball` stores the score/wickets/overs after the delivery, milestone flags and result summary, so replaying old balls never mutates history.

### Cricket rules implemented (`cricket_engine.py`)
- 5 overs per innings (configurable), 10 wickets, legal balls counted for over completion.
- Allowed bat runs: 0, 1, 2, 3, 4, 6. Wides add 1 run plus any extra runs and are not legal balls; no-balls add 1 penalty run plus bat runs and are not legal balls; byes/leg-byes are not simulated (extras are wides/no-balls).
- Strike rotates on odd runs (including odd bat runs on a no-ball) and at the end of an over.
- Wickets: bowled, caught, lbw, stumped, run out. Batting side is all out at 10 wickets.
- Innings ends on 10 wickets, full overs, or target chased. Second innings ends the game; result computed (`won by N runs`, `won by N wickets`, tie).
- A new `cycle` starts immediately after the second innings with the same `match_id`, reset scores/innings, and `seq` continues increasing.

---

## 5. Simulator

`backend/app/simulator.py`:
- `generate_delivery(rng)` produces a realistic random delivery:
  - wide with 3% probability (0 or extra runs), no-ball with 2% probability (bat runs 0/1/4/6), otherwise legal delivery;
  - wicket probability ~5.5% on legal balls (weighted bowled 40%, caught 36%, lbw 14%, stumped 10%);
  - legal scoring weights favour dots and singles, with fours ~13% and sixes ~7%.
- `DemoSimulator` is one `asyncio.Task` started in FastAPI lifespan when `SIMULATOR_ENABLED=true`. It loops forever, sleeps `SIMULATOR_INTERVAL_SECONDS` (default 2.5 s), calls `match_service.simulate_delivery("demo")`, catches and logs exceptions without exiting, and stops cleanly in lifespan shutdown.
- It never writes to the database or WebSockets directly - it goes through the same authoritative service as the admin endpoint.

---

## 6. Predictions: locking, scoring, voiding

`backend/app/prediction_service.py` + `predictions` router.

### Submission flow
1. Validate body (`innings` 1-2, `over` 1-50, `bucket` in `0-5`, `6-10`, `11+`).
2. Acquire per-match `asyncio.Lock` (serialises with `simulate_delivery` in this process).
3. Lock the `match_state` row with `SELECT ... FOR UPDATE`.
4. Derive target over semantics from locked state:
   - `upcoming_over = current_over + 1` if the current over already has a delivery, otherwise `current_over`.
   - A request is accepted only for the match's current cycle/innings and only while the requested over is the upcoming over **and has not started** (`over` in progress with `balls_in_over > 0` or `over_has_delivery` rejects it).
   - If the innings has completed early (`upcoming_over is None`), reject.
5. Insert the prediction (`pending`). Unique constraint `(match_id, cycle, innings, over_number, user_id)` plus the lock prevents duplicates; a duplicate returns 409. The unique violation path also handles races defensively.
6. Commit, release, broadcast fresh leaderboard (a new predictor changes prediction counts).

Late or wrong-over attempts return 409; duplicate returns 409; locked because over started returns 409; invalid bucket returns 422.

### Over finalisation (in `MatchService`, inside the same transaction as the last ball of the over)
- `SELECT ... FOR UPDATE` on pending predictions for that match/cycle/innings/over.
- Actual over runs = sum of `runs` of **all** deliveries in the over, including wides and no-balls (reconstructed from the persisted ball rows so the score is auditable).
- Actual bucket via `bucket_for_runs`: 0-5, 6-10, 11+.
- For each pending prediction: `points = bucket_distance == 0 ? 10 : bucket_distance == 1 ? 3 : 0`; status becomes `scored`; `scored_at` set; `actual_bucket` and `actual_runs` recorded.
- Because rows are selected `FOR UPDATE` and updated from `pending` only, a second finalisation (or a concurrent admin request) cannot award points twice.

### Early innings end
If an innings ends before all overs are bowled:
- The over in progress is finalised and its predictions scored using the runs actually bowled (including if the innings ended on the first ball - a 0-run over is still scored).
- Pending predictions for overs that never started are marked `void` with `points_awarded = 0`.
- The next innings (or next cycle) accepts new predictions; leaderboard totals remain the sum of `points_awarded` across all rows for the match.

### Leaderboard
`fetch_leaderboard` aggregates persisted predictions by user: total points (sum), prediction count (includes void/pending picks as "picks"; ranking uses points desc, predictions desc, name asc). It is broadcast on new submission and whenever scoring/voiding changes points.

---

## 7. WebSocket hub and replay protocol

`backend/app/websocket_manager.py`. Each connected client owns a bounded `asyncio.Queue(queue_size=500)` and a `last_sent_seq`. `broadcast()` is synchronous (`put_nowait`) so a slow client can never block delivery to others; a full queue causes that client to be dropped and closed with code 1013.

### Connection algorithm (`handle_connection`)
1. Accept; load match summary (unknown match -> error + close 4404).
2. Create `ClientConnection` with `last_sent_seq = since`; **register it first** so every broadcast from now on is buffered in its queue.
3. In a DB session, capture `high_water = COALESCE(MAX(seq), 0)` and a fresh `sync_summary`; send the `sync` event (`high_water`, `server_last_seq`, `state`).
4. In another DB session, select `Ball` rows with `seq > since AND seq <= high_water` ordered ascending and send each; update `last_sent_seq`.
5. Synchronously drain the private queue: split ball events from other events; keep ball events with `seq > last_sent_seq`, keyed by seq (de-duplicates), sort ascending and send; then send other buffered events (non-ball events such as `leaderboard`, `prediction_locked`, `match_status`, `chat` - they are point-in-time notifications and may be superseded by later/next events, and the client always has authoritative `state` from sync).
6. Set `replaying = False`, start `_sender_loop` and `_receiver_loop`. The sender loop checks `seq > last_sent_seq` again for every ball before sending, so a ball committed before the high-water read but broadcast after it cannot be delivered twice.
7. On disconnect/exception, unregister and cancel both tasks in `finally`.

### Invariants
- Ball `seq` delivered to any client is strictly increasing and never duplicated.
- Every committed ball with `seq > since` is delivered (history, buffered, or live).
- Message ordering across types is not globally guaranteed: the score-bearing `ball` event arrives first, and the corresponding `commentary` arrives separately later; clients merge by `seq`.

### Other events sent by the server
| Event | When | Key fields |
| --- | --- | --- |
| `sync` | On every connection | `since`, `high_water`, `server_last_seq`, `state` (summary) |
| `ball` | Immediately after commit | see README contract + event metadata |
| `commentary` | After async generation/persistence | `seq`, `commentary`, `source` (`llm`/`fallback`), `status` (`ok`/`fallback`) |
| `prediction_locked` | First ball of an over | `cycle`, `innings`, `over` |
| `match_status` | After each ball once summary is built | `reason` (`null`/`innings_break`/`match_complete`), `state` |
| `leaderboard` | New prediction or points change | `leaderboard` array |
| `chat` | After moderation + persistence | `message` object |
| `error` | Invalid/missing match etc. | `detail` (then close 1008/4404) |
| `pong` | Reply to text `"ping"` | - |

Connection hygiene: `since` must be digits (else 1008); values are clamped to PostgreSQL int max for clamping queries. Server sends `pong` through the same per-client queue.

---

## 8. Async commentary pipeline

`backend/app/services/commentary_worker.py`:
- `CommentaryWorker` owns a bounded `asyncio.Queue` (default 200) and one background task started in lifespan.
- `MatchService._publish` calls `enqueue(ball_event)` immediately after broadcasting the ball. If the queue is full, the oldest job is dropped (bounded memory) and a warning is logged; API requests never fail because of this.
- Worker loop:
  1. receives job; runs `AIService.generate_commentary(ball_event)`.
  2. `AIService` either calls the configured provider (Groq/Gemini, timeout 12 s) and validates the result, or uses `fallback_commentary(job)`; source is `"llm"` or `"fallback"`.
  3. Loads the `Ball` row by `(match_id, seq)`; if missing (e.g. DB reset), skips safely.
  4. Persists `commentary`, `commentary_source`, `commentary_status` (`ok` for llm, `fallback` otherwise); commits.
  5. Broadcasts `{"type":"commentary","match_id","seq","commentary","source","status"}`.
  6. On any failure, deterministically generates fallback text and tries to persist/broadcast it; failures are logged, never crash the worker.
- Because jobs carry the ball snapshot, commentary is stable for historical replay: REST `/balls` returns stored commentary (or null while pending), and clients merge the separate `commentary` event by seq.

### Providers (`ai_service.py`)
- `LLM_PROVIDER=auto`: Groq if `GROQ_API_KEY`, else Gemini if `GEMINI_API_KEY`, else no provider (`None`).
- Groq uses `POST {base}/chat/completions` with the model from config; Gemini uses `POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent` with the key header. Both use `httpx.AsyncClient` with configured timeout.
- Commentary validation rejects empty/overlong output, wrong player names, contradictory runs/wickets/milestone claims; any rejection or network error falls back. Details and prompts are in [AI_USAGE.md](AI_USAGE.md).
- If no provider is configured, `generate_commentary` immediately returns deterministic fallback text with source `"fallback"` (no network call).

---

## 9. Ask AI grounding

`backend/app/services/ask_service.py`:
- Intent detection is deterministic (regex/keyword based) over stored facts: current score, top scorer, most wickets, sixes/fours, run rate, last over, batting team, target/chase, current bowler/batters, plus explicit future/unknown refusals (winner, predict, tomorrow, weather, etc.).
- Refusals return `source: "deterministic_refusal"`, `grounded: false` and never call the LLM.
- For allowed intents, `_load_context` reads the match summary, cycle balls, over summaries and player stats from PostgreSQL; `_build_answer` computes verified fact JSON and a deterministic sentence.
- `AIService.format_grounded_answer(question, facts, fallback_answer)`:
  - no provider -> `(fallback_answer, "fallback")`;
  - provider -> ask LLM to rephrase using only verified facts; `validate_grounded_answer` checks that numbers in the output are supported by facts (or rejects and falls back);
  - any error/rejection -> `(fallback_answer, "fallback")`.
- Answer is returned as `{answer, source, intent, grounded}`. Numbers always originate from server code.

---

## 10. Chat: rate limit, moderation, persistence

`backend/app/routers/chat.py` + `moderation_service.py`:
1. Require Bearer user; validate match exists; Pydantic trims text and enforces 1-280 characters (whitespace-only -> 422).
2. Per-user `asyncio.Lock` serialises that user's sends within the process.
3. Query `COUNT(chat_messages)` for the user where `created_at >= now - 10s`. If >= 5, raise 429 with `Retry-After: 10` **before** moderation or persistence.
4. `moderate_text(text, ai_service)`: deterministic rules always run (slurs/abuse/self-harm/spam patterns etc.); if a provider is configured, an LLM classification is attempted within `MODERATION_TIMEOUT_SECONDS` and can only add blocks (rules remain as safety net/fallback). Blocked -> 422 generic message; nothing is inserted or broadcast.
5. Insert, commit, refresh, serialize, then broadcast `chat` to the match room. Return same message object to sender (frontend de-duplicates by id when the WS echo arrives).
6. Historical messages served by `GET /api/matches/{id}/chat?limit=...` (max 100, chronological).

Rate limiting is enforced against persisted rows (survives restart) plus the in-process lock; multi-instance deployments would need a shared counter/lock.

---

## 11. Auth and security

- Passwords hashed with bcrypt (`bcrypt` library); login uses a dummy verify for unknown emails to reduce timing/user-enumeration differences.
- JWT HS256 (`PyJWT`) with `sub` = user id, expiry from `ACCESS_TOKEN_EXPIRE_MINUTES`; `get_current_user` loads user from DB each request, checks role for admin routes.
- Public signup always creates `role="fan"` ignoring any supplied role. Admin is only seeded from environment when `ADMIN_PASSWORD` is non-empty.
- Security headers middleware sets `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `X-Frame-Options: DENY`.
- Unhandled exceptions return generic `{"detail":"Internal server error"}` (details logged server-side only).
- CORS allow-list from `CORS_ORIGINS`; production same-origin deployment needs none.
- Chat is rendered as text by React, never `dangerouslySetInnerHTML`.
- Secrets only via env; `.env` is git- and docker-ignored; `/api/meta` exposes AI mode/provider/model but no keys.
- Startup validation rejects weak JWT secrets in production and invalid numeric ranges.
- `database.py` normalises host-provided PostgreSQL URLs (`postgres://` -> `postgresql+asyncpg://`) and translates `sslmode=require` into an asyncpg SSL context.

---

## 12. Frontend architecture

- **Routing**: `/` landing, `/login`, `/signup`, `/match/:matchId`, `/match` redirect, `*` 404. React Router 6. Auth pages preserve `location.state.from` to return users to the match they came from.
- **AuthContext**: stores `{token, user}` in `localStorage` (`krikbuzz.auth`, validated via `GET /api/auth/me` on load; network failure keeps the cached session, 401 clears it), listens to `storage` events for cross-tab logout, exposes `login/signup/logout`.
- **`useMatchSocket(matchId)`** is the single real-time source of truth for the dashboard:
  - Keeps `balls` (map by seq, sorted), separate `commentary` map by seq, `match` summary, `leaderboard`, `chatMessages`, connection state, prediction lock events, milestone banners and initial loading/error.
  - Persists last processed seq per match in `localStorage` (`krikbuzz.lastSeq.<matchId>`), passing it as `since` on reconnect/reload.
  - Initial load runs REST (`GET /match`, `/balls?since=0`, `/leaderboard`, `/chat`) in parallel with the WebSocket; merge is idempotent by seq/id and never downgrades known commentary to null.
  - On `sync`: resets backoff and shows Live. If `server_last_seq < stored seq` (database reset/reseed), it clears stale local balls/commentary, fast-forwards the cursor and reloads history/side data from REST.
  - On `ball`: merges by seq; if `seq > previous + 1`, triggers gap back-fill via `GET /balls?since=previous` (guarded against concurrent recovery); updates cursor; calls `onLiveBall` only for balls newer than the connection's high-water mark (so replayed balls don't fire duplicate toasts).
  - On `commentary`: attaches text/source/status by seq. On `leaderboard`, `chat`, `mock prediction_locked`, `match_status`: updates corresponding state.
  - Reconnect: exponential backoff `500 ms * 2^(attempt-1)` capped at 10 s, ±20% jitter, reset on successful sync; browser `online` triggers immediate reconnect, `offline` pauses; close codes 1008/4404 stop reconnecting and show an error. Sends text `"ping"` every 25 s.
- **Dashboard (`Dashboard.jsx`)**: always shows header + title bar + scoreboard; below, desktop shows a two-column grid (scoreboard/stats/commentary left; predictions, leaderboard, chat, Ask AI right). Under 1024 px CSS hides non-active panels while the bottom tab bar switches via local `tab` state (`Live` = stats + commentary; other tabs map to their panel). Toasts and the innings banner are driven from hook events.
- **PredictionsPanel**: loads `/predictions/me` when innings/cycle/upcoming over/lock event changes; disables buckets after a pick; shows current pick, points, and recent picks with statuses and points; handles 401/409/422 messages. (It refreshes lazily on lock events and next-over changes; scored actuals appear when refetched.)
- **ChatPanel / AskPanel / Leaderboard / Scoreboard / MatchStats / CommentaryFeed**: controlled local state + props; loading, empty, disabled and error states; ARIA live regions for score, chat, ask thread, toasts, banners; inputs labelled; visible focus.
- **Accessibility basics**: semantic landmarks (`header`, `main`, `nav`, `section`), skip-free but labelled controls, `aria-live` score, `aria-pressed` toggles, `aria-invalid`/`aria-describedby` on auth fields, visible `:focus-visible` outline, reduced-motion media query. Known gap: mobile tablist lacks roving tabindex/arrow keys.

---

## 13. Failure modes and recovery

| Failure | Behaviour |
| --- | --- |
| Client loses network / server restarts | Socket closes; hook backs off and reconnects with `since=lastSeq`; server replays missed balls, buffers new ones, live resumes. Cached match state renders meanwhile with Reconnecting pill. |
| Client misses a broadcast while connected (gap) | Hook detects `seq > lastSeen + 1`, fetches REST missing range, merges. |
| DB reset while a browser has stale seq | `sync.server_last_seq < stored seq` resets local feed and refetches from REST. |
| Slow WebSocket client | Its bounded queue fills; hub drops and closes that client without affecting others; client reconnects/replays. |
| LLM timeout/error/bad output | Commentary worker falls back to deterministic template; Ask AI falls back to deterministic grounded answer; both labelled fallback. |
| Commentary worker DB error | Error logged; ball score and feed continue; commentary row may stay pending and later replay/REST shows null commentary. |
| Simulator delivery exception | Caught/logged inside task loop; loop continues after interval. |
| Duplicate prediction race | Per-match lock + row lock + unique constraint -> second attempt 409, no duplicate row/points. |
| Over finalisation invoked twice | Only `pending` rows are updated under `FOR UPDATE`; already-scored rows are untouched. |
| Chat spam / burst | 5 msgs/10 s per user returns 429; per-user asyncio lock closes same-process race; persisted counts survive restart. |
| Chat abuse | Rules block deterministically; LLM moderation can add blocks; 422 returned, nothing stored/broadcast. |
| Unknown match / invalid WS params | 404 for REST; WS error event + close 4404/1008; UI error state without reconnect hammering. |
| Invalid env in production | Startup raises with clear message (weak JWT secret, bad ranges). |

---

## 14. Testing architecture

- `tests/conftest.py` starts a real uvicorn server in a background task on an ephemeral port inside the pytest session event loop, with a PostgreSQL test database (`krikbuzz_test`), `SIMULATOR_ENABLED=false`, `LLM_PROVIDER=none`, and minimal fast settings. Fixtures expose sync/async HTTP clients, bearer helpers, signup/admin login helpers.
- `reset_database` (autouse) drops and recreates the schema and reseeds before each test, so tests are isolated despite sharing a server.
- AI tests inject fake providers/services to verify request construction, output validation, fallback and timeout behaviour without external network calls.
- WebSocket tests connect real `websockets` clients to the test server, exercise reconnect/replay and simulate a slow AI provider to prove ball delivery is not blocked.
- `pytest.ini`: `asyncio_mode=auto`, fixture and test loop scope `session`, pytest-asyncio 1.5.0. Sharing one loop across uvicorn, SQLAlchemy async engine and tests is essential; earlier pytest-asyncio 0.25 setup ran unmarked tests on per-function loops and produced intermittent timeouts (diagnosed and resolved).
- `scripts/realtime_load_test.py` is an independent black-box harness (stdlib + `websockets`) suitable for any deployed URL: 50 clients, measured sync latency, live fan-out skew, ordering/duplicate/gap checks, forced reconnect/replay and JSON output.

---

## 15. Scaling path (not implemented)

The single-process design is deliberate for a competition demo. To scale beyond one instance:

1. **Redis Pub/Sub or Streams** for WebSocket fan-out: each instance subscribes to match channels and forwards events to its own local clients. `WebSocketManager.broadcast` would publish to Redis instead of only local queues. Replay/high-water still comes from PostgreSQL; per-client dedup logic is unchanged.
2. **Simulator leader election**: only one instance may run the simulator (e.g. Redis lock or a dedicated worker deployment). Admin simulate requests can still run on any instance as long as DB row locks (`FOR UPDATE`) remain the source of truth; the per-match `asyncio.Lock` becomes an optimisation only.
3. **Distributed locks/rate limits**: replace chat rate limiting with Redis counters or a sliding window; keep persisted counts as audit. Prediction correctness already relies primarily on PostgreSQL row locks + unique constraints, so multiple API instances are safe with one simulator leader.
4. **Sticky sessions or shared rooms**: with Redis fan-out, rooms are global, so sticky sessions are optional; without Redis, sticky sessions plus a single simulator are required.
5. **Migrations**: introduce Alembic instead of `create_all`.
6. **Read replicas/caching** for `/matches` and `/leaderboard` if read volume grows.

No Redis code exists in this repository; the above is a design path only.

---

## 16. Key decisions and trade-offs

| Decision | Why | Trade-off |
| --- | --- | --- |
| In-process hub instead of Redis | Meets requirements simply and deterministically for a demo; no extra infra; race-free replay lives beside the DB queries | Single instance; no horizontal scale |
| Per-match `asyncio.Lock` + DB row locks | In-process lock serialises simulator/admin cleanly; `FOR UPDATE` is the real guard and keeps DB consistent even under multiple writers | Extra round trips per ball; fine at 0.4 balls/s |
| Commentaries separate from ball events | Score updates are never held up by LLM latency; stored commentary upgrades via REST/replay | Two events to merge on client; short window where commentary is pending |
| Client merges by seq and stores cursor | Idempotent, resilient to reload/reconnect/gaps/reset | Client-side logic is more involved (encapsulated in one hook) |
| Deterministic grounding for Ask AI | Zero hallucinated stats; works with or without keys; refusal is easy to explain | With an LLM it rephrases rather than doing open-ended reasoning; only supported intents |
| Rules-first moderation | Blocks abuse even without an LLM; LLM is an optional extra layer | Rule lists need maintenance; adversarial obfuscation may pass rules |
| Fallback labelled in API/UI | Honest reporting; judges/users can see whether an LLM was used | No pretending AI when keys are absent (intended) |
| Single image serving SPA + API | One URL, one origin, no CORS in production, simpler Render/Docker deploy | Frontend and backend deploy together; no CDN-specific tuning |
| `create_all` instead of Alembic | Keeps first-run setup trivial for judges | Schema evolution needs migrations later |
| Session-scoped event loop in tests | Matches uvicorn + async SQLAlchemy engine loop; removes flaky cross-loop timeouts | Slightly slower full suite (~3 min with schema reset per test) |
