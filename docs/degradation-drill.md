# Degradation drill

Spec §7: *kill the HA connection mid-session and demonstrate the UI enters
last-known-state mode honestly; restore and demonstrate recovery without
refresh.*

## Automated run

```bash
cd backend && HESTIA_HA_MODE=mock .venv/bin/uvicorn app.main:app --port 8000 &
cd frontend && npm run build          # backend serves the built PWA
node scripts/degradation-drill.mjs    # drives a real Chromium against the app
```

The script asserts, in order:

1. **Live session** — green dot, no stale banner, page instance tagged
   (so a reload would be detected).
2. **HA link severed** (`POST /api/debug/ha/disconnect`, mock-mode only) —
   without any page action:
   - the banner appears: *"Home Assistant unreachable — showing last known
     state from … . Native schedules remain in control."*
   - last-known data is still rendered (never blanked, never presented as live)
   - `as_of` freezes and does **not** advance while blind — no fake freshness.
3. **Link restored** (`POST /api/debug/ha/reconnect`) — without refresh:
   - banner clears, live dot returns, same page instance confirmed
   - `as_of` advances again (broker re-snapshotted from HA).

The same assertions are covered headlessly at the broker level in
`backend/tests/test_api_and_degradation.py::test_degradation_and_recovery_via_broker`,
which runs in the normal test suite.

## Last verified run — 2026-08-02, all assertions passing

```
✓ live session established (green dot, no stale banner)
✓ HA link severed → honest banner: "Home Assistant unreachable — showing last
  known state from just now. Native schedules remain in control."
✓ last-known state still shown (indoor 65° in), as_of frozen at 2026-08-02T07:35:29Z
✓ as_of did not advance while disconnected (no fake freshness)
✓ link restored → banner cleared, live dot back, same page instance (no refresh)
✓ state refreshed after reconnect (as_of 2026-08-02T07:35:37Z)
```

| Live | HA down | Recovered |
|---|---|---|
| ![live](img/drill-1-live.png) | ![degraded](img/drill-2-degraded.png) | ![recovered](img/drill-3-recovered.png) |

## The other failure mode: Hestia itself down

Not part of the scripted drill, but the same honesty applies: the PWA's
precached shell loads offline and renders the last state from localStorage,
bannered *"Hestia unreachable — showing last known state from …"*. The client
WebSocket retries with exponential backoff (1 s → 30 s) and resumes on its own.
If Hestia never comes back, nothing is lost but convenience — native device
schedules keep the house livable (spec §1).
