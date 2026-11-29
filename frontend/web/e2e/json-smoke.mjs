// End-to-end smoke of the JSON flow against a running stack (api + worker + vite).
// Usage: BROWSER=/path/to/chromium node e2e/json-smoke.mjs <file.json> [outDir]
// Uploads the file, checks the tree (syntax label, a table array with its record count, line numbers) and the
// selected-value bar; asks a question that needs a computed total, clicks citation 1 and asserts the cited values are
// washed in the tree, pinned, in view. Then Raw view (evidence painted as text), find, light theme, zoom, mobile.
// Saves screenshots. Asserts no page errors and that the page itself never scrolls.
import { chromium } from 'playwright-core'

const BASE = process.env.BASE_URL ?? 'http://localhost:5173'
const [file, out = '.'] = process.argv.slice(2)
if (!file) throw new Error('usage: node e2e/json-smoke.mjs <file.json> [outDir]')
const question = process.env.QUESTION ?? 'What is the total stock of Tents?'
const shot = (page, name) => page.screenshot({ path: `${out}/${name}.png` })
const inView = (loc) =>
  loc.evaluate((el) => {
    const box = el.getBoundingClientRect()
    const view = el.closest('.ad-viewer').getBoundingClientRect()
    return box.top >= view.top && box.bottom <= view.bottom
  })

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
const tree = page.getByRole('tree', { name: 'JSON tree' })
await tree.waitFor({ timeout: 30_000 })
const syntax = await page.locator('.ad-json-syntax').textContent()
const tables = await page.locator('.ad-jt-size', { hasText: 'records' }).allTextContents()
console.log(`syntax: ${syntax}; table arrays: ${tables.join(' | ')}; rows rendered: ${await page.getByRole('treeitem').count()}`)
if (!tables.length) throw new Error('expected an array read as a table')
await shot(page, 'j1-opened')

const first = page.getByRole('treeitem').nth(1)
await first.click()
const bar = await page.getByLabel('Selected value').textContent()
console.log(`bar: ${bar}`)
if (!bar.startsWith('$.')) throw new Error('the bar should show the selected JSONPath')

await composer.fill(question)
await page.keyboard.press('Enter')
const firstCite = page.getByRole('button', { name: /^Citation 1, / }).first()
await firstCite.waitFor({ timeout: 120_000 })
await page.waitForFunction(() => !document.querySelector('[aria-busy=true]'), null, { timeout: 120_000 })
console.log(`citation: ${await firstCite.getAttribute('aria-label')}`)
await firstCite.click()
const hit = page.locator('.ad-jt-row[data-hit=evidence]').first()
await hit.waitFor({ timeout: 10_000 })
const washed = await page.locator('.ad-jt-row[data-hit=evidence]').count()
const pin = await page.locator('.ad-jt-row .ad-pin').first().textContent()
console.log(`washed rows: ${washed}; pin: ${pin}; first washed: ${(await hit.textContent()).slice(0, 60)}`)
if (!(await inView(page.locator('.ad-jt-row:has(.ad-pin)').first()))) throw new Error('pinned row should be in view')
await shot(page, 'j2-cited-tree')

await page.getByRole('radio', { name: 'Raw' }).click()
const mark = page.locator('mark[data-kinds~=evidence]').first()
await mark.waitFor({ timeout: 10_000 })
console.log(`raw marks: ${await page.locator('mark[data-kinds~=evidence]').count()}; first: ${await mark.textContent()}`)
await shot(page, 'j3-raw')
await page.getByRole('radio', { name: 'Tree' }).click()
await tree.waitFor()

const find = page.getByRole('textbox', { name: 'Find in document' })
await find.fill('Fernvale')
await find.press('Enter')
await page.locator('.ad-jt-row[data-find=current]').waitFor({ timeout: 5_000 })
await shot(page, 'j4-find')

await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'))
await shot(page, 'j5-light')
await page.getByRole('button', { name: 'Zoom in' }).click()
await page.getByRole('button', { name: 'Zoom in' }).click()
await shot(page, 'j6-zoomed')
await page.setViewportSize({ width: 390, height: 844 })
await shot(page, 'j7-mobile')

const scrolled = await page.evaluate(() => [document.scrollingElement.scrollTop, window.scrollY])
if (scrolled.some((v) => v !== 0)) throw new Error(`page scrolled: ${scrolled}`)
if (errors.length) throw new Error(`page errors: ${errors.join('; ')}`)
console.log('ok')
await browser.close()
