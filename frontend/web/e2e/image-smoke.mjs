// End-to-end smoke of images and scanned PDFs (M10) against a running stack (api + worker + vite, fake model).
// Usage: BROWSER=/path/to/chromium node e2e/image-smoke.mjs <receipt.png> <sideways.jpg> <scan.pdf> [outDir]
// Receipt: OCR text cited and washed, the signature cited as an AI reading (dashed mark, labelled pill), Text mode,
// find, rotate. Sideways photo: shown upright. Scanned PDF: OCR'd and cited in the PDF viewer. Light theme, phone.
import { chromium } from 'playwright-core'

const BASE = process.env.BASE_URL ?? 'http://localhost:5173'
const [receipt, sideways, scan, out = '.'] = process.argv.slice(2)
if (!scan) throw new Error('usage: node e2e/image-smoke.mjs <receipt.png> <sideways.jpg> <scan.pdf> [outDir]')
const shot = (page, name) => page.screenshot({ path: `${out}/${name}.png` })
const check = (ok, msg) => {
  if (!ok) throw new Error(msg)
  console.log(`ok: ${msg}`)
}

const browser = await chromium.launch({ executablePath: process.env.BROWSER, headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })
const errors = []
page.on('pageerror', (e) => errors.push(e.message))

async function open(file) {
  await page.goto(`${BASE}/#/`)
  await page.getByRole('heading', { level: 1 }).waitFor()
  await page.locator('input[type=file]').setInputFiles(file)
  await page.getByRole('textbox', { name: 'Ask about this document' }).waitFor()
  await page.waitForFunction(() => !document.querySelector('textarea')?.disabled, null, { timeout: 180_000 })
}

async function ask(question, name = /^Citation 1, /) {
  const composer = page.getByRole('textbox', { name: 'Ask about this document' })
  await composer.fill(question)
  await page.keyboard.press('Enter')
  const cite = page.getByRole('button', { name }).last()
  await cite.waitFor({ timeout: 120_000 })
  await page.waitForFunction(() => !document.querySelector('[aria-busy=true]'), null, { timeout: 120_000 })
  console.log(`citation: ${await cite.getAttribute('aria-label')}`)
  await cite.click()
  await page.waitForTimeout(500)
  return cite
}

// Receipt: printed text
await open(receipt)
await page.locator('.ad-img-sheet img').first().waitFor({ timeout: 30_000 })
await page.waitForTimeout(600)
await shot(page, 'img-01-open')
await ask('How much is the rent for December?')
const wash = page.locator('.ad-img-marks .ad-hl:not(.ad-pin)')
check((await wash.count()) >= 1, 'cited OCR words washed on the image')
check((await wash.first().getAttribute('data-ai')) === 'false', 'printed text is not marked as an AI reading')
check(await page.locator('.ad-img-marks .ad-pin').isVisible(), 'margin pin shown')
await shot(page, 'img-02-cited')

// Receipt: the signature, read by (fake) vision
const ai = await ask('Was it approved by the board?', /read by AI vision$/)
check((await ai.getAttribute('title')) === 'Read by AI from a picture: check the original', 'AI pill explains itself')
check((await page.locator('.ad-img-marks .ad-hl[data-ai=true]').count()) >= 1, 'signature region marked dashed')
await shot(page, 'img-03-ai-reading')

// Text mode, find, rotate
await page.getByRole('radio', { name: 'Text' }).click()
await page.locator('.ad-img-reading').waitFor()
check(await page.getByText('Kittiwake Lettings', { exact: true }).first().isVisible(), 'Text mode lists what OCR read')
await shot(page, 'img-04-text-mode')
await page.getByRole('radio', { name: 'Image' }).click()
await page.locator('.ad-img-sheet img').first().waitFor()
await page.getByRole('textbox', { name: 'Find in document' }).fill('0042-7781')
await page.keyboard.press('Enter')
check(await page.locator('.ad-find').isVisible(), 'find outlines the match')
await page.locator('.ad-img-page').first().hover()
await page.getByRole('button', { name: 'Rotate image' }).click()
check((await page.locator('.ad-img-sheet').first().getAttribute('style')).includes('rotate(90deg)'), 'rotate turns the image')
await shot(page, 'img-05-find-rotate')

// Sideways photo: shown upright
await open(sideways)
await page.locator('.ad-img-sheet img').first().waitFor({ timeout: 30_000 })
await page.waitForTimeout(600)
check((await page.locator('.ad-img-sheet').first().getAttribute('style')).includes('rotate(90deg)'), 'sideways photo turned upright')
await ask('What is the invoice number?')
await shot(page, 'img-06-sideways-upright')

// Scanned PDF: OCR'd, cited in the PDF viewer
await open(scan)
await page.locator('.pdfViewer .page').first().waitFor({ timeout: 30_000 })
await ask('Who holds the deposit?')
check((await page.locator('.pdfViewer .ad-hl:not(.ad-pin)').count()) >= 1, 'scanned PDF words washed in the PDF viewer')
await shot(page, 'img-07-scanned-pdf')

// Light theme + phone
await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'))
await open(receipt)
await page.locator('.ad-img-sheet img').first().waitFor({ timeout: 30_000 })
await ask('How much is the rent for December?')
await shot(page, 'img-08-light')
await page.setViewportSize({ width: 390, height: 844 })
await page.waitForTimeout(500)
await shot(page, 'img-09-phone')

check(errors.length === 0, `no page errors${errors.length ? `: ${errors.join(' | ')}` : ''}`)
check(await page.evaluate(() => document.scrollingElement.scrollTop === 0), 'the page itself never scrolls')
await browser.close()
