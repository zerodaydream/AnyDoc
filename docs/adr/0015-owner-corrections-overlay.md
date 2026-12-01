# ADR-0015: Owner corrections are an overlay on the extracted transcript, keyed by recogniser word indices

Status: accepted · Date: 2026-12-01

## Context
The recogniser can't know names, brands or jargon ("Parker Scarfs" heard as "Harker Scarves"). The owner asked to
correct such words. The transcript is the evidence behind answers and citations. Rules that apply: 1, 2, 5, 6, 8.

## Decision
1. **Corrections are kept apart from the extraction.** One `corrections` row per version (owner-scoped): edits
   `{start, end, text}` over the recogniser's word indices `[start, end)` and speaker names. The original upload and
   `transcript.json` are never rewritten, so the recogniser's words are always one click away ("Restore").
2. **Word indices never change.** An edit may replace several words with one phrase or one word with several; it
   keeps the time of the words it replaces, and block word spans carry `[.., word_start, word_end]`. Citations
   (`AudioRegion.word_start/end`), highlights and click-to-seek keep working on corrected text, and answers given
   earlier still point at the right moment.
3. **The format owns the rebuild** (`handler.correctable` names the rendition, `handler.correct` validates and
   builds blocks); `backend/corrections/` is format-free: revision check (a stale editor is refused, 409), merge
   (an edit replaces the edits it covers; a partial overlap is refused), then blocks + chunks swapped in **one
   transaction**, reusing the embedding of every unchanged chunk. Edits stay inside one paragraph; an empty edit
   removes words; an edit equal to the recogniser's text is dropped.
4. **Visible, never silent.** Corrected words are marked in the viewer with the recogniser's text on hover; the
   document carries `corrected_at`, and answers given before it say their quotes show the earlier wording.
   Corrected words count as sure (confidence 1). The audit log records counts, never content.

## Consequences
- Search, answers and citations use corrected text at once; nothing is re-transcribed.
- A future re-transcription of the same version would invalidate word indices; none exists (a ready version is never
  re-ingested). A new upload is a new version without corrections.
- Moving a turn to another speaker and a recogniser vocabulary (hotwords) are not in this step.
- OCR text could reuse the same service with its own `correct`.
