# Krikbuzz Live - Walkthrough

A practical, judge-friendly tour: how to run the app, what to click, what each API does, how the realtime guarantees were tested, and an honest list of what was and was not verified in this environment.

For design internals read [ARCHITECTURE.md](ARCHITECTURE.md); for AI details read [AI_USAGE.md](AI_USAGE.md).

---

## 1. Fastest path to a running app (Docker)

Prerequisites: Docker Desktop (with Compose) and Git. No local Python or Node needed.

```powershell
git clone https://github.com/KurapatiVinayMadhav/krikbuzz-live.git
cd krikbuzz-live
Copy-Item .env.example .env

# Generate a real secret and put it in .env as JWT_SECRET_KEY.
# docker compose runs the app with APP_ENV=production, which REJECTS the example placeholder.
python -c "import secrets; print(secrets.token_urlsafe(48))"
# edit .env: JWT_SECRET_KEY=<paste generated value>
# optional: ADMIN_PASSWORD=<local password, 8+ chars> to enable admin simulate
# optional: GROQ_API_KEY or GEMINI_API_KEY to enable real LLM mode

docker compose up -d --build
```

Open **http://127.0.0.1:8000**.

Check it is alive:

```powershell
curl.exe -s http://127.0.0.1:8000/api/health          # {"status":"ok"}
curl.exe -s http://127.0.0.1:8000/api/meta            # AI mode, simulator config, no secrets
curl.exe -s -o NUL -w "%{http_code}`n" http://127.0.0.1:8000/match/demo   # 200 (SPA)
```

Stop with `docker compose down` (add `-v` to also remove the local Postgres data volume).

> The app is intentionally a **single Uvicorn worker / single instance**. WebSocket rooms, chat locks, the prediction lock, commentary queue and simulator live in-process. Do not scale replicas without adding Redis/leader election (designed, not implemented).

---

## 2. Local development (without Docker for the app)

Prerequisites: Python 3.11+, Node 20+, PostgreSQL 14+ (or Docker just for the `db` service).

```powershell
Copy-Item .env.example .env
# Edit .env:
#   JWT_SECRET_KEY=<generated 48+ char random value; not strictly required in development>
#   ADMIN_PASSWORD=<local admin password>   # leave empty to disable admin seeding
#   DATABASE_URL=postgresql+asyncpg://krikbuzz:krikbuzz@localhost:5432/krikbuzz

# 1. PostgreSQL only
docker compose up -d db

# 2. Backend
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3. Frontend dev server (second terminal)
cd frontend
npm install
npm run dev
```

Open **http://localhost:5173** for the Vite dev server (it proxies `/api` and `/ws` to `127.0.0.1:8000`).

To serve the production bundle from FastAPI on one port:

```powershell
cd frontend
npm run build
cd ..\backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# open http://127.0.0.1:8000
```

On startup FastAPI creates tables if missing (no Alembic yet), seeds the `demo` match and squads, optionally seeds the admin from env, starts the commentary worker and — when `SIMULATOR_ENABLED=true` — the single simulator task.

---

## 3. Five-minute judge tour

1. **Open `/`** — landing page with the live demo teaser (fetched from `GET /api/matches`). Dark navy + electric green sports theme.
2. **Click "Watch live match" / open `/match/demo`** — the dashboard is public for viewing.
   - Header: brand, match title, connection pill (`Live` when WebSocket is connected), login/signup or fan avatar + logout.
   - **Scoreboard** (always at the top, including on mobile): live score with `aria-live="polite"`, overs, run rate, target/chase equation when chasing, batters at the crease, bowler figures, ball chips for the current over, last game result.
   - A new ball arrives roughly every **2.5 seconds** (simulator). The commentary line for each ball arrives separately a moment later and is labelled **Auto · fallback** when no LLM key is configured.
3. **Watch a full 1-over boundary** (5 legal balls, occasionally 6+ deliveries with wides/no-balls):
   - When the next over's first ball is bowled, a **Predictions locked** toast appears and the "Next up" over advances.
   - Score and this-over chips update on every ball.
   - On a wicket, a **Wicket!** toast fires and the scoreboard wickets count changes.
   - At the end of an innings/game, an innings-break / match-complete banner shows the summary.
4. **Sign up** (top right, or the `Log in` / `Sign up` buttons in the fan panels). Any public signup becomes `role: "fan"`; there is no admin signup.
5. **Predictions tab/panel**:
   - It shows the upcoming over (e.g. "Next up: 4th over · innings 2") and three buckets: `0–5` Tight over, `6–10` Steady scoring, `11+` Big over.
   - Pick one **before the over's first delivery**. The pick locks immediately; a second pick for the same over is rejected (`409`). Predictions submitted after the over has started are also rejected (`409`).
   - Points: exact bucket **+10**, adjacent bucket **+3**, any other bucket **0**. Runs include extras.
   - When the over ends, your pick is scored and your total updates (the panel refreshes on lock events / over changes; the leaderboard is pushed live over WebSocket).
6. **Leaderboard tab/panel** — live standings (rank, name, total points, picks). It updates when someone submits a pick and when points change. Empty state before any picks exist.
7. **Chat tab/panel** — requires login. Send a message; it is stored, broadcast to everyone and echoed back (de-duplicated by id). Try:
   - markup like `<b>hello</b>` or `<img src=x onerror=alert(1)>` — shown **literally as text**, never executed;
   - 6 messages quickly — the 6th within 10 seconds returns `429` with a retry message;
   - abuse such as `I will kill you` — blocked with `422`, never stored or broadcast (rule-based moderation without an LLM key).
8. **Ask AI tab/panel** — no login needed. Click a suggestion or type a question:
   - "What is the current score?" → grounded answer from stored stats, tagged **Auto answer · fallback** when no key is configured (or **AI answer** when an LLM key is active).
   - "Who is the top scorer?", "Who has taken the most wickets?", "How many sixes?", "What is the run rate?", "How did the last over go?", "Which team is batting?", "Who is bowling now?", "What is the target?" → grounded answers.
   - "Who will win the match?" or "What will the score be tomorrow?" → refusal tagged **Not answered · out of scope**.
   - Nonsense / out-of-scope topics → refusal (`source: "deterministic_refusal"`, `grounded: false`).
9. **Mobile layout**: at narrow widths (under 1024 px) the header + scoreboard stay on top and the bottom tab bar switches between **Live / Predictions / Leaderboard / Chat / Ask AI**. The in-app browser used for this build (CSS width ≈ 838 px) exercised exactly this layout.
10. **Resilience checks** (optional):
    - Stop the backend/Docker container for a few seconds and restart it. The header pill goes to reconnecting/offline; on recovery the client reconnects with `since=<last seq>` (stored in localStorage), replays missed balls in order, and resumes live without duplicates.
    - Watch the Network tab: `WS /ws?matchId=demo&since=N` carries `sync`, `ball`, `commentary`, `match_status`, `leaderboard`, `prediction_locked`, `chat` events.
    - `GET /api/matches/demo/balls?since=N` always returns ascending balls with `seq > N`.

### Admin-only simulate (API, no UI)

`POST /api/matches/demo/simulate` lets an admin force one delivery through the same engine/locks as the simulator. Login as the admin account created from `ADMIN_EMAIL`/`ADMIN_PASSWORD` in `.env`:

```powershell
# Windows PowerShell 5.1 strips embedded quotes from curl.exe arguments, so use
# Invoke-RestMethod for JSON bodies (curl.exe is fine for plain GET/health checks).

# 1. Login (use your own local admin password; not printed in docs)
$loginBody = @{ email = "admin@krikbuzz.dev"; password = "YOUR_LOCAL_ADMIN_PASSWORD" } | ConvertTo-Json
$admin = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/auth/login" `
  -Method Post -ContentType "application/json" -Body $loginBody
$adminHeaders = @{ Authorization = "Bearer $($admin.token)" }

# 2. No auth -> 401, fan token -> 403, admin -> 200
curl.exe -s -o NUL -w "no-auth=%{http_code}`n" -X POST http://127.0.0.1:8000/api/matches/demo/simulate
$sim = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/matches/demo/simulate" `
  -Method Post -ContentType "application/json" -Headers $adminHeaders -Body '{}'
"admin ball seq=$($sim.seq) score=$($sim.score)/$($sim.wickets)"

# Optional explicit delivery:
$explicit = @{ runs = 4; is_wicket = $false } | ConvertTo-Json
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/matches/demo/simulate" `
  -Method Post -ContentType "application/json" -Headers $adminHeaders -Body $explicit
```

If `ADMIN_PASSWORD` is empty, no admin is seeded and admin login returns 401.

---

## 4. API smoke sheet

Base URL `http://127.0.0.1:8000`. All request/response bodies are JSON.

| # | Call | Expected |
| --- | --- | --- |
| 1 | `GET /api/health` | `200 {"status":"ok"}` |
| 2 | `POST /api/auth/signup` `{email,password,name}` | `200` (or 201) with `{token, user:{id,email,name,role:"fan"}}`; attempting to pass `"role":"admin"` is ignored |
| 3 | `POST /api/auth/login` `{email,password}` | `200 {token,user}`; wrong password `401` |
| 4 | `GET /api/matches` | list including `id: "demo"` with live summary |
| 5 | `GET /api/matches/demo/balls?since=0` | `{"balls":[...]}` ascending, strictly `seq > 0`, each with `seq, innings, over, ball, runs, is_wicket, is_legal` plus score/overs/commentary fields |
| 6 | `GET /api/matches/demo/leaderboard` | ordered array with `total_points`, `points`, `predictions`, `predictions_count` |
| 7 | `POST /api/matches/demo/predictions` `{innings,over,bucket}` + Bearer fan | accepted only for the upcoming over before it starts; duplicate/late `409`; invalid bucket `422`; no auth `401` |
| 8 | `GET /api/matches/demo/predictions/me` + Bearer fan | your picks, points and total |
| 9 | `POST /api/matches/demo/chat` `{text}` + Bearer fan | persisted + broadcast; 6th message in 10 s `429`; blocked `422`; empty/281+ chars `422`; no auth `401` |
| 10 | `GET /api/matches/demo/chat` | recent messages in chronological order |
| 11 | `POST /api/matches/demo/ask` `{question}` | `{answer, source, intent, grounded}`; 2–300 chars; invalid length `422` |
| 12 | `POST /api/matches/demo/simulate` + admin Bearer | `200` new ball; no auth `401`; fan `403` |
| 13 | `WS /ws?matchId=demo&since=<seq>` | `sync`, then balls `seq > since` ascending, then buffered/live; malformed `since` → error + `1008`; unknown match → error + `4404` |

Quick fan flow in PowerShell (creates a fresh account each run):

```powershell
# Windows PowerShell 5.1: use Invoke-RestMethod for JSON bodies (quotes inside
# curl.exe -d arguments are stripped by PowerShell's native-command handling).

$base = "http://127.0.0.1:8000"
$email = "fan$(Get-Date -Format 'HHmmss')@example.com"
$signupBody = @{ email = $email; password = "TestPass#2026"; name = "Walkthrough Fan" } | ConvertTo-Json
$signup = Invoke-RestMethod -Uri "$base/api/auth/signup" -Method Post -ContentType "application/json" -Body $signupBody
$signup.user    # role should be fan
$fanHeaders = @{ Authorization = "Bearer $($signup.token)" }

# Current state tells you the upcoming over to predict
$match = Invoke-RestMethod -Uri "$base/api/matches/demo"
"innings=$($match.innings) upcoming_over=$($match.upcoming_over) predictions_open=$($match.predictions_open)"

# Submit a prediction for the upcoming over. If upcoming_over is null (between
# innings/games) or the over has just started, wait a ball and re-read $match.
if ($match.upcoming_over) {
  $predBody = @{ innings = $match.innings; over = $match.upcoming_over; bucket = "6-10" } | ConvertTo-Json
  Invoke-RestMethod -Uri "$base/api/matches/demo/predictions" -Method Post `
    -ContentType "application/json" -Headers $fanHeaders -Body $predBody | ConvertTo-Json -Depth 5
}

$chat = Invoke-RestMethod -Uri "$base/api/matches/demo/chat" -Method Post `
  -ContentType "application/json" -Headers $fanHeaders -Body (@{ text = "Go Blazers!" } | ConvertTo-Json)
$chat.text

$ask = Invoke-RestMethod -Uri "$base/api/matches/demo/ask" -Method Post `
  -ContentType "application/json" -Body (@{ question = "What is the current score?" } | ConvertTo-Json)
$ask | ConvertTo-Json    # source should be "fallback" without an LLM key, or "llm" with one
```

Expected Ask AI output in this repository's environment (no LLM key):

```json
{
  "answer": "Bengaluru Blazers are 35/2 after 4.3 overs (run rate 7.78) in innings 1 against Hyderabad Hawks.",
  "source": "fallback",
  "intent": "current_score",
  "grounded": true
}
```

(Exact score/teams in the answer depend on the live match state at request time.)

The `upcoming_over` value is derived from live state and may be `null` between innings/games; wait for the next `prediction_locked`/ball if submissions return `409`.

---

## 5. Automated tests

### Backend (real PostgreSQL + real uvicorn + real WebSocket clients)

Create the test database once (only needed for the local-uvicorn test run):

```powershell
docker exec krikbuzz-live-db-1 createdb -U krikbuzz krikbuzz_test
cd backend
.\.venv\Scripts\python.exe -m pytest -q
```

Final measured run on 2026-12-27:

```text
203 passed in 204.48s (0:03:24)
```

What is covered (203 collected tests):

| File | Collected | Focus |
| --- | --- | --- |
| `tests/test_cricket_engine.py` | 58 | legal/illegal balls, extras, strike rotation, over/innings completion, targets, ties, bucket boundaries, points |
| `tests/test_ai_services.py` | 60 | provider selection, prompts/payloads, retries/timeouts, commentary & grounded-answer validation, fallback, moderation JSON parsing/rules, with fake providers |
| `tests/test_api_auth.py` | 14 | signup/login contracts, fan-only signup, duplicate/invalid input, `/me`, token failure |
| `tests/test_api_matches.py` | 10 | health, matches list with `demo`, balls `since` semantics, unknown match 404, leaderboard ordering |
| `tests/test_api_predictions.py` | 5 | atomic lock, duplicates, late pickup, scoring 10/3/0, extras, early innings end voiding, no double award, leaderboard |
| `tests/test_api_chat.py` | 13 | auth, persistence, broadcast, 429 rate limit, moderation 422 never stored, validation, XSS-as-text fields |
| `tests/test_api_ask.py` | 18 | grounded intents, response shape (`source: "llm" \| "fallback" \| "deterministic_refusal"`), validation, unknown/future refusal |
| `tests/test_api_admin.py` | 4 | simulate auth matrix (401/403/200), validation, same engine path |
| `tests/test_websocket.py` | 8 | sync + replay ordering, buffered events during replay with no duplicates, reconnect `since`, invalid params 1008, unknown match 4404, slow AI never delays balls, bounded queue |
| `tests/test_config.py` | 13 | production JWT secret validation (rejects default/placeholder/short secrets), dev allowance, numeric range validation |

Tests run against `krikbuzz_test` with schema reset before each test, simulator off (`SIMULATOR_ENABLED=false`), and `LLM_PROVIDER=none`. They do **not** make live Groq/Gemini calls.

### Frontend build

```powershell
cd frontend
npm run build
```

Last measured: `built in 4.11s`; `dist/assets/index-wqc6SJTA.js` 249.12 kB (76.41 kB gzip), `dist/assets/index-Cx_F8JzD.css` 52.07 kB (10.46 kB gzip), plus self-hosted font files. There is no ESLint/TypeScript configuration in this project.

---

## 6. Realtime load test (50 WebSocket clients + reconnect)

With the app running on `http://127.0.0.1:8000` and the simulator enabled (one ball every 2.5 s):

```powershell
backend\.venv\Scripts\python.exe scripts\realtime_load_test.py `
  --clients 50 --duration 25 --reconnect 10 --reconnect-at 10 --reconnect-gap 3.2 `
  --output scripts/load_test_results.json
```

The script is black-box (works against any deployed URL): it verifies health, records baseline `seq`, opens 50 native WebSocket connections with a 1 s ramp, counts each ball message, checks strict ordering/duplicates/gaps, drops 10 clients temporarily and reconnects them with their own last received `seq`, and writes JSON metrics.

Final measured result on 2026-12-27 against the **Dockerized app** (details in `scripts/load_test_results.json`):

```text
Clients connected        : 50/50
Wall time                : 25.04s
Unique balls observed    : 10  seq 1512..1521
Balls per client         : min 10.0  p50 10.0  max 10.0
Initial connect->sync    : p50 184.51ms  p95 537.85ms  max 569.0ms
Fan-out skew per ball    : p50 8.79ms  p95 13.83ms  max 16.36ms
Duplicates / out-of-order: 0 / 0
Clients with seq gaps    : 0
Clients not at final seq : 0
Reconnect (10/10): open p50 27.37ms  sync p50 234.11ms  replay balls p50 1.0  errors 0  dup/ooo 0
RESULT: PASS
```

Interpretation and caveats:
- 50 clients all received every ball; 500 ball messages were delivered in total (19.97/s including the connect ramp).
- Per-ball live fan-out skew (last receiver minus first receiver for the same live `seq`) was p95 13.83 ms in this run; earlier runs on this machine measured p95 6.94–7.45 ms, so expect machine-load variance.
- The JSON records 26 initial balls delivered via the replay/high-water path rather than the live path, because clients that connected while a ball was being committed received it as part of sync/replay. They were still de-duplicated and counted once.
- The 10 reconnecting clients each had a gap of 3.2 s offline, then received the missed ball(s) via replay and caught up with the rest; zero duplicates or out-of-order balls across the whole session.
- This is a **local single-host test at 0.4 balls/s**, not a cloud capacity benchmark. It does not measure high-frequency throughput or multi-instance scaling.

---

## 7. What was actually verified in the browser

Environment: in-app Chromium browser against `http://127.0.0.1:8000`; final checks against the Docker image. CSS viewport ≈ 838 px, so mobile/tablet layout was exercised.

| Check | Observed result |
| --- | --- |
| Landing page | Rendered dark navy/electric green hero, live demo teaser loaded; no console errors |
| Signup via UI | New fan created, auto-login, redirect to `/match/demo`, header showed `TF · Test Fan` and `Live` pill |
| Logout via UI | Clicking `Log out` cleared stored auth and returned to `/` |
| Login via UI | Submitting the login form for the created fan returned to `/match/demo` with authenticated header |
| Dashboard sections | Scoreboard, stats, commentary, bottom tabs `Live / Predictions / Leaderboard / Chat / Ask AI` rendered; tab clicks switched visible panel |
| Prediction click | `0–5` pick submitted; panel showed pending pick; leaderboard listed `Test Fan` with `1 pick` |
| Chat + XSS | Literal `<img ...>`/`<b>` message stored/displayed as text; 0 injected elements; XSS globals undefined |
| Ask AI grounded answer | "What is the current score?" → grounded answer tagged **Auto answer · fallback** |
| Ask AI refusal | "Who will win the match?" → future-outcome refusal tagged **Not answered · out of scope** |
| Console health | Zero console errors on final dashboard, chat, leaderboard, predictions and Ask AI checks |
| Bug found and fixed | During an earlier pass, a missing `Zap` icon import blanked the page when a toast fired; fixed, rebuilt, re-verified |

Not verified visually / automatically:
- the ≥1024 px desktop two-column layout (CSS exists; browser viewport here was narrower);
- every error/loading/reconnecting visual state in the browser;
- live Groq/Gemini calls (no keys available);
- public cloud deployment (no Render credentials/billing in this environment);
- frontend unit/E2E automation (none configured).

---

## 8. Docker and deployment smoke checks performed here

- `docker compose build app` / `docker compose up -d --build app` succeeded.
- Container reported `healthy` via its `/api/health` healthcheck.
- `GET /api/health` → `{"status":"ok"}`; `GET /api/meta` → `environment: "production"`, `ai.mode: "deterministic_fallback"`, simulator enabled; SPA `/` and `/match/demo` returned `200`; WebSocket test and 50-client load test passed against the container.
- Production startup validation was tightened so the `.env.example` JWT placeholder is rejected when `APP_ENV=production`.

Full Render Blueprint and manual deployment steps are in [README.md](README.md#deployment).

---

## 9. Troubleshooting

| Symptom | Likely cause / fix |
| --- | --- |
| `RuntimeError: JWT_SECRET_KEY must be set to a unique value...` on `docker compose up` | You copied `.env.example` but did not replace `JWT_SECRET_KEY`; generate a random 32+ char secret and put it in `.env` |
| Admin login fails / no admin | `ADMIN_PASSWORD` is empty or shorter than 8 (startup rejects short values) |
| `POST /predictions` returns 409 | The over already started, you already picked it, or you're predicting a future/previous over. Use the current `upcoming_over` and current innings; wait for the next over at innings/game boundaries |
| Chat returns 429 | More than 5 messages in a rolling 10-second window for that user; wait for `Retry-After` |
| Chat returns 422 | Empty/whitespace/too long text or blocked by moderation rules |
| Ask AI always says "Auto answer · fallback" | No LLM key is configured; this is expected and labelled honestly. Set `GROQ_API_KEY`/`GEMINI_API_KEY` and restart to enable LLM mode |
| `/api/meta` still shows fallback after adding a key | Typo in variable name, empty value, or container not restarted; check backend logs for provider configuration |
| Tests hang or time out | Ensure the test DB exists (`krikbuzz_test`), PostgreSQL is running, and you are using the pinned `pytest-asyncio==1.5.0` with the repo's `pytest.ini` (session-scoped loop) |
| Tests fail connecting to server | `krikbuzz_test` DB missing; run the `createdb` command above |
| WebSocket disconnects with 4404 | Unknown match id; use `matchId=demo` |
| WebSocket disconnects with 1008 | `since` must be a single non-negative integer |
| No balls arriving | `SIMULATOR_ENABLED` is false or the app is starting/sleeping (Render free tier sleeps); check `/api/meta` |
| Docker build cannot read frontend | Build from the repo root so the multi-stage `Dockerfile` can see both `frontend/` and `backend/` |

---

## 10. Submission checklist (for the repo owner)

- [x] Public repository is on GitHub `main`: <https://github.com/KurapatiVinayMadhav/krikbuzz-live> (no `.env` committed).
- [ ] Generate a strong `JWT_SECRET_KEY` for any new environment; never commit `.env`.
- [ ] Render: **New → Blueprint** using `render.yaml`; set `ADMIN_PASSWORD` and optional AI keys in the Render UI.
- [ ] Confirm `https://<service>.onrender.com/api/health` → `{"status":"ok"}`, `/api/meta` shows the expected AI mode, and `/match/demo` loads over `wss://`.
- [ ] Optionally run `scripts/realtime_load_test.py --base-url https://<service>.onrender.com` from a machine with network access to record cloud numbers.
- [ ] Paste the prepared submission text from the final hand-off message into the competition form yourself. The assistant did not submit any form.
