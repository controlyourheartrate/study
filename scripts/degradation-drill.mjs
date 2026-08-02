/**
 * Degradation drill (spec §7): kill the HA connection mid-session, prove the
 * UI enters last-known-state mode honestly, restore, prove recovery with no
 * refresh. Run against a mock-mode backend serving the built frontend:
 *
 *   cd backend && HESTIA_HA_MODE=mock .venv/bin/uvicorn app.main:app --port 8000 &
 *   node scripts/degradation-drill.mjs
 *
 * Exits non-zero on any failed assertion. Screenshots land in docs/img/.
 */
import { createRequire } from 'module'
import { mkdirSync } from 'fs'

const require = createRequire(new URL('../frontend/package.json', import.meta.url))
const { chromium } = require('playwright')

const BASE = process.env.DRILL_BASE ?? 'http://localhost:8000'
const OUT = new URL('../docs/img/', import.meta.url).pathname
mkdirSync(OUT, { recursive: true })

const fail = (msg) => { console.error(`✗ ${msg}`); process.exit(1) }
const ok = (msg) => console.log(`✓ ${msg}`)

const api = async (method, path) => {
  const res = await fetch(BASE + path, { method })
  if (!res.ok) fail(`${method} ${path} → ${res.status}`)
  return res.json()
}

const health = await api('GET', '/api/health')
if (health.ha_mode !== 'mock') fail('backend must run with HESTIA_HA_MODE=mock')

const browser = await chromium.launch({ executablePath: '/opt/pw-browsers/chromium' })
const page = await browser.newPage({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2 })

// -- 1. live session --
await page.goto(BASE + '/')
await page.waitForSelector('.live-ok', { timeout: 10_000 })
if (await page.locator('.banner-stale').count()) fail('stale banner visible while live')
await page.evaluate(() => { window.__drill_no_reload = true })
await page.screenshot({ path: OUT + 'drill-1-live.png' })
ok('live session established (green dot, no stale banner)')

// -- 2. kill HA mid-session --
await api('POST', '/api/debug/ha/disconnect')
await page.waitForSelector('.banner-stale', { timeout: 10_000 })
const bannerText = await page.locator('.banner-stale').innerText()
if (!/home assistant unreachable/i.test(bannerText)) fail(`unexpected banner: "${bannerText}"`)
if (!/last known state/i.test(bannerText)) fail('banner does not admit staleness')
ok(`HA link severed → honest banner: "${bannerText.replace(/\s+/g, ' ').trim()}"`)

// last-known data still rendered (not blanked), timestamped
const tempTile = await page.locator('.tile-value').nth(1).innerText()
if (!/\d/.test(tempTile)) fail('last-known temperature no longer rendered')
const asOfStale = (await api('GET', '/api/state')).as_of
await page.screenshot({ path: OUT + 'drill-2-degraded.png' })
ok(`last-known state still shown (indoor ${tempTile.replace(/\n/g, ' ')}), as_of frozen at ${asOfStale}`)

// as_of must not advance while blind
await new Promise((r) => setTimeout(r, 3000))
const asOfStale2 = (await api('GET', '/api/state')).as_of
if (asOfStale2 !== asOfStale) fail('as_of advanced while HA was down — freshness faked')
ok('as_of did not advance while disconnected (no fake freshness)')

// -- 3. restore, no refresh --
await api('POST', '/api/debug/ha/reconnect')
await page.waitForSelector('.banner-stale', { state: 'detached', timeout: 15_000 })
await page.waitForSelector('.live-ok', { timeout: 15_000 })
const stillSamePage = await page.evaluate(() => window.__drill_no_reload === true)
if (!stillSamePage) fail('page reloaded during recovery')
ok('link restored → banner cleared, live dot back, same page instance (no refresh)')

// fresh data flowing again
const asOfLive = (await api('GET', '/api/state')).as_of
if (!(new Date(asOfLive) > new Date(asOfStale))) fail('state did not refresh after reconnect')
await page.screenshot({ path: OUT + 'drill-3-recovered.png' })
ok(`state refreshed after reconnect (as_of ${asOfLive})`)

await browser.close()
console.log('\nDegradation drill PASSED — screenshots in docs/img/')
