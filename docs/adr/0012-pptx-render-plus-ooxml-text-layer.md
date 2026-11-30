# ADR-0012: PPTX slides are rendered by LibreOffice, cited from our own OOXML reader, highlighted by matched glyph boxes

Status: accepted (M9) · Date: 2026-11-30

## Context
Brief §2 order: PPTX after XML; §5 location: slide + element + bbox; §4 (D18) asks to weigh conversion to PDF against
native rendering. Owner (2026-11-30): no compromise between fidelity and exact highlighting; index everything a deck
holds; a viewer with `<` / `>` slide buttons and everything a reader needs. Rules that apply: 1, 2, 3, 4, 5, 6.

## Decision
1. **Structure** (`formats/pptx/deck.py`, stdlib + `extraction/ooxml.py`): slides in deck order with hidden flag,
   sections, titles; shapes with absolute frames in points (group transforms and layout/master placeholder geometry
   applied); text paragraphs (runs, fields, line breaks); tables; charts (cached series values); SmartArt (data
   model text); picture alt text; speaker notes; comments (classic and modern); hyperlink targets.
2. **Render** (`formats/pptx/render.py`): `soffice --headless --convert-to pdf` with hidden slides exported, its own
   temp profile, a timeout (`PPTX_RENDER_TIMEOUT_S`) and binary path (`SOFFICE_PATH`). The PDF is a rendition
   (`slides.pdf`). Its page count must equal the slide count, else it is dropped. No LibreOffice, a timeout or a
   failure means no render: the document is still ready, and the viewer draws slides from OOXML geometry.
3. **Text layer** (`formats/pptx/align.py`): each shape's text is matched to the PDFium glyphs of its page (whitespace
   removed, NFKC on both sides, the occurrence with most glyphs inside the shape's frame wins, each glyph used once).
   Matched blocks get per-word boxes like PDF blocks; unmatched ones keep the shape frame.
4. **Coordinates**: slide points, origin top-left, y down (EMU / 12,700). The PDF's bottom-left user space is
   converted at extraction, so the viewer needs only a scale factor, for the render and the fallback alike.
5. **Location** `PptxLocation{kind:"pptx", slide, part: slide|notes|comment|chart, shape, shape_name, box, rects,
   char_start, char_end, cells, comment}`: labelled "slide 7", "slide 7 notes", "slide 4 chart".
6. **Blocks**: one per text shape (title placeholders are headings), table and chart blocks through
   `extraction/tabular` (chart: categories × series), one per SmartArt, picture alt text, notes, each comment.
   Section path: [section, slide title]. Repeated footers are kept once.
7. **Queries**: the shared table plan over slide tables and charts (`PptxPlan`, each query names its table), re-read
   from the original in the sandbox; no LibreOffice needed.
8. **Viewer** (`viewers/pptx/`): one slide at a time on pdf.js canvas with `<` / `>` buttons, keys and swipe; filmstrip;
   scrubber with citation marks; sections menu; Notes / Data / Comments / Outline panel; Grid and Outline modes;
   highlights from the location's rects; fallback slides from `deck.json` when there is no render.

## Consequences
- LibreOffice is a system dependency of the worker (container image gets heavier); local dev without it still works
  (fallback view). CJK rendering on macOS failed in the spike (D18); not verified on Linux yet.
- Rendering fidelity is LibreOffice's, not PowerPoint's: animations and transitions are not shown; some effects differ.
- Speaker notes and comments are cited as text in the panel, not on the slide.
