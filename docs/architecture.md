# Hestia architecture

Companion to [hestia-spec.md](../hestia-spec.md). This is the "why it's built
this way" note; the spec is the contract.

## Shape

```
iPhone PWA (React/Vite, installed from the tailnet)
   │ one WebSocket per client (/api/ws) + REST for commands
   ▼
FastAPI backend ── Postgres (audit log · daily snapshots · config)
   │ ONE connection to HA (WebSocket subscribe, REST fallback)
   ▼
Home Assistant (the automation brain)
```

- **StateBroker** subscribes to HA once and fans out to every UI client.
  Clients never poll HA (spec §3). The broker pushes a complete, server-composed
  `HouseState` (throttled, latest-wins per client) — the frontend holds no
  entity-id knowledge at all.
- **HAClient** is a small protocol with two implementations selected by
  `HESTIA_HA_MODE`: `RealHAClient` (HA WebSocket auth/subscribe/service calls,
  REST fallback, reconnect with capped exponential backoff + jitter, full
  re-snapshot on every reconnect) and `MockHAClient` (deterministic scenario
  replay: temp drift, evening curve on the wall clock, hourly Sleepme dropouts,
  TCC-style command swallowing). The whole app is demoable with no HA.

## Overrides — the load-bearing logic

One table, `overrides`, with an append-only `override_events` audit trail.
`expires_at` is `NOT NULL` and always computed server-side:

| kind | bound | revert action at expiry |
|---|---|---|
| `climate_hold` | 1–4 h (validated) | `climate.set_preset_mode none` (resume schedule) |
| `sleep_target` | until wake time (06:30) | same, on the dock entity |
| `evening` late | until local midnight | `script.hestia_evening_resume` |
| `evening` pause | until 06:30 | `script.hestia_evening_resume` |

"Normal Evening" is the baseline, not a hold: it triggers the HA scene and
cancels any active evening override (recorded in the audit log with expiry =
now).

**Fail-closed expiry.** The `OverrideEngine` sweeps every few seconds (and once
at startup, catching anything that came due while Hestia was down). A due
override whose revert fails — or whose revert call was *accepted but the
entity's reported state doesn't show the hold cleared* (TCC and Sleepme both
silently drop commands) — moves to `revert_failed` and is retried with capped
exponential backoff *forever*. It is never marked expired until the device
state confirms the revert (evening scripts are HA-local, so delivery counts).
The System screen and Now banner surface stuck reverts. User cancellation goes
through the same path (`final_status` preserved), so a cancel during an HA
outage also cannot fail open. Override rows are committed *before* HA is
touched, and a failed issue joins the same revert chain instead of closing
terminally — a crash or dropped command can't leave the device state untracked.
In-flight Honeywell confirmations are re-launched at startup.

**Honeywell confirm-and-retry.** TCC silently drops commands, so
`ClimateCommander` issues `set_temperature`, waits, verifies the entity's
reported target (±0.5 °F), and retries up to 3×. Status
(pending / retrying / confirmed / failed) lives on the override row and streams
to the UI. On final failure the override is marked due immediately and the
engine re-asserts the schedule — a failed command cannot strand a
half-applied hold.

**Unavailability is calm.** Sleepme/Honeywell entities going `unavailable`
render as "integration unavailable — native schedule in control" (gray, not
red). Issuing a sleep override against an unavailable dock returns 409 with
that same calm message.

## Degradation honesty

Three link states, all visible in the UI banner:

1. **live** — socket up, HA feeding the broker.
2. **ha-down** — Hestia is up but lost HA: server pushes `ha_connected: false`;
   the UI keeps rendering last-known state stamped with `as_of` (which stops
   advancing — the broker never fakes freshness).
3. **app-offline** — Hestia itself unreachable: the PWA shell (precached
   service worker) renders the last state from localStorage with its saved-at
   time.

Recovery in both cases requires no user action: the broker re-snapshots on HA
reconnect; the client WebSocket auto-reconnects with backoff.

## Auth

Tailscale is the security perimeter. `HESTIA_AUTH_MODE=pin` adds a
name + shared family PIN login (signed cookie) purely so the audit log can say
*who* pressed the button; `none` runs open (dev, or if tailnet identity is
deemed sufficient).

## Deliberately not done (v1)

- No Alembic migrations — `create_all` on startup; first real migration can
  introduce Alembic.
- No per-client entity diffs over the WebSocket — full `HouseState` pushes,
  throttled to 4/s; the payload is a few KB for a house this size.
- No entity registry sync — `EntityMap` defaults match the mock; the real
  house remaps via `HESTIA_ENTITY_MAP` JSON.
- Snapshots are stored but the history *view* is v2; the endpoint
  (`/api/snapshots`) exists.
