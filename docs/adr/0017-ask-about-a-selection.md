# ADR-0017: Asking about a selection: text picks blocks, a text-less area is read by vision and cites itself

Status: accepted · Date: 2026-12-05

## Context
The owner asked for a Pro feature: drag over part of a document (text, a page area, a slide, an image, a video frame),
press a floating "Ask about this", and get an answer focused on that part. Owner decisions: the selection comes
first but the rest of the document may support the answer; an area with no text goes to the vision model; one
region per question. Rules that apply: 1, 2, 3, 4, 6, 8.

## Decision
1. **Format-free capture in the viewer core.** `viewers/core/SelectionLayer.tsx` handles native text selection in
   every viewer and draws an area on surfaces a viewer names (`ViewerHandle.areaSurface`). The viewer maps the area
   into its own `SourceLocation` and names the picture to crop (`captureArea`): PDF (user space), image (normalised,
   rotation undone), PPTX (slide points), video (the frame on screen). Text formats need nothing.
2. **The text decides the blocks.** The client sends the selected text (or the text painted inside the area). The
   backend finds the blocks it covers among the top lexical candidates (normalised 24-character windows), owner-
   scoped. No coordinates are trusted for block choice. Selected blocks go first, marked `selected="true"`, and
   `<reader_selection>` gives the model the reader's text as data. The normal search, run on the question plus the
   selection, adds supporting blocks within what is left of the token budget.
3. **A text-less area is read by vision.** When the area covers under 40 characters of block text, its JPEG crop
   (made in the browser from the canvas, image or video it was drawn on, at most 1600 px and 2 MB) goes to the vision
   model. The reading becomes a transient block with `origin=vision` and `fixed_location` set to the area the reader
   drew, so its citation highlights that area and carries the AI-vision label. The picture is never stored.
4. **Pro only**, checked before streaming (`Limits.ask_selection`, 403 `pro_required`). The question keeps
   `{label, text, area}` in `messages.selection` (migration 0020) for the bubble; shared links don't show it.

## Consequences
- Every format gets text selection at once; a new format adds area capture only if it shows pictures.
- A drawn area is located by its text, not geometry: on a text PDF an area over a figure caption picks the
  caption's block. Geometry hit-testing of block rects was not needed for v1.
- The crop comes from the client, so a reader could send any JPEG; it only affects their own answer, is Pro-gated
  and rate-limited, and the reading is labelled as AI vision.
- Not verified: real browsers (no browser on the dev machine), a real vision model on a real crop.
