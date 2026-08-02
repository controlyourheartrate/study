import { useState } from 'react'
import { del, post } from '../api'
import { CalmUnavailable, Card, CommandBadge, Countdown, Pill, ScheduleSparkline, Stepper } from '../components'
import { useHouse } from '../useHouse'

const DURATIONS = [1, 2, 3, 4]

export default function Climate() {
  const { house, link } = useHouse()
  const th = house?.climate
  const [target, setTarget] = useState<number | null>(null)
  const [hours, setHours] = useState(2)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  if (!house || !th) return <Card><p className="muted">Waiting for first state…</p></Card>

  const canAct = link === 'live' && th.available
  const effectiveTarget = target ?? (th.target_f != null ? Math.round(th.target_f) : 70)

  const hold = async () => {
    setBusy(true)
    setError('')
    try {
      await post('/api/overrides/climate-hold', { target_f: effectiveTarget, hours })
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed')
    } finally {
      setBusy(false)
    }
  }
  const cancel = async (id: number) => {
    setError('')
    try {
      await del(`/api/overrides/${id}`)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'could not end the hold')
    }
  }

  return (
    <>
      <header className="screen-head"><h1>Climate</h1></header>

      <Card>
        {!th.available ? (
          <CalmUnavailable what="Honeywell" />
        ) : (
          <>
            <div className="sleep-temps">
              <div>
                <div className="temp-big">{th.current_f != null ? Math.round(th.current_f) : '—'}°</div>
                <div className="temp-caption">inside</div>
              </div>
              <div>
                <div className="temp-big accent-text">{th.target_f != null ? Math.round(th.target_f) : '—'}°</div>
                <div className="temp-caption">target</div>
              </div>
              <div>
                <div className="temp-mid">{th.hvac_action ?? th.mode ?? '—'}</div>
                <div className="temp-caption">{th.away ? 'away' : 'status'}</div>
              </div>
            </div>
            {th.schedule.length > 0 && (
              <>
                <h3 className="mini-title">Today's schedule</h3>
                <ScheduleSparkline points={th.schedule} currentTarget={th.scheduled_f} />
              </>
            )}
          </>
        )}
      </Card>

      {th.hold ? (
        <Card title="Active hold">
          <div className="override-chip">
            <div className="override-chip-main">
              <span className="override-label">{th.hold.label}</span>
              <span className="override-by">{th.hold.issued_by}</span>
            </div>
            <div className="override-chip-sub">
              {th.hold.status === 'revert_failed'
                ? <Pill tone="bad">expired — revert retrying</Pill>
                : <Countdown until={th.hold.expires_at} />}
              <CommandBadge ov={th.hold} />
              {th.hold.status === 'active' && (
                <button className="link-btn" disabled={link !== 'live'}
                  onClick={() => cancel(th.hold!.id)}>End hold</button>
              )}
            </div>
            {error && <p className="error">{error}</p>}
            {th.hold.command_status === 'failed' && (
              <p className="error">The thermostat never confirmed this setpoint. The hold was
                closed out and the schedule re-asserted — the TCC cloud does this sometimes;
                try again in a few minutes.</p>
            )}
          </div>
        </Card>
      ) : (
        <Card title="Hold a temperature">
          <div className="hold-controls">
            <Stepper value={effectiveTarget} onChange={setTarget} min={60} max={85} />
            <div className="duration-row">
              {DURATIONS.map((h) => (
                <button key={h} className={`chip-btn ${hours === h ? 'chip-btn-active' : ''}`}
                  onClick={() => setHours(h)}>{h}h</button>
              ))}
            </div>
            <button className="big-btn accent" disabled={!canAct || busy} onClick={hold}>
              {busy ? '…' : `Hold ${effectiveTarget}° for ${hours}h`}
            </button>
            <p className="fineprint">Reverts to the schedule automatically. Commands are confirmed
              against the thermostat — flaky cloud retries are surfaced honestly, 1–4 hours max.</p>
            {!canAct && <p className="muted">Controls need a live link and a reachable thermostat.</p>}
            {error && <p className="error">{error}</p>}
          </div>
        </Card>
      )}
    </>
  )
}
