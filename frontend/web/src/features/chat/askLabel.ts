/** What to call the file in the composer, by its detected format: "Ask about your video". */
const NOUN: Record<string, string> = {
  pdf: 'pdf',
  text: 'text file',
  markdown: 'markdown',
  docx: 'document',
  csv: 'csv',
  xlsx: 'spreadsheet',
  json: 'json',
  jsonl: 'json',
  xml: 'xml',
  pptx: 'slides',
  image: 'image',
  audio: 'recording',
  video: 'video',
}

export const fileNoun = (format: string | null | undefined) => (format && NOUN[format]) || 'document'

export const askPlaceholder = (format: string | null | undefined, ready: boolean) =>
  ready ? `Ask about your ${fileNoun(format)}` : `Available once your ${fileNoun(format)} is ready`
