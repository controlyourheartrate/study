import { useState } from 'react'
import { del, post } from '../api'
import { CalmUnavailable, Card, OverrideChip, Pill, ScheduleSparkline, Stepper } from '../components'
import type { SleepSideView } from '../types'
import { useHouse } from '../useHouse'

export default function Sleep() {
  const { house, link } = useHouse()
  if (!house) return <Card><p className="muted">Waiting for first state…</p></Card>
  return (
    <>
      <header className="screen-head"><h1>Sleep</h1></header>
      <div className="sleep-cards">
        {house.sleep.map((s) => (
          <SideCard key={s.key} side={s} canAct={link === 'live'} />
        ))}
      </div>
    </>
  )
}

function SideCard({ side, canAct }: { side: SleepSideView; canAct: boolean }) {
  const base = side.scheduled_f ?? side.target_f ?? 75
  const activeDelta = side.override?.status === 'active'
    ? Number(side.override.payload['delta_f'] ?? 0) : 0
  const [delta, setDelta] = useState(activeDelta)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const apply = async () => {
    setBusy(true)
    setError('')
    try {
      await post('/api/overrides/sleep-target', { side: side.key, delta_f: delta })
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
      setError(e instanceof Error ? e.message : 'could not end the override')
    }
  }

  return (
    <Card title={side.label} className="sleep-card">
      {side.water_low && <Pill tone="warn">water low — refill before bed</Pill>}
      {!side.available ? (
        <>
          <CalmUnavailable what="Sleepme" />
          {side.override && <OverrideChip ov={side.override} />}
        </>
      ) : (
        <>
          <div className="sleep-temps">
            <div>
              <div className="temp-big">{side.current_f != null ? Math.round(side.current_f) : '—'}°</div>
              <div className="temp-caption">bed now</div>
            </div>
            <div>
              <div className="temp-big accent-text">{side.target_f != null ? Math.round(side.target_f) : '—'}°</div>
              <div className="temp-caption">target</div>
            </div>
          </div>

          <ScheduleSparkline points={side.schedule} currentTarget={side.target_f} />

          {side.override ? (
            <OverrideChip ov={side.override} onCancel={cancel} disabled={!canAct} />
          ) : (
            <p className="muted">On tonight's schedule ({base}° now)</p>
          )}

          <div className="sleep-adjust">
            <span className="muted">Tonight:</span>
            <Stepper value={delta} onChange={setDelta} min={-10} max={10}
              unit={delta > 0 ? '° warmer' : delta < 0 ? '° cooler' : '° (schedule)'} />
            <button className="big-btn accent" disabled={!canAct || busy || delta === activeDelta}
              onClick={apply}>
              {busy ? '…' : `Set ${Math.round(base + delta)}° until wake`}
            </button>
          </div>
          <p className="fineprint">Reverts to schedule at 06:30 — nothing here is permanent.</p>
          {error && <p className="error">{error}</p>}
        </>
      )}
    </Card>
  )
}
