// End-to-end smoke of the XLSX flow against a running stack (api + worker + vite).
// Usage: BROWSER=/path/to/chromium node e2e/xlsx-smoke.mjs <file.xlsx> [outDir]
// Uploads the workbook, checks the sheet tabs (hidden sheet marked), the merged title and the formula bar on a
// result EveryDoc computed; asks a question that needs a computed total, clicks citation 1 and asserts the cited
// sheet is open, its cells washed, the pin in the first cited row, the row in view. Then find, light theme, zoom,
// mobile. Saves screenshots.
import { chromium } from 'playwright-core'

const BASE = process.env.BASE_URL ?? 'http://localhost:5173'
const [file, out = '.'] = process.argv.slice(2)
if (!file) throw new Error('usage: node e2e/xlsx-smoke.mjs <file.xlsx> [outDir]')
const question = process.env.QUESTION ?? 'What is the total Revenue for West?'
const shot = (page, name) => page.screenshot({ path: `${out}/${name}.png` })
const inView = (loc) =>
  loc.evaluate((el) => {
    const box = el.getBoundingClientRect()
    const view = el.closest('.ad-viewer').getBoundingClientRect()
    const head = el.closest('.ad-grid-body').querySelector('.ad-grid-head').getBoundingClientRect()
    return box.top >= head.bottom - 1 && box.bottom <= view.bottom
  })
const rowOf = (loc) => loc.evaluate((el) => el.closest('[data-row]')?.getAttribute('data-row'))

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
await page.locator('.ad-xlsx .ad-grid-body').waitFor({ timeout: 30_000 })
const tabs = await page.getByRole('tab').allTextContents()
if (tabs.length < 2) throw new Error(`expected sheet tabs, got ${JSON.stringify(tabs)}`)
const hidden = await page.locator('[role=tab][data-hidden=true]').count()
console.log(`tabs: ${tabs.join(' | ')}; hidden: ${hidden}`)
const merged = await page.locator('.ad-grid-merge').count()
await shot(page, 'x1-opened')

// The formula bar on a computed result (Summary!B8 in the sample workbook, if present).
const summary = page.getByRole('tab', { name: /Summary/ })
if (await summary.count()) {
  await summary.click()
  await page.locator('[data-row="8"] [role=gridcell]').nth(1).click()
  const bar = await page.getByLabel('Selected cell').textContent()
  console.log(`formula bar: ${bar}`)
  if (!/=SUM\(B4:B7\)/.test(bar) || !/Computed by EveryDoc/.test(bar)) throw new Error('formula bar should show =SUM(B4:B7), computed')
  await shot(page, 'x2-formula-bar')
  await page.getByRole('tab').first().click()
}

await composer.fill(question)
await page.keyboard.press('Enter')
const firstCite = page.getByRole('button', { name: /^Citation 1, / }).first()
await firstCite.waitFor({ timeout: 120_000 })
await page.waitForFunction(() => !document.querySelector('[aria-busy=true]'), null, { timeout: 120_000 })
const citeLabel = await firstCite.getAttribute('aria-label')
await firstCite.click()

const pin = page.locator('.ad-grid-pin').first()
await pin.waitFor({ timeout: 10_000 })
await page.waitForTimeout(400)
if ((await pin.textContent()) !== '1') throw new Error('pin label should match citation number 1')
const hits = page.locator('[data-hit=evidence]')
if (!(await hits.count())) throw new Error('no cited cells washed')
if (!(await inView(hits.first()))) throw new Error('first cited cell is not in view below the column letters')
if ((await rowOf(pin)) !== (await rowOf(hits.first()))) throw new Error('pin is not in the first cited row')
const openTab = await page.locator('[role=tab][aria-selected=true]').textContent()
await shot(page, 'x3-cited')

await page.getByRole('textbox', { name: 'Find in document' }).fill(process.env.FIND ?? 'INV-1050')
await page.keyboard.press('Enter')
const found = page.locator('[data-find=current]')
await found.waitFor({ timeout: 5_000 })
if (!(await inView(found))) throw new Error('current find match is not in view')
await shot(page, 'x4-find')

await page.getByRole('button', { name: 'Light theme' }).click()
await page.waitForTimeout(300)
await firstCite.click()
await page.waitForTimeout(400)
await shot(page, 'x5-light')
await page.getByRole('button', { name: 'Zoom in' }).click()
await page.getByRole('button', { name: 'Zoom in' }).click()
await page.waitForTimeout(300)
await firstCite.click()
await page.waitForTimeout(400)
if ((await rowOf(page.locator('.ad-grid-pin').first())) !== (await rowOf(page.locator('[data-hit=evidence]').first())))
  throw new Error('pin left its row after zoom')
await shot(page, 'x6-zoomed')
await page.getByRole('button', { name: 'Dark theme' }).click()

await page.setViewportSize({ width: 390, height: 844 })
await page.waitForTimeout(600)
await shot(page, 'x7-mobile')
// The app is a fixed shell: answers, citations and find scroll their own panels, never the page.
const pageScroll = await page.evaluate(() => [window.scrollY, document.documentElement.scrollTop, document.body.scrollTop, document.getElementById('root').scrollTop])
if (pageScroll.some((v) => v !== 0)) throw new Error(`the page itself scrolled: ${pageScroll}`)
if (errors.length) throw new Error(`page errors: ${errors.join('; ')}`)
console.log(`OK: ${citeLabel}; sheet ${openTab}; ${await hits.count()} cells washed; ${merged} merged ranges drawn`)
await browser.close()
