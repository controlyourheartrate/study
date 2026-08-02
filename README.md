# Hestia

Control and visibility surface for the household automation system. A
Tailscale-only PWA the family uses from iPhones to see house state and issue
**bounded, expiring** overrides. Home Assistant owns all automation logic —
Hestia only reads HA state and triggers HA service calls. Full spec:
[hestia-spec.md](hestia-spec.md).

**Hard rules** (from the spec, enforced in code and tests):

1. HA is the automation brain. Hestia never talks to devices or vendor clouds.
2. Every override carries a server-computed expiry and reverts to schedule.
   No indefinite holds exist anywhere in the API.
3. Cloud integrations going unavailable is a *normal, calm state* — "native
   schedule in control", not an error.
4. Tailscale-only. If Hestia is down, nothing is lost but convenience.

## Layout

```
backend/    FastAPI app
  app/ha/       HAClient protocol · real WebSocket/REST client · mock scenario client
  app/services/ StateBroker (subscribe once, fan out) · OverrideEngine (fail-closed
                expiry) · ClimateCommander (Honeywell confirm-and-retry) · snapshots
  app/api/      REST + WebSocket routes, family auth, mock-only debug endpoints
  tests/        expiry, Honeywell retry, WS reconnect, API, degradation
frontend/   React/Vite/TS PWA — Now · Evening · Sleep · Climate · System
docs/       architecture notes · degradation drill (procedure + results)
```

## Run it today (no HA required)

```bash
# backend (mock house replay)
cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
HESTIA_HA_MODE=mock .venv/bin/uvicorn app.main:app --port 8000

# frontend
cd frontend && npm install && npm run build   # backend serves frontend/dist
# open http://localhost:8000  (or `npm run dev` for HMR on :5173, proxied to :8000)
```

Switching to the real house is **one env var** once HA is stood up:
`HESTIA_HA_MODE=real` plus `HESTIA_HA_URL` / `HESTIA_HA_TOKEN`.

## Deploy (compose, on the tailnet)

```bash
cp .env.example .env   # fill in PIN, secrets, HA token
docker compose up -d --build
tailscale serve --bg https / http://127.0.0.1:8000   # HTTPS on the tailnet, PWA-installable
```

No port forwarding, no public exposure. Postgres holds only Hestia's own data:
override audit log, daily snapshots, app config — HA's recorder is not duplicated.

## Verification

```bash
cd backend && .venv/bin/python -m pytest        # 41 tests
python3 scripts/degradation_drill.py            # see docs/degradation-drill.md
```

- Override expiry is fail-closed: a due override is retried with capped backoff
  until the revert is *confirmed* — for cloud climate targets that means the
  entity's reported state shows the hold cleared, not merely that HA accepted
  the call (TCC/Sleepme silently drop commands). It is never marked done
  otherwise (`tests/test_override_expiry.py`).
- Honeywell commands use issue → verify → retry (bounded) → surface failure
  honestly (`tests/test_honeywell.py`).
- The HA WebSocket client reconnects with exponential backoff and re-snapshots
  on every reconnect (`tests/test_ws_reconnect.py`).
- Degradation drill: kill the HA link mid-session → the UI shows timestamped
  last-known state without pretending it's live; restore → recovery with no
  refresh (`docs/degradation-drill.md`).
- Lighthouse PWA installability: score 1.0 (`npx lighthouse@11 <url>
  --only-categories=pwa` — v11 is the last Lighthouse with the PWA category).

## Mock mode extras

`/api/debug/*` exists only when `HESTIA_HA_MODE=mock`:

```
POST /api/debug/ha/disconnect        sever the simulated HA link
POST /api/debug/ha/reconnect         restore it
POST /api/debug/subsystem/sleepme?available=false   force an integration outage
```

The mock also drifts temperatures, follows the evening curve on the wall
clock, swallows every third Honeywell command (exercising confirm-and-retry),
and takes the Dock Pros unavailable for a few minutes every hour — matching
how the real integrations actually behave.
