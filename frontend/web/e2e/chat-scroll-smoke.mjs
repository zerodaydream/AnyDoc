// End-to-end check of how the conversation scrolls when a new question is asked (against a running stack).
// Usage: BROWSER=/path/to/chromium node e2e/chat-scroll-smoke.mjs <document> [outDir]
// Asks two questions. After the second: it glides (several frames, monotonic) to the top of the conversation panel,
// the first question is above the fold, the page itself never scrolls, and scrolling up shows the first turn again.
import { chromium } from 'playwright-core'

const BASE = process.env.BASE_URL ?? 'http://localhost:5173'
const [file, out = '.'] = process.argv.slice(2)
if (!file) throw new Error('usage: node e2e/chat-scroll-smoke.mjs <document> [outDir]')
const browser = await chromium.launch({ executablePath: process.env.BROWSER, headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })
const errors = []
page.on('pageerror', (e) => errors.push(e.message))
await page.goto(`${BASE}/#/`)
await page.getByRole('heading', { level: 1 }).waitFor()
await page.locator('input[type=file]').setInputFiles(file)
const composer = page.getByRole('textbox', { name: 'Ask about this document' })
await composer.waitFor()
await page.waitForFunction(() => !document.querySelector('textarea')?.disabled, null, { timeout: 120_000 })

const ask = async (q) => {
  await composer.fill(q)
  await page.keyboard.press('Enter')
  await page.waitForFunction(() => !document.querySelector('[aria-busy=true]') && !document.querySelector('[aria-label="Stop answering"]'), null, { timeout: 120_000 })
  await page.waitForTimeout(800)
}
// Top of the n-th question bubble, relative to the conversation panel's top edge.
const questionTop = (n) =>
  page.evaluate((i) => {
    const panel = document.querySelector('[aria-label=Conversation] > div')
    const bubbles = [...panel.querySelectorAll('.justify-end > p')]
    const b = bubbles[i]
    return b ? Math.round(b.getBoundingClientRect().top - panel.getBoundingClientRect().top) : null
  }, n)

await ask(process.env.Q1 ?? 'What is the total Revenue for West?')
await page.screenshot({ path: `${out}/s1-first-answer.png` })

// Sample the panel's scrollTop on every frame while the second question is sent.
await page.evaluate(() => {
  const panel = document.querySelector('[aria-label=Conversation] > div')
  window.__scroll = []
  const tick = () => {
    window.__scroll.push(panel.scrollTop)
    if (window.__scroll.length < 90) requestAnimationFrame(tick)
  }
  requestAnimationFrame(tick)
})
await composer.fill(process.env.Q2 ?? 'Which invoice had the highest revenue?')
await page.keyboard.press('Enter')
await page.waitForTimeout(1600)
const samples = await page.evaluate(() => window.__scroll)
const moving = samples.filter((v, i) => i && v !== samples[i - 1])
const monotonic = samples.every((v, i) => !i || v >= samples[i - 1] - 1)
const top2 = await questionTop(1)
const top1 = await questionTop(0)
const first = await page.evaluate(() => {
  const panel = document.querySelector('[aria-label=Conversation] > div')
  const b = panel.querySelectorAll('.justify-end > p')[0]
  return Math.round(b.getBoundingClientRect().bottom - panel.getBoundingClientRect().top)
})
await page.screenshot({ path: `${out}/s2-second-question-at-top.png` })
console.log(`scroll frames moving: ${moving.length}, monotonic: ${monotonic}; question 2 top: ${top2}px; question 1 bottom: ${first}px`)
if (moving.length < 4) throw new Error('the new question should glide over several frames, not jump')
if (!monotonic) throw new Error('the glide went backwards')
if (top2 === null || Math.abs(top2 - 24) > 6) throw new Error(`question 2 should sit at the top of the panel (24px), got ${top2}`)
if (first > 0) throw new Error(`question 1 should be above the fold, its bottom is at ${first}px`)

await page.waitForFunction(() => !document.querySelector('[aria-label="Stop answering"]'), null, { timeout: 120_000 })
await page.waitForTimeout(2500) // the reveal finishes; the view must not drag the question away
const after = await questionTop(1)
if (Math.abs(after - 24) > 6) throw new Error(`question 2 moved after the answer finished: ${after}px`)

await page.mouse.move(700, 400)
await page.mouse.wheel(0, -3000)
await page.waitForTimeout(500)
if ((await questionTop(0)) < 0) throw new Error('scrolling up should bring the first question back')
await page.screenshot({ path: `${out}/s3-scrolled-up.png` })

const pageScroll = await page.evaluate(() => [window.scrollY, document.documentElement.scrollTop, document.body.scrollTop, document.getElementById('root').scrollTop])
if (pageScroll.some((v) => v !== 0)) throw new Error(`the page itself scrolled: ${pageScroll}`)
if (errors.length) throw new Error(`page errors: ${errors.join('; ')}`)
console.log(`OK: second question glided to the top (${top1}px -> ${top2}px for question 1 -> 2), first above the fold, scroll up restores it`)
await browser.close()
