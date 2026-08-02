import { useEffect, useState } from 'react'
import { BrowserRouter, NavLink, Route, Routes } from 'react-router-dom'
import { get, post } from './api'
import { StatusBanner } from './components'
import Climate from './screens/Climate'
import Evening from './screens/Evening'
import Now from './screens/Now'
import Sleep from './screens/Sleep'
import System from './screens/System'
import type { AuthMe } from './types'
import { HouseProvider, useHouse } from './useHouse'

const TABS = [
  { to: '/', label: 'Now', icon: 'M3 11.5 12 4l9 7.5M5.5 10v9h13v-9' },
  { to: '/evening', label: 'Evening', icon: 'M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5Z' },
  { to: '/sleep', label: 'Sleep', icon: 'M3 18v-8m0 4h18v4m0-4v-2a3 3 0 0 0-3-3h-8v5' },
  { to: '/climate', label: 'Climate', icon: 'M12 4a2 2 0 0 1 2 2v7.2a4 4 0 1 1-4 0V6a2 2 0 0 1 2-2Z' },
  { to: '/system', label: 'System', icon: 'M3 12h4l2.5-6 4 12L16 12h5' },
]

function TabBar() {
  return (
    <nav className="tabbar">
      {TABS.map((t) => (
        <NavLink key={t.to} to={t.to} end={t.to === '/'}
          className={({ isActive }) => `tab ${isActive ? 'tab-active' : ''}`}>
          <svg viewBox="0 0 24 24" className="tab-icon" aria-hidden="true">
            <path d={t.icon} fill="none" stroke="currentColor" strokeWidth="1.8"
              strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span>{t.label}</span>
        </NavLink>
      ))}
    </nav>
  )
}

function LoginScreen({ me, onDone }: { me: AuthMe; onDone: () => void }) {
  const [name, setName] = useState(me.family[0] ?? '')
  const [pin, setPin] = useState('')
  const [error, setError] = useState('')
  const submit = async () => {
    try {
      await post('/api/auth/login', { name, pin })
      onDone()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'sign in failed')
    }
  }
  return (
    <div className="login">
      <img src="/icon-192.png" alt="" className="login-logo" />
      <h1>Hestia</h1>
      <p className="login-hint">Who's this?</p>
      <div className="login-names">
        {me.family.map((n) => (
          <button key={n} className={`login-name ${n === name ? 'login-name-active' : ''}`}
            onClick={() => setName(n)}>{n}</button>
        ))}
      </div>
      <input className="login-pin" type="password" inputMode="numeric" placeholder="Family PIN"
        value={pin} onChange={(e) => setPin(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && submit()} />
      {error && <p className="login-error">{error}</p>}
      <button className="big-btn accent login-submit" onClick={submit} disabled={!name || !pin}>
        Sign in
      </button>
    </div>
  )
}

function Shell() {
  const { authNeeded, reconnect } = useHouse()
  const [me, setMe] = useState<AuthMe | null>(null)
  const [checked, setChecked] = useState(false)

  useEffect(() => {
    get<AuthMe>('/api/auth/me')
      .then(setMe)
      .catch(() => { /* 401 in pin mode → authNeeded flips via event */ })
      .finally(() => setChecked(true))
  }, [authNeeded])

  if (!checked) return <div className="boot">Hestia</div>
  const needLogin = authNeeded || (me?.auth_mode === 'pin' && !me.signed_in)
  if (needLogin && me) {
    return <LoginScreen me={me} onDone={reconnect} />
  }

  return (
    <div className="app">
      <StatusBanner />
      <main className="main">
        <Routes>
          <Route path="/" element={<Now />} />
          <Route path="/evening" element={<Evening />} />
          <Route path="/sleep" element={<Sleep />} />
          <Route path="/climate" element={<Climate />} />
          <Route path="/system" element={<System />} />
          <Route path="*" element={<Now />} />
        </Routes>
      </main>
      <TabBar />
    </div>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <HouseProvider>
        <Shell />
      </HouseProvider>
    </BrowserRouter>
  )
}
