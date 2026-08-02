import { useState } from 'react'
import { post } from '../api'
import { Card, Countdown } from '../components'
import { useHouse } from '../useHouse'

/**
 * The five-second screen: where tonight stands, and three big escape
 * hatches. Buttons trigger HA scenes; Hestia adds only the bounded expiry.
 */
export default function Evening() {
  const { house, link } = useHouse()
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState('')
  if (!house) return <Card><p className="muted">Waiting for first state…</p></Card>

  const ev = house.evening
  const canAct = link === 'live'

  const act = async (mode: 'normal' | 'late' | 'pause') => {
    setBusy(mode)
    setError('')
    try {
      await post('/api/overrides/evening', { mode })
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed')
    } finally {
      setBusy(null)
    }
  }

  return (
    <>
      <header className="screen-head"><h1>Evening</h1></header>

      <Card>
        <EveningTimeline sunset={ev.sunset} cutoff={ev.cutoff} sleep={ev.sleep_target}
          phase={ev.phase} pct={ev.progress_pct} />
        <div className="row-between" style={{ marginTop: 10 }}>
          <span className="evening-mode-word">{modeWord(ev.mode, ev.phase)}</span>
          {ev.override && <Countdown until={ev.override.expires_at} />}
        </div>
      </Card>

      <div className="hatches">
        <button className={`big-btn hatch ${ev.mode === 'normal' ? 'hatch-current' : ''}`}
          disabled={!canAct || busy !== null} onClick={() => act('normal')}>
          <span className="hatch-title">{busy === 'normal' ? '…' : 'Normal Evening'}</span>
          <span className="hatch-sub">Back on tonight's plan</span>
        </button>
        <button className={`big-btn hatch ${ev.mode === 'late' ? 'hatch-current' : ''}`}
          disabled={!canAct || busy !== null} onClick={() => act('late')}>
          <span className="hatch-title">{busy === 'late' ? '…' : 'Late Evening'}</span>
          <span className="hatch-sub">Cutoff +1 hour · ends at midnight</span>
        </button>
        <button className={`big-btn hatch ${ev.mode === 'paused' ? 'hatch-current' : ''}`}
          disabled={!canAct || busy !== null} onClick={() => act('pause')}>
          <span className="hatch-title">{busy === 'pause' ? '…' : 'Pause Until Tomorrow'}</span>
          <span className="hatch-sub">Lights automation off · resumes 06:30</span>
        </button>
      </div>

      {!canAct && <p className="muted center">Controls need a live link — showing last known state.</p>}
      {error && <p className="error center">{error}</p>}
    </>
  )
}

function modeWord(mode: string, phase: string): string {
  if (mode === 'paused') return 'Paused — automation is off until 06:30'
  if (mode === 'late') return 'Late evening tonight'
  switch (phase) {
    case 'day': return 'Normal evening planned'
    case 'dimming': return 'Dimming on schedule'
    case 'cutoff': return 'Past cutoff'
    case 'sleep': return 'Sleep hours'
    default: return '—'
  }
}

function EveningTimeline(props: { sunset: string | null; cutoff: string | null; sleep: string | null; phase: string; pct: number }) {
  const { sunset, cutoff, sleep, phase, pct } = props
  // Progress along sunset→cutoff, full past cutoff.
  const fill = phase === 'day' ? 0 : phase === 'dimming' ? pct : 100
  return (
    <div className="timeline">
      <div className="timeline-track">
        <div className="timeline-fill" style={{ width: `${fill}%` }} />
      </div>
      <div className="timeline-marks">
        <span><b>{sunset ?? '—'}</b><br />sunset</span>
        <span><b>{cutoff ?? '—'}</b><br />cutoff</span>
        <span><b>{sleep ?? '—'}</b><br />sleep</span>
      </div>
    </div>
  )
}
