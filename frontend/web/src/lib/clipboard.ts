/** Copies text that is still being fetched. Safari only allows clipboard writes inside the click itself, so a pending
 * ClipboardItem is handed over at once where supported; elsewhere the text is written once it arrives. */
export async function copyWhenReady(text: Promise<string>): Promise<void> {
  if (typeof ClipboardItem !== 'undefined' && navigator.clipboard?.write && /^((?!chrome|android).)*safari/i.test(navigator.userAgent)) {
    const blob = text.then((t) => new Blob([t], { type: 'text/plain' }))
    await navigator.clipboard.write([new ClipboardItem({ 'text/plain': blob })])
    return
  }
  const t = await text
  await navigator.clipboard.writeText(t)
}
