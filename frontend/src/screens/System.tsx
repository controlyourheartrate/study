import { useEffect, useState } from 'react'
import { get } from '../api'
import { Card, Pill, fmtAge } from '../components'
import type { OverrideRecord } from '../types'
import { useHouse } from '../useHouse'

/** Health, not control — the "why did the house do that" screen. */
export default function System() {
  const { house, link, savedAt } = useHouse()
  const [log, setLog] = useState<OverrideRecord[]>([])
  const [expanded, setExpanded] = useState<number | null>(null)

  const overrideCount = house?.active_overrides.length ?? 0
  useEffect(() => {
    get<OverrideRecord[]>('/api/overrides?limit=30').then(setLog).catch(() => {})
  }, [overrideCount, link])

  if (!house) return <Card><p className="muted">Waiting for first state…</p></Card>
  const sys = house.system

  return (
    <>
      <header className="screen-head"><h1>System</h1></header>

      <Card title="Home Assistant">
        <div className="row-between">
          <span>{sys.ha_connected ? 'Connected' : 'Unreachable'}</span>
          <Pill tone={sys.ha_connected ? 'ok' : 'bad'}>
            {sys.ha_connected ? 'live' : 'down'}
          </Pill>
        </div>
        <p className="muted">Last state update {fmtAge(house.as_of)}
          {link === 'app-offline' && savedAt ? ` · cached ${fmtAge(savedAt)}` : ''}</p>
        {sys.revert_alerts > 0 && (
          <p className="error">{sys.revert_alerts} override(s) past expiry with undelivered
            reverts — Hestia is retrying until they land.</p>
        )}
      </Card>

      <Card title="Integrations">
        {sys.subsystems.map((s) => (
          <div key={s.key} className="row-between subsystem-row">
            <div>
              <div>{s.label}</div>
              <div className="muted small">{s.detail}</div>
            </div>
            <Pill tone={s.status === 'ok' ? 'ok' : s.status === 'unavailable' ? 'muted' : 'warn'}>
              {s.status === 'unavailable' ? 'native control' : s.status}
            </Pill>
          </div>
        ))}
      </Card>

      <Card title="Raspberry Pi">
        <div className="vitals-row">
          <Vital label="CPU" value={sys.pi_cpu_pct} unit="%" />
          <Vital label="Memory" value={sys.pi_mem_pct} unit="%" />
          <Vital label="Temp" value={sys.pi_temp_c} unit="°C" />
        </div>
        <p className="muted">Last successful backup: {sys.last_backup ? fmtAge(sys.last_backup) : 'unknown'}</p>
      </Card>

      <Card title="Override log">
        {log.length === 0 && <p className="muted">Nothing yet.</p>}
        {log.map((r) => (
          <div key={r.id} className="log-row" onClick={() => setExpanded(expanded === r.id ? null : r.id)}>
            <div className="row-between">
              <div>
                <div>{r.label}</div>
                <div className="muted small">{r.issued_by} · {new Date(r.issued_at).toLocaleString()}</div>
              </div>
              <Pill tone={toneFor(r.status)}>{r.status.replace('_', ' ')}</Pill>
            </div>
            {expanded === r.id && (
              <ul className="log-events">
                {r.events.map((e, i) => (
                  <li key={i}><span className="muted small">{new Date(e.at).toLocaleTimeString()}</span> {e.event}
                    {e.detail && Object.keys(e.detail).length > 0 && (
                      <span className="muted small"> {JSON.stringify(e.detail)}</span>
                    )}
                  </li>
                ))}
                {r.last_error && <li className="error small">{r.last_error}</li>}
              </ul>
            )}
          </div>
        ))}
      </Card>
    </>
  )
}

function Vital({ label, value, unit }: { label: string; value: number | null; unit: string }) {
  return (
    <div className="vital">
      <div className="vital-value">{value != null ? `${Math.round(value)}${unit}` : '—'}</div>
      <div className="temp-caption">{label}</div>
    </div>
  )
}

function toneFor(status: string): 'ok' | 'warn' | 'bad' | 'muted' | 'accent' {
  switch (status) {
    case 'active': return 'accent'
    case 'expired': case 'cancelled': return 'muted'
    case 'superseded': return 'muted'
    case 'revert_failed': case 'failed': return 'bad'
    default: return 'muted'
  }
}
