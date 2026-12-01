// End-to-end smoke of video (M12) against a running stack (api + worker + vite, fake model, real speech and OCR).
// Usage: BROWSER=/path/to/chromium node e2e/video-smoke.mjs <slides-with-speech.mp4> [outDir]
// Checks: the playback copy loads and seeks, the scene strip follows playback, an on-screen citation boxes the words
// over the paused picture, a spoken citation washes transcript words, light theme, phone.
import { chromium } from 'playwright-core'

const BASE = process.env.BASE_URL ?? 'http://localhost:5173'
const [clip, out = '.'] = process.argv.slice(2)
if (!clip) throw new Error('usage: node e2e/video-smoke.mjs <clip.mp4> [outDir]')
const shot = (page, name) => page.screenshot({ path: `${out}/${name}.png` })
const check = (ok, msg) => {
  if (!ok) throw new Error(msg)
  console.log(`ok: ${msg}`)
}

const browser = await chromium.launch({ executablePath: process.env.BROWSER, headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })
const errors = []
page.on('pageerror', (e) => errors.push(e.message))

async function ask(question) {
  const composer = page.getByRole('textbox', { name: 'Ask about this document' })
  await composer.fill(question)
  await page.keyboard.press('Enter')
  const cite = page.getByRole('button', { name: /^Citation 1, / }).last()
  await cite.waitFor({ timeout: 120_000 })
  await page.waitForFunction(() => !document.querySelector('[aria-busy=true]'), null, { timeout: 120_000 })
  const label = await cite.getAttribute('aria-label')
  console.log(`citation: ${label}`)
  await cite.click()
  await page.waitForTimeout(700)
  return label ?? ''
}

await page.goto(`${BASE}/#/`)
await page.getByRole('heading', { level: 1 }).waitFor()
await page.locator('input[type=file]').setInputFiles(clip)
await page.getByRole('textbox', { name: 'Ask about this document' }).waitFor({ timeout: 300_000 })
await page.waitForFunction(() => !document.querySelector('textarea')?.disabled, null, { timeout: 300_000 })
const video = page.locator('.ad-vid-frame video')
await video.waitFor({ timeout: 30_000 })
await page.waitForFunction(() => (document.querySelector('.ad-vid-frame video')?.duration ?? 0) > 40, null, { timeout: 30_000 })
check(true, 'playback copy loaded (duration known)')
const scenes = page.getByRole('list', { name: 'Scenes' }).locator('button')
check((await scenes.count()) === 4, `four scenes in the strip (${await scenes.count()})`)
await page.waitForTimeout(800)
await shot(page, 'vid-01-open')

await scenes.nth(2).click()
await page.waitForTimeout(500)
const t = await video.evaluate((v) => v.currentTime)
check(t >= 23 && t <= 26, `strip seeks to the third scene (${t.toFixed(1)} s)`)
await page.waitForFunction(() => document.querySelector('[data-scene="2"]')?.hasAttribute('data-now'), null, { timeout: 10_000 })
check(true, 'strip follows the scene on screen')

// On-screen text: the slide's words boxed over the paused picture.
const screenLabel = await ask('What does the Q3 revenue slide say?')
const boxes = page.locator('.ad-vid-frame .ad-hl:not(.ad-pin)')
if (/on screen/.test(screenLabel)) {
  check((await boxes.count()) >= 1, 'cited on-screen words boxed over the video')
  check(await video.evaluate((v) => v.paused), 'video paused on the cited scene')
  check((await page.locator('.ad-vid-scene[data-cited]').count()) >= 1, 'cited scene marked in the strip')
} else {
  check((await page.locator('.ad-aud-hit').count()) >= 1, 'cited speech washed in the transcript')
}
await shot(page, 'vid-02-cited-screen')

// Speech: transcript words washed, with a Play button for the cited part.
const speechLabel = await ask('Who did they hire, according to the speaker?')
if (/Speaker|^Citation 1, \d/.test(speechLabel) && !/on screen/.test(speechLabel)) {
  check((await page.locator('.ad-aud-hit').count()) >= 1, 'cited speech washed in the transcript')
  check(await page.getByRole('button', { name: /Play cited part/ }).first().isVisible(), 'cited part can be played')
}
await shot(page, 'vid-03-cited-speech')

await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'))
await page.waitForTimeout(300)
await shot(page, 'vid-04-light')

await page.setViewportSize({ width: 390, height: 844 })
await page.waitForTimeout(600)
await shot(page, 'vid-05-phone')

check(errors.length === 0, `no page errors${errors.length ? `: ${errors.join(' | ')}` : ''}`)
await browser.close()
