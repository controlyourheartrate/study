import { useState } from 'react'
import { del } from '../api'
import { Card, CommandBadge, Countdown, OverrideChip, Pill, fmtAge } from '../components'
import { useHouse } from '../useHouse'

export default function Now() {
  const { house, link } = useHouse()
  const [cancelError, setCancelError] = useState('')
  if (!house) return <Card><p className="muted">Waiting for first state…</p></Card>

  const cancel = async (id: number) => {
    setCancelError('')
    try {
      await del(`/api/overrides/${id}`)
    } catch (e) {
      setCancelError(e instanceof Error ? e.message : 'could not end the override')
    }
  }
  const th = house.climate
  const dot = link === 'live' ? 'ok' : 'stale'

  return (
    <>
      <header className="screen-head">
        <h1>Hestia</h1>
        <span className={`live-dot live-${dot}`}
          title={link === 'live' ? 'live' : `last update ${fmtAge(house.as_of)}`} />
      </header>

      {house.system.revert_alerts > 0 && (
        <div className="banner banner-stale">
          <strong>{house.system.revert_alerts} override{house.system.revert_alerts > 1 ? 's' : ''} past
          expiry</strong> — revert hasn't reached Home Assistant yet; retrying. See System.
        </div>
      )}

      <div className="tile-grid">
        <Card className="tile">
          <div className="tile-label">Lights</div>
          <div className="tile-value">{house.lights_on}<span className="tile-unit"> / {house.lights_total} on</span></div>
          <div className="tile-sub">{house.lights.filter(l => l.on).map(l => l.name).join(' · ') || 'all off'}</div>
        </Card>

        <Card className="tile">
          <div className="tile-label">Temperature</div>
          <div className="tile-value">{house.indoor_f != null ? Math.round(house.indoor_f) : '—'}°
            <span className="tile-unit"> in</span></div>
          <div className="tile-sub">{house.outdoor_f != null ? `${Math.round(house.outdoor_f)}° outside` : 'outdoor unknown'}</div>
        </Card>

        <Card className="tile">
          <div className="tile-label">Thermostat</div>
          {th.available ? (
            <>
              <div className="tile-value">{th.target_f != null ? Math.round(th.target_f) : '—'}°
                <span className="tile-unit"> target</span></div>
              <div className="tile-sub">
                {th.hvac_action ?? th.mode}{th.away ? ' · away' : ''}
                {th.hold && <> · held <CommandBadge ov={th.hold} /></>}
              </div>
            </>
          ) : (
            <div className="tile-sub">unavailable — native schedule in control</div>
          )}
        </Card>

        <Card className="tile">
          <div className="tile-label">Home</div>
          <div className="tile-people">
            {house.people.map(p => (
              <span key={p.name} className={`person ${p.home ? 'person-home' : ''}`}>{p.name}</span>
            ))}
          </div>
          <div className="tile-sub">{house.people.filter(p => p.home).length ? '' : 'nobody home'}</div>
        </Card>
      </div>

      <Card title="Sleep">
        <div className="sleep-row">
          {house.sleep.map(s => (
            <div key={s.key} className="sleep-mini">
              <div className="sleep-mini-name">{s.label}</div>
              {s.available ? (
                <div className="sleep-mini-temps">
                  {s.current_f != null ? Math.round(s.current_f) : '—'}° → {s.target_f != null ? Math.round(s.target_f) : '—'}°
                </div>
              ) : (
                <Pill tone="muted">native schedule</Pill>
              )}
              {s.water_low && <Pill tone="warn">water low</Pill>}
            </div>
          ))}
        </div>
      </Card>

      <Card title="Evening">
        <div className="row-between">
          <span className="evening-phase-word">{phaseWord(house.evening.phase, house.evening.mode)}</span>
          {house.evening.override && <Countdown until={house.evening.override.expires_at} />}
        </div>
      </Card>

      {house.active_overrides.length > 0 && (
        <Card title="Active overrides">
          {house.active_overrides.map(ov => (
            <OverrideChip key={ov.id} ov={ov} onCancel={cancel} disabled={link !== 'live'} />
          ))}
          {cancelError && <p className="error">{cancelError}</p>}
        </Card>
      )}
    </>
  )
}

function phaseWord(phase: string, mode: string): string {
  if (mode === 'paused') return 'Automation paused'
  if (mode === 'late') return 'Late evening — cutoff shifted +1h'
  switch (phase) {
    case 'day': return 'Daytime — evening curve starts at sunset'
    case 'dimming': return 'Dimming toward cutoff'
    case 'cutoff': return 'Past cutoff — winding down'
    case 'sleep': return 'Sleep hours'
    default: return 'Unknown'
  }
}
