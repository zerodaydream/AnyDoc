# ADR-0013: Images and scanned pages are read by local OCR; pictures and unread ink by a labelled vision model

Status: accepted (M10) · Date: 2026-11-30

## Context
Brief §2 order: Images (OCR) after PPTX; §8 image viewer: zoom/pan/rotate, OCR overlay, normalised boxes; §3
low-confidence evidence visibly marked. Owner (2026-11-30): English; scanned PDF pages in this milestone; HEIC; a
vision model for pictures without text, clearly labelled; handwriting and signatures as Claude judges best. Evidence
D19. Rules that apply: 1, 2, 3, 4, 5, 6, 7.

## Decision
1. **Shared OCR** (`backend/ocr/`): RapidOCR PP-OCRv6 small on CPU. Detection, orientation check, our own
   per-line recognition with wide-line splitting, word boxes from the recogniser's CTC columns, reading order by
   horizontal-first XY-cut, paragraphs by gaps, headings by size. Stray ink found outside text boxes. Output boxes
   are pixels in the input image's frame. `blocks.page_blocks` turns a page into IR blocks given only a box→rect
   mapper and a location factory, so no format logic lives in `ocr/`.
2. **Image format** (`formats/image/`): magic-byte detection; pixel cap before decoding (100 MP); EXIF rotation;
   transparency flattened onto white; multi-page TIFF; renditions `page-N.webp` + `ocr.json`. The original is served
   as `application/octet-stream`. `ImageLocation{kind:"image", regions:[{page, rects}]}`, rects normalised 0..1.
3. **Scanned PDF pages** (`formats/pdf/ocr.py`): a page with no text layer, or under 20 characters and an image over
   30% of the page, is rendered (200 dpi, ≤3000 px) and OCR'd. Boxes go to user space through PDFium's
   `FPDF_DeviceToPage`, so blocks are ordinary PDF blocks: `locate_pdf` and the PDF viewer are unchanged.
4. **Vision step** (`backend/vision/`, one format-free pipeline step): extractors emit `VisionTask`s: an empty
   placeholder block whose id and location they own, plus a JPEG and nearby OCR text. The pipeline asks the vision
   model (`LLMProvider.see`, `VISION_MODEL`) for `{kind, text}` only, composes labelled content ("Signature (appears
   to read: …)", "Stamp: …", "Checkbox: …"), gives the reading one word box over its region, drops empty readings and
   renumbers ordinals. Capped at `VISION_MAX_CALLS`; model errors never fail a document (counted in `meta.vision`).
   Off with `VISION_ENABLED=false`; skipped when no model key is configured (the offline fake never writes content).
5. **Labelling**: vision blocks carry `format_metadata.origin = "vision"`. The answer prompt marks them
   `origin="ai_vision"` with a rule to say so and never treat a signature as proof of identity; the validator adds the
   `ai_vision` flag; the UI shows a dashed mark and pill outline with "read by AI vision".
6. **Sandbox budget**: handlers with `uses_ocr` (image, PDF) get `OCR_TIMEOUT_S` instead of `PARSE_TIMEOUT_S`.
7. **Viewer** (`viewers/image/`): stacked pages, percent-positioned evidence drawn in screen space (upright on turned
   pages), invisible selectable text layer, auto-upright, rotate, find, Text mode with low-confidence words marked.

## Consequences
- New dependencies: rapidocr, onnxruntime, pillow, pi-heif (+ opencv-headless and small transitive ones), ~100 MB
  installed. No system package needed.
- Page images and crops are sent to the vision provider; document text already goes there for answers.
- OCR costs ~5 s a page on CPU; long scanned PDFs take minutes. Progress is reported from inside the sandbox
  (`extraction/progress.py`) and shown per page ("Reading scanned page 7 of 40").
- A whole page goes to the vision model only when it holds under 80 recognised characters; text-only scans cost none.
- Pictures inside native-text PDFs, DOCX and PPTX are not described yet (only images and scanned pages).
