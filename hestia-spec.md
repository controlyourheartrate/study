# Hestia — Home Automation Control Surface

**Build spec for Claude Code**
**Owner:** Blake · **Date:** 2026-08-01 · **Status:** Ready to build
**Precedent:** Plutus (FastAPI + Postgres + React/Vite PWA, Tailscale-only). Hestia follows the same architectural style and conventions.

---

## 1. What Hestia Is — and Is Not

Hestia is a **control and visibility surface** for the household automation system. It is a progressive web app the family uses from iPhones to see house state and issue bounded overrides.

**Hestia is NOT the automation brain.** Home Assistant on the Raspberry Pi 5 owns all automation logic — schedules, curves, scenes, presence reactions. Hestia talks to HA; it never bypasses it to reach devices directly.

This division is a hard constraint, not a preference. It came out of an adversarial design review:

1. **Native device schedules are the failure floor.** Caséta dimmers, the Honeywell's onboard schedule, and the Dock Pros' native programs must keep the house livable if HA — or Hestia — dies. Nothing in Hestia may become load-bearing for daily life.
2. **All overrides are bounded and expiring.** Every override Hestia issues carries an expiry and reverts to schedule. No indefinite holds, ever. If HA can't express an expiring override for a device, Hestia doesn't offer that override.
3. **If Hestia is down, nothing is lost but convenience.**

## 2. System Context

```
iPhones (family, via Tailscale)
   │  HTTPS (PWA)
   ▼
HESTIA  — FastAPI backend + React/Vite PWA frontend
   │  HA REST API + WebSocket API (long-lived access token)
   ▼
HOME ASSISTANT (Raspberry Pi 5, 8GB, HAOS)  — the automation brain
   ├─ Lutron Caséta bridge L-BDG2 (LOCAL, configured by direct IP)
   ├─ Honeywell 9000-series thermostat (CLOUD via Total Connect Comfort — flaky; commands may need confirm/retry)
   ├─ Sleepme Dock Pro DP999NA ×2 (CLOUD API, community integration — treat as unreliable)
   ├─ UniFi UCG Max (LOCAL — presence confirmation + network telemetry)
   └─ Alexa bridge via Nabu Casa (voice; ~14 Echo endpoints)
```

Network facts the build must respect:
- Trusted network `10.5.0.x`, IoT VLAN `10.5.30.x`. HA lives on the **trusted** network with scoped firewall rules to IoT devices — do not assume flat connectivity.
- Hestia is **Tailscale-only**, like Plutus. No public exposure, no port forwarding, no cloud tunnel. Serve over the tailnet; use Tailscale identity if convenient, otherwise a simple family-member login.
- Deployment target: container(s) on the Pi 5 alongside HAOS is acceptable if resource-light; otherwise a small compose stack on the existing lab network reachable over the tailnet. Do **not** place standing services on Anvil/Forge/Nexus.

## 3. Data & Integration Rules

- All device state comes from the **HA WebSocket API** (live) with REST as fallback. Subscribe once, fan out to clients; do not poll HA per-client.
- All commands go through **HA service calls**. Never call Lutron, Sleepme, Honeywell, or UniFi APIs directly from Hestia.
- Persist to Postgres (same conventions as Plutus): override audit log (who/what/when/expiry), daily state snapshots for history views, and app config. Do not duplicate HA's recorder database — store only what Hestia's own views need.
- Honeywell commands must use a **confirm-and-retry pattern**: issue, verify the setpoint changed, retry a bounded number of times, then surface failure honestly in the UI. The TCC service is known-unstable.
- Sleepme entities may go unavailable without warning. The UI must show "integration unavailable — native schedule in control" as a *normal, calm state*, not an error screen.
- Presence is **composite**: HA companion-app presence primary, UniFi confirmation, with departure hold. Hestia displays presence; it never computes it.

## 4. Screens (v1)

Five screens. Resist adding more.

1. **Now** — the default. House at a glance: lights summary, indoor/outdoor temp, thermostat state + target, both Dock Pro states (per-side, labeled by owner), who's home, and any active override with its countdown. One glance answers "is the house doing what it should?"
2. **Evening** — the circadian view. Where we are on tonight's dimming curve (sunset-anchored → 21:30 cutoff → 22:30 sleep target), and the three household escape hatches as large buttons: **Normal Evening** · **Late Evening** (shifts cutoff +1h, expires at midnight) · **Pause Until Tomorrow** (suspends lighting automation, auto-resumes at 06:30). These map 1:1 to HA scenes/scripts — Hestia only triggers them.
3. **Sleep** — both Dock Pros side by side. Current temp, target, tonight's schedule curve, water-level warning if exposed. Per-side bounded override: adjust tonight's target ±, expiring at wake time. Clearly labeled per person.
4. **Climate** — thermostat state, today's schedule, away status. Bounded override: hold a setpoint for 1–4 hours max, then revert to schedule. Show last-command status honestly (confirmed / retrying / failed).
5. **System** — health, not control. HA reachability, integration status per subsystem (Caséta / Honeywell / Sleepme / UniFi / Alexa), Pi vitals if cheaply available, last successful backup timestamp, and the override audit log. This is the "why did the house do that" screen.

## 5. Design Direction

Same product feel as Plutus: fast, dense-but-calm, dark-first, obviously trustworthy. Household members include non-technical users — the Evening screen in particular must be usable by anyone in the family in under five seconds. Big touch targets for the three escape hatches. PWA installable to the iPhone home screen with proper icons and offline shell (offline mode shows last-known state clearly timestamped, never stale data masquerading as live).

## 6. Explicitly Out of Scope for v1

- Any automation logic, scheduling engine, or curve computation (HA owns these)
- Biometric/wearable integration of any kind (struck from the project entirely)
- eufy doorbell/camera anything (Alexa-native handles it)
- Media, Plex, NAS
- Voice (Alexa handles it; Hestia is screens only)
- Multi-home support, user management beyond the family, theming options

## 7. Verification Expectations

- Backend: tests for override expiry logic (the one thing that must never fail open), the Honeywell confirm/retry path, and WebSocket reconnect/backoff.
- A degradation drill documented and passing: kill the HA connection mid-session and demonstrate the UI enters last-known-state mode honestly; restore and demonstrate recovery without refresh.
- Lighthouse PWA installability passing.
- No secrets in the repo; HA token and DB credentials via environment, documented in `.env.example`.

---

## Kickoff Prompt

Copy everything inside this block to Claude Code as the opening message.

```text
Read hestia-spec.md in this directory in full before writing any code. It
defines Hestia, a Tailscale-only progressive web app that serves as the
control and visibility surface for my Home Assistant-based home automation
system. Architecture, stack conventions, and hard constraints follow my
existing Plutus project: FastAPI backend, Postgres, React + Vite PWA
frontend, docker-compose deployment.

Non-negotiables, restated from the spec:
1. Home Assistant is the automation brain. Hestia only reads state via the
   HA WebSocket/REST APIs and issues HA service calls. It never talks to
   devices or vendor clouds directly.
2. Every override Hestia can issue is bounded and expiring. No control in
   the UI may create an indefinite hold. Override expiry is the most
   important logic in the app — test it thoroughly.
3. Integration failure is a normal state. Cloud-backed subsystems (Honeywell,
   Sleepme) go unavailable routinely; the UI must present "native schedule
   in control" calmly rather than as an error.
4. Tailscale-only. No public exposure of any kind.

Build v1 with the five screens specified: Now, Evening, Sleep, Climate,
System. Do not add screens, features, abstractions, or defensive layers
beyond the spec. Build the simplest version that works well and leaves a
clear iteration path.

I do not have a running Home Assistant instance yet — it is being stood up
in parallel. Therefore: define a thin HA client interface and ship with two
implementations, the real WebSocket/REST client and a mock that replays
realistic entity states (including unavailable states) so the full UI is
developable and demoable today. Make switching between them a single
environment variable.

Proceed autonomously. When you have enough information to act, act. Pause
only for destructive or irreversible actions, paid services, or decisions
the spec genuinely does not cover. Before reporting completion, audit your
claims against evidence: run the tests, run the degradation drill in
section 7, and state plainly anything that remains unverified.

Start by proposing the repo structure and data model in brief, then build.
```
