// End-to-end smoke of the PPTX flow against a running stack (api + worker + vite).
// Usage: BROWSER=/path/to/chromium node e2e/pptx-smoke.mjs <deck.pptx> [outDir]
// Opens the deck, turns slides with the paddles and keys, asks a question and clicks citation 1 (washed words on the
// cited slide, pin, filmstrip mark), asks about speaker notes (notes tab marked), checks grid and outline modes,
// light theme and a phone viewport. Saves screenshots. Asserts no page errors and that the page itself never scrolls.
import { chromium } from 'playwright-core'

const BASE = process.env.BASE_URL ?? 'http://localhost:5173'
const [deck, out = '.'] = process.argv.slice(2)
if (!deck) throw new Error('usage: node e2e/pptx-smoke.mjs <deck.pptx> [outDir]')
const shot = (page, name) => page.screenshot({ path: `${out}/${name}.png` })
const check = (ok, msg) => {
  if (!ok) throw new Error(msg)
  console.log(`ok: ${msg}`)
}

const browser = await chromium.launch({ executablePath: process.env.BROWSER, headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })
const errors = []
page.on('pageerror', (e) => errors.push(e.message))
const slideName = () => page.locator('[aria-roledescription=slide]').getAttribute('aria-label')

async function ask(question) {
  const composer = page.getByRole('textbox', { name: 'Ask about this document' })
  await composer.fill(question)
  await page.keyboard.press('Enter')
  const cite = page.getByRole('button', { name: /^Citation 1, / }).last()
  await cite.waitFor({ timeout: 120_000 })
  await page.waitForFunction(() => !document.querySelector('[aria-busy=true]'), null, { timeout: 120_000 })
  console.log(`citation: ${await cite.getAttribute('aria-label')}`)
  await cite.click()
}

await page.goto(`${BASE}/#/`)
await page.getByRole('heading', { level: 1 }).waitFor()
await page.locator('input[type=file]').setInputFiles(deck)
await page.getByRole('textbox', { name: 'Ask about this document' }).waitFor()
await page.waitForFunction(() => !document.querySelector('textarea')?.disabled, null, { timeout: 120_000 })
await page.locator('[aria-roledescription=slide]').waitFor({ timeout: 30_000 })
const rendered = await page.locator('.ad-slide-canvas').first().waitFor({ timeout: 15_000 }).then(() => true, () => false)
console.log(`render: ${rendered ? 'LibreOffice (canvas)' : 'fallback layout'}`)
await page.waitForTimeout(800)
await shot(page, 'pptx-01-open')

check((await slideName()).includes('1 of 8'), 'opens on slide 1 of 8')
check(await page.getByRole('button', { name: 'Previous slide' }).isDisabled(), '< disabled on the first slide')
await page.locator('.ad-stage').hover()
await page.getByRole('button', { name: 'Next slide' }).click()
check((await slideName()).startsWith('Slide 2: Fleet'), '> goes to slide 2')
await page.locator('[aria-label=Presentation]').focus()
await page.keyboard.press('ArrowRight')
check((await slideName()).startsWith('Slide 3:'), 'ArrowRight goes to slide 3')
await page.keyboard.press('ArrowLeft')
check((await slideName()).startsWith('Slide 2:'), 'ArrowLeft goes back')

await ask('How many seats does MV Gannet have?')
await page.waitForTimeout(500)
check((await slideName()).startsWith('Slide 2:'), 'citation opens slide 2')
const washes = page.locator('.ad-stage .ad-hl:not(.ad-pin)')
check((await washes.count()) >= 1, 'cited text washed on the slide')
check((await page.locator('.ad-stage .ad-pin').textContent()) === '1', 'pin shows 1')
if (rendered) check((await page.locator('.ad-stage .ad-hl[data-frame]').count()) === 0, 'word boxes, not a frame')
check((await page.locator('[data-slide="2"] .ad-strip-cite').count()) === 1, 'filmstrip marks slide 2')
await shot(page, 'pptx-02-cited')

await ask('Where do the fuel savings come from?')
await page.waitForTimeout(500)
const tab = page.getByRole('tab', { name: /Notes/ })
const notesCited = (await tab.getAttribute('aria-selected')) === 'true' && (await page.locator('.ad-mark-inline[data-kind=evidence]').count()) > 0
console.log(`notes citation: ${notesCited ? 'notes tab marked' : 'cited elsewhere (fake model picks by word overlap)'}`)
await shot(page, 'pptx-03-second')

await page.getByRole('radio', { name: 'Grid' }).click()
await page.locator('.ad-grid-deck').waitFor()
await page.waitForTimeout(800)
await shot(page, 'pptx-04-grid')
await page.getByRole('listitem', { name: /Passengers by route/ }).click()
check((await slideName()).startsWith('Slide 3:'), 'grid opens the picked slide')
await page.getByRole('radio', { name: 'Outline' }).click()
await page.locator('.ad-outline').waitFor()
await shot(page, 'pptx-05-outline')
await page.getByRole('radio', { name: 'Slides' }).click()
await page.keyboard.press('End')
await page.locator('[aria-label=Presentation]').focus()
await page.keyboard.press('Home')
await page.getByRole('button', { name: /Slide 7: Confidential/ }).click()
check(await page.getByText('Hidden in the slide show').isVisible(), 'hidden slide is labelled')
await page.waitForTimeout(600)
await shot(page, 'pptx-06-hidden')

const theme = page.getByRole('button', { name: /light/i }).first()
if (await theme.count()) {
  await theme.click()
  await page.waitForTimeout(600)
  await shot(page, 'pptx-07-light')
}

await page.setViewportSize({ width: 390, height: 844 })
const docTab = page.getByRole('tab', { name: 'Document' })
if (await docTab.count()) await docTab.click()
await page.waitForTimeout(800)
await shot(page, 'pptx-08-mobile')

const scrolled = await page.evaluate(() => document.scrollingElement.scrollTop)
check(scrolled === 0, 'page itself never scrolls')
check(errors.length === 0, `no page errors${errors.length ? ': ' + errors.join(' | ') : ''}`)
await browser.close()
