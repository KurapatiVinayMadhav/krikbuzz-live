# Krikbuzz Live

**A competition-ready, real-time cricket match centre**: a fictional T20 between **Bengaluru Blazers** and **Hyderabad Hawks** that plays itself ball-by-ball, with live scorecards, AI commentary, over predictions, a real-time leaderboard, moderated fan chat and a grounded **Ask AI** assistant.

> Every ball is persisted, broadcast over a native WebSocket, replayed safely after disconnects, and scored atomically in PostgreSQL.
>
> **AI honesty:** commentary and Ask AI use Groq or Gemini when an API key is configured. With no key (as in the environment this was built in), both fall back to clearly labelled deterministic logic. Nothing in this repo claims a real LLM was used when it was not. See [AI_USAGE.md](AI_USAGE.md).

---

## Live deployment status (honest)

| Item | Status on 2026-12-27 |
| --- | --- |
| GitHub repository | Public: <https://github.com/KurapatiVinayMadhav/krikbuzz-live> |
| Public live URL | **Not yet deployed** - no Render account/token or billing access was available in this environment |
| Deployment config | Ready: multi-stage `Dockerfile`, `render.yaml` Blueprint, `docker-compose.yml`; the image/compose stack was built and smoke-tested locally |
| Real LLM provider | **Not exercised live** - no `GROQ_API_KEY` or `GEMINI_API_KEY` was available. Deterministic fallback is active: Ask AI returns `source: "fallback"`, commentary events carry `source: "fallback"`, and `/api/meta` reports `mode: "deterministic_fallback"` |
| Backend tests | **203 passed** in 204.48 s against real PostgreSQL + a real uvicorn server |
| Realtime load test | **PASS** against the final Docker image - 50 concurrent WebSocket clients, 10 reconnects, 0 duplicates, 0 gaps, fan-out skew p95 13.83 ms |

Exact Render steps are in [Deployment](#deployment) below. No secrets are stored in Git.

---

## What is in the box

### Fan-facing features
- **Landing page** with a live teaser card polled from the demo match API.
- **Fan accounts** (signup/login, bcrypt-hashed passwords, JWT bearer tokens, persisted session). Public signup can only create `fan` accounts.
- **Live match centre** (`/match/demo`):
  - Sticky header with connection pill (**Live / Connecting / Reconnecting (try N) / Offline / Disconnected**).
  - **Scoreboard** with ARIA `aria-live="polite"` score, timed-out chase equation (need X from Y balls, RRR), batters at the crease, bowler figures and this-over ball chips.
  - **Match stats** - top scorer, top wicket-taker, fours/sixes/extras, run rate, recent overs.
  - **Ball-by-ball commentary** newest first, with key-moments filter and an **AI / Auto · fallback** label on every entry.
  - **Predict the next over** - 0-5, 6-10 or 11+ runs. One pick per user per over; picks lock atomically at the first ball of the over. Exact = 10 pts, adjacent = 3 pts, other = 0 pts. My picks list shows pending / scored / void, actual runs and points.
  - **Live leaderboard** - pushed over WebSocket whenever points or prediction counts change.
  - **Fan chat** - room history on load, real-time broadcasts, 5 messages / 10 s / user rate limit, AI/rule moderation, XSS-safe rendering.
  - **Ask AI** - grounded on stored stats; refuses unknown or future questions; tags answers as `AI answer`, `Auto answer · fallback` or `Not answered · out of scope`.
  - **Wicket toast**, **predictions-locked toast** and **innings-break / game-complete banner**.
- **Mobile-first layout**: on screens under 1024 px the fan zone becomes five bottom tabs - **Live, Predictions, Leaderboard, Chat, Ask AI** - while the scoreboard stays at the top. Desktop uses a two-column dashboard.
- **Resilience**: localStorage sequence cursor, exponential-backoff reconnects with jitter, gap back-fill from REST, server-reset reconciliation, offline/online listeners, loading skeletons, empty states and retryable error states.
- **PWA-lite**: web app manifest + theme colour + standalone display. Full offline scorecard caching and push notifications are **not** implemented.

### Backend features
- Exact REST + WebSocket contract (see [API reference](#api-reference)).
- **Authoritative cricket engine** for a 5-over innings, 10 wickets, wides/no-balls, strike rotation, over-end swaps, innings breaks, super-over-free looping games with a new `cycle` and monotonic `seq` on the same `demo` match ID.
- **Single simulator task** started from FastAPI lifespan, one delivery every 2.5 s, loops forever.
- **Replay-safe WebSocket hub**: register -> capture high-water mark -> history (`since < seq <= high_water`) -> buffered live events sorted and de-duplicated -> live sender loop. Slow clients are dropped, never allowed to block others.
- **Asynchronous commentary pipeline**: ball persisted -> ball broadcast immediately -> job queued (bounded queue) -> LLM or fallback text generated -> persisted -> separate `commentary` event broadcast. The score never waits for AI.
- **Atomic predictions**: per-match `asyncio.Lock` + PostgreSQL `SELECT ... FOR UPDATE`, unique constraint, row locks; over scoring and voiding happen exactly once when an over/innings ends.
- **Admin-only simulate** endpoint using the same `MatchService` engine and locks as the simulator (401 unauthenticated, 403 fan, 200 admin).
- Security basics: security headers, generic 500 responses, no stack traces in production responses, CORS allow-list, secrets only from env, production startup validation for JWT secret.

---

## Tech stack

| Layer | Choice |
| --- | --- |
| Frontend | React 18, Vite 6, React Router 6, native `WebSocket`, native `fetch`, lucide-react icons, self-hosted variable fonts (Space Grotesk + Inter) |
| Backend | Python 3.11, FastAPI 0.115, Uvicorn, SQLAlchemy 2 async, asyncpg, Pydantic 2, PyJWT, bcrypt |
| Database | PostgreSQL 16 (Docker locally, Render Postgres in production) |
| AI | Groq (OpenAI-compatible) or Gemini REST via one `AIService` abstraction; deterministic fallback when unavailable |
| Tests | pytest + pytest-asyncio, real PostgreSQL test DB, real uvicorn server, `websockets` client for WS tests |
| Packaging | Multi-stage Dockerfile (Node build -> Python runtime), Docker Compose, Render Blueprint |

---

## Project structure

```
krikbuzz-live/
├─ backend/
│  ├─ app/
│  │  ├─ main.py                 FastAPI app, lifespan, static SPA serving
│  │  ├─ config.py               Pydantic settings + production validation
│  │  ├─ database.py             Async engine + URL normalisation (postgres://, sslmode)
│  │  ├─ models.py               SQLAlchemy models
│  │  ├─ schemas.py              Pydantic request/response schemas
│  │  ├─ auth.py / dependencies.py  bcrypt, JWT, current user, admin guard
│  │  ├─ cricket_engine.py       Pure scoring rules, buckets, points
│  │  ├─ prediction_service.py   Submission, locking, scoring, voiding
│  │  ├─ simulator.py            Random delivery generator + single asyncio task
│  │  ├─ websocket_manager.py    Replay-safe hub + per-client queues
│  │  ├─ ai_service.py           Groq/Gemini/fallback providers + validators
│  │  ├─ moderation_service.py   AI moderation + deterministic rules
│  │  ├─ seed.py                 Idempotent demo match + admin seeding
│  │  ├─ routers/                auth, matches (+/ws), predictions, chat, admin
│  │  └─ services/               match_service, stats_service, ask_service, commentary_worker
│  ├─ tests/                     203 tests (engine, config, AI, auth, matches, predictions, chat, ask, admin, websocket)
│  ├─ requirements.txt / requirements-dev.txt / pytest.ini
├─ frontend/
│  ├─ src/
│  │  ├─ main.jsx, App.jsx
│  │  ├─ context/AuthContext.jsx
│  │  ├─ hooks/useMatchSocket.js
│  │  ├─ services/api.js
│  │  ├─ components/             Header, Scoreboard, MatchStats, CommentaryFeed,
│  │  │                          PredictionsPanel, Leaderboard, ChatPanel, AskPanel, Brand
│  │  ├─ pages/                  Landing, Dashboard, AuthPages, NotFound
│  │  ├─ styles/                 app.css, dashboard.css
│  │  └─ utils/format.js
│  ├─ public/                    favicon.svg, manifest.webmanifest
│  └─ package.json, vite.config.js, index.html
├─ scripts/
│  ├─ realtime_load_test.py      50-client WebSocket + reconnect load test
│  └─ load_test_results.json     Measured result from the final local run
├─ Dockerfile, .dockerignore, docker-compose.yml, render.yaml
├─ .env.example, .gitignore
├─ README.md, ARCHITECTURE.md, WALKTHROUGH.md, AI_USAGE.md
```

Deeper design details are in [ARCHITECTURE.md](ARCHITECTURE.md); a guided demo script and tested user journeys are in [WALKTHROUGH.md](WALKTHROUGH.md).

---

## Quick start (local development)

### Prerequisites
- Python 3.11+
- Node.js 20+ (built with Node 24)
- Docker Desktop (for PostgreSQL) **or** any PostgreSQL 14+ server

### 1. Clone and configure

```powershell
git clone https://github.com/KurapatiVinayMadhav/krikbuzz-live.git
cd krikbuzz-live
Copy-Item .env.example .env
```

Generate a real JWT secret and put it in `.env`:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Set in `.env`:
- `JWT_SECRET_KEY=<the generated value>`
- `ADMIN_EMAIL=admin@krikbuzz.dev`
- `ADMIN_PASSWORD=<choose a local admin password, at least 8 chars>` (leave empty to disable admin seeding)
- Leave `GROQ_API_KEY` / `GEMINI_API_KEY` empty to run in labelled deterministic fallback mode.

**Never commit `.env`.** It is listed in `.gitignore` and `.dockerignore`.

### 2. Start PostgreSQL

```powershell
docker compose up -d db
```

This starts PostgreSQL 16 on `localhost:5432` with user/password/database `krikbuzz` (local development credentials only).

### 3. Run the backend

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

On startup the app creates tables if missing, seeds the `demo` match and optional admin, starts the commentary worker and (if `SIMULATOR_ENABLED=true`) the demo simulator.

### 4. Run the frontend

In a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open **http://localhost:5173**. Vite proxies `/api` and `/ws` to `http://127.0.0.1:8000`.

### Production-style single process locally

```powershell
cd frontend
npm run build
cd ..\backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** - FastAPI serves the built React app and the API from one origin.

### Everything in Docker

```powershell
# .env must exist (compose reads it; the database URL is overridden to host "db")
docker compose up -d --build
```

Open **http://127.0.0.1:8000**. The `app` service overrides `DATABASE_URL`, `APP_ENV=production` and `FRONTEND_DIST_DIR=/app/frontend_dist`; all other values (JWT secret, admin password, AI keys, simulator flags) come from `.env`. Use the generated JWT secret as described above because production startup rejects weak secrets.

> **Run exactly one Uvicorn worker / one app instance.** WebSocket rooms, chat locks, the prediction match lock, commentary queue and simulator are in-process. Horizontal scaling requires Redis pub/sub or similar (see ARCHITECTURE.md - not implemented in this submission).

---

## Environment variables

All variables are documented in [`.env.example`](.env.example).

| Variable | Default | Purpose |
| --- | --- | --- |
| `APP_ENV` | `development` | `production` enables strict JWT secret validation |
| `DATABASE_URL` | `postgresql+asyncpg://krikbuzz:krikbuzz@localhost:5432/krikbuzz` | Accepts `postgres://`, `postgresql://`, `?sslmode=require` (normalised for asyncpg) |
| `JWT_SECRET_KEY` | dev-only placeholder | HS256 signing key; production requires unique value of 32+ chars |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `10080` | Token lifetime (7 days) |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed browser origins |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` | `admin@krikbuzz.dev` / empty | Admin seeded only when password is non-empty; never exposed via signup |
| `SIMULATOR_ENABLED` | `true` | Starts the single always-live simulator task |
| `SIMULATOR_INTERVAL_SECONDS` | `2.5` | Delay between simulated deliveries (0.2-60) |
| `OVERS_PER_INNINGS` | `5` | Match length (1-50) |
| `LLM_PROVIDER` | `auto` | `auto` (Groq if key, else Gemini if key, else none), `groq`, `gemini`, `none` |
| `GROQ_API_KEY`, `GROQ_MODEL`, `GROQ_BASE_URL` | empty, `llama-3.1-8b-instant`, Groq API | Groq configuration |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | empty, `gemini-2.5-flash-lite` | Gemini configuration |
| `AI_TIMEOUT_SECONDS` | `12` | Per-provider request timeout |
| `COMMENTARY_QUEUE_SIZE` | `200` | Bounded async commentary queue |
| `MODERATION_TIMEOUT_SECONDS` | `6` | LLM moderation timeout before rule-based fallback |
| `FRONTEND_DIST_DIR` | unset | Optional explicit path to built React files |

---

## API reference

Base URL locally: `http://127.0.0.1:8000`. All API errors are JSON `{"detail": "..."}` with conventional status codes.

### Auth
| Method & path | Auth | Behaviour |
| --- | --- | --- |
| `POST /api/auth/signup` | none | Body `{email, password, name}` -> `{token, user:{id,email,name,role:"fan"}}`. Any attempted role escalation is ignored. Duplicate email -> 409. Password 8-72 chars. |
| `POST /api/auth/login` | none | Body `{email, password}` -> `{token, user}`. Bad credentials -> 401. |
| `GET /api/auth/me` | Bearer | Returns current `{id,email,name,role}`. Extra convenience endpoint used by the frontend to validate cached sessions. |

### Matches & stats
| Method & path | Auth | Behaviour |
| --- | --- | --- |
| `GET /api/health` | none | `{"status":"ok"}` |
| `GET /api/meta` | none | App metadata, AI mode/provider, simulator config (no secrets) |
| `GET /api/matches` | none | List of match summaries; always includes `id: "demo"` |
| `GET /api/matches/{id}` | none | Full match summary used by the dashboard (score, chase, batters, bowler, stats, `upcoming_over`, `predictions_open`, `last_seq`) |
| `GET /api/matches/{id}/balls?since=<seq>` | none | `{"balls":[...]}` with `seq > since`, ascending. Each ball has required fields `seq`, `innings`, `over`, `ball`, `runs`, `is_wicket`, `is_legal` plus score/wickets/overs, commentary and metadata. |
| `GET /api/matches/{id}/leaderboard` | none | `[{rank, user_id, name, total_points, points, predictions, predictions_count}]` ordered by points desc |
| `GET /api/matches/{id}/chat?limit=50` | none | `{"messages":[...]}` latest messages in chronological order (limit 1-100) |

### Predictions
| Method & path | Auth | Behaviour |
| --- | --- | --- |
| `POST /api/matches/{id}/predictions` | fan Bearer | Body `{innings, over, bucket}` with bucket `"0-5" \| "6-10" \| "11+"`. Returns the prediction, `points_total` and `message`. |
| `GET /api/matches/{id}/predictions/me` | Bearer | `{match_id, points_total, predictions:[...]}` |

Rules enforced by `prediction_service.py`:
- The target over must be upcoming (or currently in progress before its first delivery). Once the over has started, submission is rejected with **409**.
- Only one prediction per user / match / cycle / innings / over - enforced by a unique DB constraint and row locking; a second attempt returns **409**.
- The over's runs include **extras** (wides + no-balls). Buckets: `0-5`, `6-10`, `11+`.
- Scoring: exact bucket **10**, adjacent bucket **3** (e.g. predicted `0-5`, actual `6-10`), otherwise **0**.
- When an innings ends before all scheduled overs are bowled, the over in progress is scored if it received at least one ball; predictions for overs that never started are marked **void** with 0 points. New innings/cycle predictions are separate.
- A new prediction submission broadcasts a fresh `leaderboard` event; scored overs broadcast an updated leaderboard and `prediction_locked` fires when a new over starts.

Example:

```bash
curl -X POST http://127.0.0.1:8000/api/matches/demo/predictions \
  -H "Authorization: Bearer $FAN_TOKEN" -H "Content-Type: application/json" \
  -d '{"innings":1,"over":2,"bucket":"6-10"}'
```

(Bash/Linux/macOS syntax. Windows PowerShell 5.1 strips embedded quotes from `curl.exe -d`; use the `Invoke-RestMethod` recipes in [WALKTHROUGH.md](WALKTHROUGH.md).)

### Chat
`POST /api/matches/{id}/chat` - Bearer required, body `{text}` (stripped, 1-280 chars).
- More than 5 messages in a rolling 10-second window -> **429** with `Retry-After: 10`.
- Blocked by moderation -> **422** generic message; blocked content is **never stored or broadcast**.
- Valid message -> persisted, broadcast as `{"type":"chat","message":{...}}`.
- Rendering is plain React text (`white-space: pre-wrap`), so HTML/script payloads are displayed literally.

### Ask AI
`POST /api/matches/{id}/ask` - no auth required, body `{question}` (2-300 chars) -> `{answer, source, intent, grounded}`.

Grounded intents: current score, top scorer, most wickets, sixes (and fours), run rate, last over, batting team (plus current bowler/batters, target/chase). Questions about future outcomes (winner, tomorrow, weather) or unknown topics are refused with `source: "deterministic_refusal"`, `grounded: false`.
- `source: "llm"` - LLM paraphrased the server-computed facts and passed validation.
- `source: "fallback"` - no LLM key or LLM output failed validation; the server's own fact-based sentence is returned.
- `source: "deterministic_refusal"` - out of scope / future question.

Every number in an answer comes from persisted deliveries; the LLM is never asked to calculate stats.

### Admin simulation
`POST /api/matches/{id}/simulate` - admin Bearer required, optional JSON body `{runs, extra_type, is_wicket, wicket_type}`.
- No/invalid auth -> **401**, fan token -> **403**, admin -> **200**.
- Uses the same `MatchService`, engine, locks, over-finalisation and prediction scoring as the simulator.
- Empty body lets the server generate a random realistic delivery.

### WebSocket
`WS /ws?matchId=demo&since=<seq>`

- Missing `matchId` / non-integer `since` -> accepted, `{"type":"error",...}`, closed `1008`.
- Unknown match -> `{"type":"error",...}`, closed `4404`.
- On connect the server sends:
  1. `sync`: `{type, match_id, since, high_water, server_last_seq, state}`.
  2. Replay balls with `since < seq <= high_water`, ascending.
  3. Buffered live events captured since registration, de-duplicated against replay and sorted by seq for balls.
  4. Live events.

**Ball event** (required fields bold):

```json
{
  "type": "ball", "match_id": "demo",
  "seq": 1234, "cycle": 12, "innings": 1, "over": 4, "ball": 2,
  "runs": 4, "is_wicket": false, "is_legal": true,
  "score": 67, "wickets": 3, "overs": "3.2",
  "commentary": null, "commentary_source": null, "commentary_status": "pending",
  "batter": "Arjun Rao", "bowler": "Harsh Vora", "batter_runs": 4, "extras": 0,
  "extra_type": null, "wicket_type": null,
  "over_complete": false, "innings_complete": false, "match_complete": false,
  "target": 71, "batting_team": "Bengaluru Blazers", "bowling_team": "Hyderabad Hawks"
}
```

Other server events: `commentary` (separate, arrives later), `match_status` (authoritative summary, `reason` may be `innings_break` or `match_complete`), `leaderboard`, `prediction_locked`, `chat`, `pong` (reply to client text `"ping"`).

**Reconnect algorithm** (full walkthrough in ARCHITECTURE.md):
register connection and start buffering live broadcasts -> read high-water `MAX(seq)` -> fetch history `since < seq <= high_water` ascending -> drain buffered events, drop balls `<= last_sent_seq`, sort and send remaining balls, then other buffered events -> switch to live loop that still checks `seq > last_sent_seq`. Result: ascending, gap-free, no duplicates, no missed ball even if it is committed during replay.

---

## The demo match

- Match ID: `demo`. Teams: fictional **Bengaluru Blazers** (home, bats first) and **Hyderabad Hawks** (away).
- 5 overs per innings, 11-player fictional squads, 10 wickets. Simulator delivers one ball every 2.5 s (randomised realistic outcomes: dots, singles, boundaries, wides, no-balls, bowled/caught/lbw/stumped dismissals).
- When the second innings finishes (all out, 5 overs, or target chased), the result is saved in `last_result`, the match immediately restarts as a new `cycle` with the same `demo` ID and an ever-increasing `seq`.
- Between games, the simulator keeps the same task running forever.

---

## Testing

### Automated backend suite

```powershell
# one-time: create the test database next to the dev database
docker exec krikbuzz-live-db-1 createdb -U krikbuzz krikbuzz_test

cd backend
.\.venv\Scripts\python.exe -m pytest -q --durations=10
```

Final measured run on 2026-12-27:

```
203 passed in 204.48s (0:03:24)
```

What the suite covers:
- **Engine** (`tests/test_cricket_engine.py`): legal/illegal deliveries, strike rotation, over/innings completion, targets, ties, bucket boundaries including extras, prediction points.
- **AI services** (`tests/test_ai_services.py`): provider selection, prompt construction, commentary validation, grounded-answer validation, fallback on timeout/error/malformed output, moderation rules - 60 tests using fake LLM clients (no network keys needed).
- **API** (`test_api_auth.py`, `test_api_matches.py`, `test_api_predictions.py`, `test_api_chat.py`, `test_api_ask.py`, `test_api_admin.py`): real HTTP against a real uvicorn server and real PostgreSQL. Each test gets a freshly reset/seeded schema. Covers validation, auth/role matrix, duplicate/late/void predictions, early innings end, no double points, leaderboard ordering, rate limit 429, moderation 422 never stored/broadcast, XSS-as-text, grounded answers and refusals, admin simulate 401/403/200.
- **Config** (`test_config.py`, 13 tests): production startup rejects the default/example placeholder/short JWT secrets, development allows the default, numeric range validation (overs, simulator interval, admin password length).
- **WebSocket** (`tests/test_websocket.py`): replay + live ordering, buffered events during replay without duplicates, reconnect with `since`, invalid params (1008), unknown match (4404), slow AI commentary never delaying ball broadcast, bounded queue overflow dropping slow clients only.

Test setup notes:
- Tests use the PostgreSQL database named in `TEST_DATABASE_URL` (default `postgresql+asyncpg://krikbuzz:krikbuzz@localhost:5432/krikbuzz_test`), a real uvicorn server on an ephemeral port, simulator OFF, `LLM_PROVIDER=none`.
- `pytest.ini` uses `pytest-asyncio` 1.5.0 with both fixture and test loop scope pinned to `session`, so the server and every test share one event loop. (pytest-asyncio 0.25.x put unmarked async tests on different per-function loops, which caused intermittent hangs; upgrading and pinning the test loop scope fixed it.)
- These tests do **not** call real Groq/Gemini/OpenAI services. They verify our validation/fallback logic with fake providers.

### Frontend build

```powershell
cd frontend
npm run build
```

Final measured build: Vite 6.4.6, 1601 modules, bundle `dist/assets/index-wqc6SJTA.js` 249.12 kB (76.41 kB gzip) + CSS `dist/assets/index-Cx_F8JzD.css` 52.07 kB (10.46 kB gzip) + self-hosted font files; built in 4.11 s. No TypeScript or ESLint config is included in this submission.

### Realtime load test

```powershell
# backend running on http://127.0.0.1:8000 with the simulator enabled
backend\.venv\Scripts\python.exe scripts\realtime_load_test.py `
  --clients 50 --duration 25 --reconnect 10 --reconnect-at 10 --reconnect-gap 3.2 `
  --output scripts/load_test_results.json
```

Final measured run (2026-12-27, local Windows machine, **production Docker image** `krikbuzz-live-app` serving `http://127.0.0.1:8000` with the simulator producing one ball / 2.5 s; full JSON in `scripts/load_test_results.json`):

| Metric | Measured |
| --- | --- |
| Concurrent clients connected | **50 / 50** |
| Unique balls observed | 10 (seq 1512..1521) |
| Balls received per client | 10 on every client (min = p50 = max) |
| Total ball messages delivered | 500 (19.97 messages/s including connect ramp) |
| Initial connect -> sync latency | p50 **184.51 ms**, p95 **537.85 ms**, max **569.00 ms** |
| Live fan-out skew per ball (last receiver − first receiver) | p50 **8.79 ms**, p95 **13.83 ms**, max **16.36 ms** |
| Reconnect test | 10 clients dropped at t=10 s for 3.2 s, all 10 reconnected |
| Reconnect open latency | p50 **27.37 ms** |
| Reconnect connect-start -> sync latency | p50 **234.11 ms** |
| Replay balls after reconnect | 1 per reconnecting client (median) |
| Duplicates / out-of-order / sequence gaps | **0 / 0 / 0** |
| Clients failing to catch up to final seq | 0 |
| Result | **PASS** |

Earlier runs (local uvicorn and an earlier Docker build) also passed with 0 duplicates/gaps and fan-out skew p95 between 6.94 ms and 7.45 ms. Connect latency and skew vary with machine load; `scripts/load_test_results.json` is the authoritative record of the final run tabulated above.

Caveat: this is a local single-host test at the demo's 0.4 balls/s rate - it validates correctness and fan-out behaviour for 50 clients, not cloud capacity or high-frequency throughput. Slow-client handling and queue overflow are covered by the automated WebSocket tests. See ARCHITECTURE.md for scaling notes.

### Browser walkthrough (manual, performed on 2026-12-27)

Using the in-app Chromium browser (CSS viewport ≈ 838 px wide, so the mobile/tablet layout was exercised) against the built bundle. The final checks below were re-run against the **Docker image** at `http://127.0.0.1:8000`:

- **Landing page**: dark navy / electric green hero, live demo teaser fetched from the API, no console errors.
- **Signup via UI**: filled the signup form, created the fan account `Test Fan`, auto-logged in and landed on `/match/demo`; header showed the avatar initials `TF`, name and connection pill `Live`.
- **Logout and login via UI**: header `Log out` cleared the stored session and returned to `/`; submitting the login form returned to `/match/demo` with the fan header restored. No console errors.
- **Dashboard**: scoreboard with live score/overs and batters, match stats, ball-by-ball commentary, and bottom tabs **Live / Predictions / Leaderboard / Chat / Ask AI** all rendered. Switching tabs changed the visible panel.
- **Prediction via UI**: clicked the `0–5` bucket for the next over; the panel showed the selected pick as pending ("You picked…"). The leaderboard then listed `Test Fan` with `1 pick` and `0 PTS` (the over had not yet been scored at check time).
- **Chat**: sent `Go Blazers! <img src=x onerror=window.__xss=1> <b>bold?</b>` and, on the final Docker bundle, `Final build check … <img src=x onerror=window.__xss2=1> <b>not bold</b>`. Both were stored and displayed **as literal text**; DOM query found `0` injected `<img>` / `<b>` elements and the global XSS flags stayed undefined.
- **Ask AI on the final Docker bundle**: clicking the "What is the current score?" suggestion returned `Bengaluru Blazers are 60/0 after 2.3 overs (run rate 24.00) in innings 1 against Hyderabad Hawks.` tagged **Auto answer · fallback**. Asking "Who will win the match?" returned the future-outcome refusal tagged **Not answered · out of scope**.
- **Runtime bug caught and fixed**: console monitoring caught a missing `Zap` icon import in `Dashboard.jsx` that blanked the page when the wicket/predictions toast fired. It was fixed, the bundle rebuilt, the Docker image rebuilt and the dashboard re-verified with zero console errors.

---

## Deployment

### Option A - Render Blueprint (recommended, one-click once you are signed in)

`render.yaml` at the repo root defines:
- a PostgreSQL database `krikbuzz-live-db` (`free` plan, Singapore), and
- a Docker web service `krikbuzz-live` (`free` plan, Singapore) built from `./Dockerfile`.

Steps (must be done by the repo owner - this environment had no Render credentials):
1. Push this repo to GitHub (already public).
2. Sign in at <https://dashboard.render.com> -> **New +** -> **Blueprint** -> select the `krikbuzz-live` repo.
3. Render reads `render.yaml`. When prompted for `sync: false` values:
   - `ADMIN_PASSWORD`: choose a strong admin password (leave empty if you do not want admin simulate on the public instance).
   - `GROQ_API_KEY` (optional) or `GEMINI_API_KEY` (optional): paste your own key in Render's secret field. Never paste keys into chat or commit them.
4. Apply. Render injects `DATABASE_URL` (the app normalises `postgres://` and `sslmode=require` for asyncpg) and generates `JWT_SECRET_KEY`.
5. Wait for the health check `GET /api/health` -> `{"status":"ok"}`, then open `https://<service>.onrender.com`.

### Option B - Manual Render Web Service
1. Create a PostgreSQL instance on Render; copy its **Internal Database URL**.
2. Create a **Web Service** from the GitHub repo:
   - Runtime: **Docker**; Dockerfile path `./Dockerfile`; Docker context `.`
   - Health check path `/api/health`
   - Instance count: **1** (in-process WebSockets/simulator)
3. Environment variables:
   - `APP_ENV=production`
   - `DATABASE_URL=<internal database URL>`
   - `JWT_SECRET_KEY=<generate 48+ random chars>` (or use Render's Generate button)
   - `ADMIN_EMAIL=admin@krikbuzz.dev`, `ADMIN_PASSWORD=<strong secret>` (optional)
   - `SIMULATOR_ENABLED=true`, `SIMULATOR_INTERVAL_SECONDS=2.5`, `OVERS_PER_INNINGS=5`
   - `LLM_PROVIDER=auto`, `GROQ_API_KEY=<optional>`, `GEMINI_API_KEY=<optional>`
   - `FRONTEND_DIST_DIR=/app/frontend_dist`
   - `CORS_ORIGINS=` (same-origin deployment needs none)
4. Deploy and check `/api/health`, `/api/meta`, `/match/demo`.

### Option C - Any Docker host (Railway, Fly.io, VPS, Azure Container Apps)
Build and run the included image and give it a PostgreSQL URL plus the env vars above:

```powershell
docker build -t krikbuzz-live .
docker run -p 8000:8000 --env-file .env -e DATABASE_URL="postgresql://..." -e APP_ENV=production krikbuzz-live
```

The image builds the React bundle in a Node stage, copies it to `/app/frontend_dist`, installs only runtime Python dependencies, runs as a non-root user and health-checks `/api/health`. Keep it to **one replica / one worker** unless you add external pub/sub and shared state.

### Production caveats (honest)
- Render free services sleep after inactivity; the first request may take tens of seconds, during which the simulator starts fresh. Free PostgreSQL plans have usage/time limits and may expire. Check current Render pricing before relying on free tiers.
- The simulator is a demo feed: when the instance sleeps/restarts, the match resumes from persisted state and continues with the same `demo` ID.
- Real LLM quality/latency has not been measured live because no provider key was available. Configure a key on Render to switch from fallback to LLM mode; `/api/meta` reports the active mode.
- Single-instance design only. Multi-instance scaling would need Redis pub/sub for WebSocket fan-out, shared distributed locks/rate limits, and one designated simulator leader - designed for in ARCHITECTURE.md, **not implemented**.

---

## Bonus items and honest scope

| Bonus idea | Status |
| --- | --- |
| Wicket notifications | **Implemented** - in-app toast on live wickets (`Wicket! <batter> ...`) |
| Innings summary | **Implemented** - banner on innings break and game complete with score, target and result |
| Offline scorecard (PWA) | **Partial** - installable web manifest and theme; no service worker/offline cache, so the scorecard is not available without a connection |
| Voice Ask | **Not implemented** |
| Redis scaling | **Not implemented** - documented as the scaling path only |

P0 requirements (live match, commentary, predictions, leaderboard, chat, grounded Ask AI, admin simulate, security, docs, tests, load test) were prioritised first.

---

## Limitations & known issues
- **No public deployment from this environment** (no Render credentials/billing); config and local Docker smoke test are ready.
- **No real LLM call has been made or verified**; deterministic fallback is the operating mode here and is labelled accordingly. Fake-client tests cover the LLM request/validation/fallback code paths.
- Single process only: the WebSocket hub, chat rate-limit locks, match locks and simulator are in-memory. Chat rate limiting is also backed by persisted message counts, so it survives restarts, but concurrent multi-instance limits are not solved.
- No Alembic migrations: tables are created with `Base.metadata.create_all` on startup. Schema changes would need migrations before production evolution.
- Demo account/password recovery, email verification, refresh tokens and admin UI are out of scope. Admin simulate is API-only.
- Member names, teams and venue are fictional; no external cricket feed is integrated.
- Frontend has no automated component/E2E test suite; it was verified with the production build, browser-driven manual tests and console monitoring. No lint/type-check configured.
- The in-app browser's CSS viewport was ~838 px wide, so the **mobile/tablet layout (bottom tabs) was visually verified, but the ≥1024 px desktop two-column layout was not visually exercised** in this environment. It is implemented in `frontend/src/styles/dashboard.css` and compiled into the bundle.
- Not every edge state (every error branch, slow-network reconnect animation, all empty states) was visually inspected in the browser; reconnect/replay correctness is covered by automated WebSocket tests and the load test.
- Mobile tabs use `role="tablist"`/`role="tab"` buttons but don't implement full arrow-key roving tabindex or `aria-controls` wiring; focus outlines and labels are present.
- Rate limits for Ask AI or auth endpoints, CSP headers, and Redis-backed scaling are not implemented beyond the documented chat limit and basic security headers.
- PWA offline caching, push notifications, voice input and Redis are not implemented (bonus items).
- Load test numbers are local and low-rate; not a cloud benchmark.

---

## Documentation
- [ARCHITECTURE.md](ARCHITECTURE.md) - system design, data model, realtime protocol, concurrency, AI pipeline, scaling path.
- [WALKTHROUGH.md](WALKTHROUGH.md) - judge-friendly tour, curl recipes, verified user journeys and test/load commands.
- [AI_USAGE.md](AI_USAGE.md) - exactly how AI is used (product + development), prompts, guardrails, fallback labelling, what was and was not verified.

---

## Submission form text (for the repo owner to paste - not submitted by the assistant)

**Project name:** Krikbuzz Live

**Short description:** Krikbuzz Live is a real-time cricket match centre for a looping fictional T20 (Bengaluru Blazers vs Hyderabad Hawks): live WebSocket ball-by-ball scores, async AI commentary (clearly labelled deterministic fallback when no LLM key is configured), over predictions with atomic locking and a live leaderboard, moderated fan chat, grounded Ask AI, and a mobile-first React dashboard served by FastAPI + PostgreSQL.

**Tech stack:** React 18 + Vite, native WebSocket, FastAPI, SQLAlchemy async, PostgreSQL, JWT/bcrypt, Groq/Gemini provider abstraction, Docker, Render Blueprint, pytest (203 tests), 50-client realtime load test.

**Repo:** https://github.com/KurapatiVinayMadhav/krikbuzz-live

**Live URL:** add the Render URL after completing the Blueprint deploy (not yet deployed at submission time).

**What is not included / honest notes:** LLM API keys were unavailable during development, so commentary and Ask AI run in labelled deterministic fallback mode; provider integration is tested with mocks. Public deployment requires the owner's Render account. Bonus items voice input, PWA offline cache and Redis scaling are not implemented; wicket toasts, innings banners and a web manifest are included.
