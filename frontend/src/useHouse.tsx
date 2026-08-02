import { createContext, useContext, useEffect, useRef, useState } from 'react'
import type { HouseState } from './types'

/**
 * One WebSocket for the whole app. Three honest link states:
 *  - live:        socket up, HA feeding us
 *  - ha-down:     socket up, but Hestia lost Home Assistant
 *  - app-offline: can't reach Hestia at all (showing cached state)
 * Last-known state persists in localStorage so an offline launch still
 * shows the house — clearly timestamped, never masquerading as live.
 */
export type LinkStatus = 'connecting' | 'live' | 'ha-down' | 'app-offline'

const CACHE_KEY = 'hestia:last-house'

interface Cached {
  house: HouseState
  savedAt: string
}

function loadCache(): Cached | null {
  try {
    const raw = localStorage.getItem(CACHE_KEY)
    return raw ? (JSON.parse(raw) as Cached) : null
  } catch {
    return null
  }
}

interface HouseContextValue {
  house: HouseState | null
  link: LinkStatus
  savedAt: string | null
  authNeeded: boolean
  reconnect: () => void
}

const HouseContext = createContext<HouseContextValue>({
  house: null, link: 'connecting', savedAt: null, authNeeded: false, reconnect: () => {},
})

export function HouseProvider({ children }: { children: React.ReactNode }) {
  const cached = useRef(loadCache())
  const [house, setHouse] = useState<HouseState | null>(cached.current?.house ?? null)
  const [savedAt, setSavedAt] = useState<string | null>(cached.current?.savedAt ?? null)
  const [wsUp, setWsUp] = useState(false)
  const [everFailed, setEverFailed] = useState(false) // a connect attempt genuinely failed
  const [authNeeded, setAuthNeeded] = useState(false)
  const [epoch, setEpoch] = useState(0) // bump to force a fresh connection (after login)

  useEffect(() => {
    let ws: WebSocket | null = null
    let closed = false
    let tries = 0
    let timer: ReturnType<typeof setTimeout> | undefined

    const connect = () => {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      ws = new WebSocket(`${proto}://${location.host}/api/ws`)
      ws.onopen = () => {
        tries = 0
        setWsUp(true)
        setEverFailed(false)
      }
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data)
        if (msg.type === 'hello' || msg.type === 'house') {
          const now = new Date().toISOString()
          setHouse(msg.house)
          setSavedAt(now)
          try {
            localStorage.setItem(CACHE_KEY, JSON.stringify({ house: msg.house, savedAt: now }))
          } catch { /* storage full — live view still works */ }
        }
      }
      ws.onclose = (ev) => {
        setWsUp(false)
        if (closed) return
        if (ev.code === 4401) {
          setAuthNeeded(true)
          return
        }
        setEverFailed(true)
        timer = setTimeout(connect, Math.min(30_000, 1000 * 2 ** tries++))
      }
      ws.onerror = () => ws?.close()
    }
    connect()

    const onUnauthorized = () => setAuthNeeded(true)
    window.addEventListener('hestia:unauthorized', onUnauthorized)
    return () => {
      closed = true
      if (timer) clearTimeout(timer)
      ws?.close()
      window.removeEventListener('hestia:unauthorized', onUnauthorized)
    }
  }, [epoch])

  // Cached-state launches show a neutral "connecting" until an attempt has
  // actually failed — no alarming banner during a normal app open.
  const link: LinkStatus = !wsUp
    ? (everFailed && house ? 'app-offline' : 'connecting')
    : house && !house.ha_connected ? 'ha-down' : 'live'

  const reconnect = () => {
    setAuthNeeded(false)
    setEpoch((e) => e + 1)
  }

  return (
    <HouseContext.Provider value={{ house, link, savedAt, authNeeded, reconnect }}>
      {children}
    </HouseContext.Provider>
  )
}

export const useHouse = () => useContext(HouseContext)
