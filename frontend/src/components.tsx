import { useEffect, useState } from 'react'
import type { OverrideInfo, SchedulePoint } from './types'
import { useHouse } from './useHouse'

// ---- time helpers ----

export function fmtTime(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
}

export function fmtAge(iso: string): string {
  const mins = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000))
  if (mins < 1) return 'just now'
  if (mins < 60) return `${mins}m ago`
  const h = Math.floor(mins / 60)
  return h < 24 ? `${h}h ${mins % 60}m ago` : new Date(iso).toLocaleString()
}

function remainingText(iso: string): string {
  const ms = new Date(iso).getTime() - Date.now()
  if (ms <= 0) return 'ending…'
  const mins = Math.ceil(ms / 60000)
  if (mins < 60) return `${mins}m left`
  return `${Math.floor(mins / 60)}h ${mins % 60}m left`
}

export function Countdown({ until }: { until: string }) {
  const [, tick] = useState(0)
  useEffect(() => {
    const t = setInterval(() => tick((n) => n + 1), 1000)
    return () => clearInterval(t)
  }, [])
  return (
    <span className="countdown" title={`until ${fmtTime(until)}`}>
      {remainingText(until)} · until {fmtTime(until)}
    </span>
  )
}

// ---- status banner (offline / degraded honesty) ----

export function StatusBanner() {
  const { house, link, savedAt } = useHouse()
  if (link === 'live') return null
  if (link === 'connecting') return <div className="banner banner-wait">Connecting to Hestia…</div>
  const stamp = link === 'ha-down' ? house?.as_of : savedAt
  const label = link === 'ha-down'
    ? 'Home Assistant unreachable'
    : 'Hestia unreachable'
  return (
    <div className="banner banner-stale">
      <strong>{label}</strong>
      <span> — showing last known state{stamp ? ` from ${fmtAge(stamp)}` : ''}. Native schedules remain in control.</span>
    </div>
  )
}

// ---- small primitives ----

export function Card(props: { title?: string; children: React.ReactNode; className?: string }) {
  return (
    <section className={`card ${props.className ?? ''}`}>
      {props.title && <h2 className="card-title">{props.title}</h2>}
      {props.children}
    </section>
  )
}

export function Pill({ tone, children }: { tone: 'ok' | 'warn' | 'bad' | 'muted' | 'accent'; children: React.ReactNode }) {
  return <span className={`pill pill-${tone}`}>{children}</span>
}

export function Stepper(props: { value: number; onChange: (v: number) => void; step?: number; min?: number; max?: number; unit?: string }) {
  const { value, onChange, step = 1, min = -Infinity, max = Infinity, unit = '°' } = props
  return (
    <div className="stepper">
      <button className="stepper-btn" aria-label="decrease" onClick={() => onChange(Math.max(min, value - step))}>−</button>
      <span className="stepper-value">{value}{unit}</span>
      <button className="stepper-btn" aria-label="increase" onClick={() => onChange(Math.min(max, value + step))}>+</button>
    </div>
  )
}

export function OverrideChip({ ov, onCancel, disabled }: {
  ov: OverrideInfo; onCancel?: (id: number) => void; disabled?: boolean
}) {
  const failing = ov.status === 'revert_failed'
  return (
    <div className={`override-chip ${failing ? 'override-failing' : ''}`}>
      <div className="override-chip-main">
        <span className="override-label">{ov.label}</span>
        <span className="override-by">{ov.issued_by}</span>
      </div>
      <div className="override-chip-sub">
        {failing
          ? <Pill tone="bad">expired — revert retrying</Pill>
          : <Countdown until={ov.expires_at} />}
        <CommandBadge ov={ov} />
        {onCancel && ov.status === 'active' && (
          <button className="link-btn" disabled={disabled}
            onClick={() => onCancel(ov.id)}>End now</button>
        )}
      </div>
    </div>
  )
}

export function CommandBadge({ ov }: { ov: OverrideInfo }) {
  if (!ov.command_status) return null
  switch (ov.command_status) {
    case 'pending': return <Pill tone="muted">confirming…</Pill>
    case 'retrying': return <Pill tone="warn">retrying (attempt {ov.command_attempts})</Pill>
    case 'confirmed': return <Pill tone="ok">confirmed</Pill>
    case 'failed': return <Pill tone="bad">not accepted</Pill>
  }
}

// ---- schedule sparkline (single series per labeled card; marks #5f8ae4) ----

export function ScheduleSparkline({ points, currentTarget }: { points: SchedulePoint[]; currentTarget: number | null }) {
  if (points.length < 2) return null
  const W = 260, H = 56, PAD = 8
  const toMin = (at: string) => {
    const [h, m] = at.split(':').map(Number)
    return h * 60 + m
  }
  // Night schedules wrap past midnight; unroll into a monotonic timeline.
  let last = -1
  const unrolled = points.map((p) => {
    let m = toMin(p.at)
    if (m <= last) m += 1440
    last = m
    return { m, temp: p.temp }
  })
  const xs = unrolled.map((p) => p.m)
  const temps = unrolled.map((p) => p.temp)
  const [minX, maxX] = [Math.min(...xs), Math.max(...xs)]
  const [minT, maxT] = [Math.min(...temps) - 1, Math.max(...temps) + 1]
  const x = (m: number) => PAD + ((m - minX) / (maxX - minX)) * (W - 2 * PAD)
  const y = (t: number) => H - PAD - ((t - minT) / (maxT - minT)) * (H - 2 * PAD)
  // Step curve: schedules hold a value until the next change.
  let d = `M ${x(unrolled[0].m)} ${y(unrolled[0].temp)}`
  for (let i = 1; i < unrolled.length; i++) {
    d += ` H ${x(unrolled[i].m)} V ${y(unrolled[i].temp)}`
  }
  d += ` H ${W - PAD}`
  return (
    <svg className="sparkline" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="tonight's schedule">
      <path d={d} fill="none" stroke="#5f8ae4" strokeWidth="2" strokeLinejoin="round" />
      {currentTarget != null && (
        <line x1={PAD} x2={W - PAD} y1={y(Math.max(minT, Math.min(maxT, currentTarget)))}
          y2={y(Math.max(minT, Math.min(maxT, currentTarget)))}
          stroke="#c0863f" strokeWidth="2" strokeDasharray="3 4" />
      )}
      {unrolled.map((p, i) => (
        <text key={i} x={x(p.m)} y={H - 1} className="sparkline-label"
          textAnchor={i === 0 ? 'start' : i === unrolled.length - 1 ? 'end' : 'middle'}>
          {points[i].at}
        </text>
      ))}
    </svg>
  )
}

// ---- unavailable = calm, not scary ----

export function CalmUnavailable({ what }: { what: string }) {
  return (
    <div className="calm-unavailable">
      <span className="calm-dot" />
      <div>
        <div className="calm-title">{what} integration unavailable</div>
        <div className="calm-sub">Native schedule in control — this is normal, it recovers on its own.</div>
      </div>
    </div>
  )
}
