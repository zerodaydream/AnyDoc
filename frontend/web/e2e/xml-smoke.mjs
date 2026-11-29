// End-to-end smoke of the XML flow against a running stack (api + worker + vite).
// Usage: BROWSER=/path/to/chromium node e2e/xml-smoke.mjs <data.xml> <prose.xml> [outDir]
// Data file: opens in Tree; checks inline attributes, a record group with its count and the bar; asks for a computed
// total, clicks citation 1 and asserts washed + pinned + in view; Raw keeps the evidence; find opens a record.
// Prose file: opens in Reading; asks a question, clicks citation 1, asserts the paragraph is washed; light theme,
// zoom, mobile. Saves screenshots. Asserts no page errors and that the page itself never scrolls.
import { chromium } from 'playwright-core'

const BASE = process.env.BASE_URL ?? 'http://localhost:5173'
const [data, prose, out = '.'] = process.argv.slice(2)
if (!data || !prose) throw new Error('usage: node e2e/xml-smoke.mjs <data.xml> <prose.xml> [outDir]')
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

async function open(file) {
  await page.goto(`${BASE}/#/`)
  await page.getByRole('heading', { level: 1 }).waitFor()
  await page.locator('input[type=file]').setInputFiles(file)
  await page.getByRole('textbox', { name: 'Ask about this document' }).waitFor()
  await page.waitForFunction(() => !document.querySelector('textarea')?.disabled, null, { timeout: 120_000 })
}

async function ask(question) {
  const composer = page.getByRole('textbox', { name: 'Ask about this document' })
  await composer.fill(question)
  await page.keyboard.press('Enter')
  const cite = page.getByRole('button', { name: /^Citation 1, / }).first()
  await cite.waitFor({ timeout: 120_000 })
  await page.waitForFunction(() => !document.querySelector('[aria-busy=true]'), null, { timeout: 120_000 })
  console.log(`citation: ${await cite.getAttribute('aria-label')}`)
  await cite.click()
}

// --- data file: Tree ---
await open(data)
const tree = page.getByRole('tree', { name: 'XML tree' })
await tree.waitFor({ timeout: 30_000 })
const groups = await page.locator('.ad-jt-size', { hasText: 'records' }).allTextContents()
console.log(`record groups: ${groups.join(' | ')}; rows rendered: ${await page.getByRole('treeitem').count()}`)
if (!groups.length) throw new Error('expected repeated records read as a table')
const attr = page.locator('.ad-xt-attr').first()
await attr.click()
const bar = await page.getByLabel('Selected node').textContent()
console.log(`bar: ${bar}`)
if (!bar.includes('/@')) throw new Error('the bar should show the selected attribute path')
await shot(page, 'x1-tree')

await ask(process.env.QUESTION ?? 'What is the total stock of Herbs?')
const hit = page.locator('.ad-jt-row[data-hit=evidence]').first()
await hit.waitFor({ timeout: 10_000 })
console.log(`washed rows: ${await page.locator('.ad-jt-row[data-hit=evidence]').count()}; pin: ${await page.locator('.ad-jt-row .ad-pin').first().textContent()}`)
if (!(await inView(page.locator('.ad-jt-row:has(.ad-pin)').first()))) throw new Error('pinned row should be in view')
await shot(page, 'x2-cited-tree')

await page.getByRole('radio', { name: 'Raw' }).click()
const mark = page.locator('mark[data-kinds~=evidence]').first()
await mark.waitFor({ timeout: 10_000 })
console.log(`raw marks: ${await page.locator('mark[data-kinds~=evidence]').count()}; first: ${(await mark.textContent()).slice(0, 60)}`)
await shot(page, 'x3-raw')
await page.getByRole('radio', { name: 'Tree' }).click()
await tree.waitFor()
const find = page.getByRole('textbox', { name: 'Find in document' })
await find.fill('Brackenmoor')
await find.press('Enter')
await page.locator('.ad-jt-row[data-find=current]').waitFor({ timeout: 5_000 })
await shot(page, 'x4-find')

// --- prose file: Reading ---
await open(prose)
const reading = page.getByLabel('XML reading view')
await reading.waitFor({ timeout: 30_000 })
console.log(`reading blocks: ${await page.locator('.ad-xr-block').count()}; headings: ${await reading.getByRole('heading').count()}`)
await shot(page, 'x5-reading')
await ask(process.env.PROSE_QUESTION ?? 'Which crops are good to start saving seed with?')
const para = page.locator('.ad-xr-block.ad-md-hit').first()
await para.waitFor({ timeout: 10_000 })
console.log(`washed paragraph: ${(await para.textContent()).slice(0, 70)}`)
if (!(await inView(para))) throw new Error('cited paragraph should be in view')
await shot(page, 'x6-cited-reading')

await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'))
await shot(page, 'x7-light')
await page.getByRole('button', { name: 'Zoom in' }).click()
await page.getByRole('button', { name: 'Zoom in' }).click()
await shot(page, 'x8-zoomed')
await page.setViewportSize({ width: 390, height: 844 })
await shot(page, 'x9-mobile')

const scrolled = await page.evaluate(() => [document.scrollingElement.scrollTop, window.scrollY])
if (scrolled.some((v) => v !== 0)) throw new Error(`page scrolled: ${scrolled}`)
if (errors.length) throw new Error(`page errors: ${errors.join('; ')}`)
console.log('ok')
await browser.close()
