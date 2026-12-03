# EveryDoc design system

Brief from the owner: **a Claude-style UI, dark mode first.** That pins the visual direction (warm charcoal surfaces, warm off-white text, clay accent, serif reading voice). Light theme ships too (brief §3). EveryDoc keeps its own name and wordmark; it does not use Anthropic logos, the Claude spark mark or the word "Claude" anywhere in the product.

**Theme behaviour (owner decision):** the app always opens dark, whatever the OS setting. A toggle in the header switches to light; the choice is remembered per browser. No "follow system" mode.

## Subject, audience, job
- **Subject:** reading a document and checking answers against it.
- **Audience:** people who verify — analysts, researchers, lawyers, students.
- **Primary job of the screen:** make the jump from a claim to its evidence instant and unmistakable.

## Color tokens

Dark (default):

| Token | Hex | Use |
|---|---|---|
| `--bg` | `#262624` | App background, chat column |
| `--surface` | `#30302E` | Composer, popovers, viewer chrome |
| `--sunken` | `#1F1E1D` | Viewer canvas behind pages, sidebar |
| `--line` | `#3E3E38` | Hairline borders, divider |
| `--text` | `#F5F4EE` | Primary text |
| `--text-muted` | `#B7B5A9` | Secondary text, metadata |
| `--accent` | `#D97757` | Clay: citations, focus ring, primary action |
| `--accent-strong` | `#E08A6D` | Hover / active on dark |
| `--evidence` | `rgba(217,119,87,0.22)` | Highlight wash in the viewer |
| `--warn` | `#D4A54A` | Low-confidence (OCR/ASR) evidence |
| `--danger` | `#E06C5B` | Errors |
| `--success` | `#2F8A4C` (light `#2B7A45`) | Success toasts (white text on it) |

Light:

| Token | Hex |
|---|---|
| `--bg` | `#FAF9F5` |
| `--surface` | `#F0EEE6` |
| `--sunken` | `#E8E6DC` |
| `--line` | `#DAD7CC` |
| `--text` | `#1F1E1D` |
| `--text-muted` | `#5E5D59` |
| `--accent` | `#AD5434` (darker clay: 4.87:1 with light text, checked by the token contrast test) |
| `--evidence` | `rgba(173,84,52,0.18)` |

All text/background pairs are checked to WCAG AA in M1 with an automated contrast test.

## Type
- **Reading voice — Source Serif 4** (variable, OFL). Assistant answers and document titles. 17/28 px in chat, max 68 ch.
- **Interface — Hanken Grotesk** (variable, OFL). Buttons, inputs, user messages, viewer chrome. 14/20 base.
- **Code — JetBrains Mono** (OFL). Only inside code blocks; never for labels or metadata.
- Self-hosted through `@fontsource-variable/*` packages; no runtime font CDN (privacy, offline).
- Scale (1.2 ratio): 12 · 14 · 17 · 20 · 24 · 29. Sentence case everywhere. No all-caps labels.
- **Fluid UI scale (2026-12-04, owner: text too small at 1207 px wide).** Sizes above are at a 16 px root. App text
  and spacing are rem (`text-[0.8125rem]`, not `text-[13px]`); the root is `clamp(1rem, 0.875rem + 0.45vw, 1.3125rem)`:
  16 px on phones, ~19.4 px at 1200 px, 21 px from ~1550 px. The logo scales too (`Logo.tsx` draws its px sizes in
  rem); sidebar wordmark 32. Text-like viewers (text, Markdown, JSON, XML, audio/video transcript) draw 100% zoom at
  the UI scale (`useUiScale`); fit-to-width viewers (PDF, Word, slides, sheets, images) already fill the pane.
  Icons are still px.

## Layout (revised 2026-11-25: owner asked for session history and a less bland UI)

```
┌─────────────┬───────────────────────────────┬─┬────────────────────────────────────┐
│ ▢ EveryDoc  ⟨ │ Which optimizer was used…     │ │ ☰ Sections  [7] of 15  ⌕ Find − 84% + ⤢│
│ ⊕ New conv. │───────────────────────────────│ │────────────────────────────────────│
│             │            ╭───────────────╮  │ │   5.3 Optimizer                    │
│ Today       │            │ user question │  │ │ ┌1┐ ▌We used the Adam optimizer… ◀ wash
│ ▌Which opt… │            ╰───────────────╯  │ │   rate over the course of training │
│  attention  │ The Adam optimizer was used 1 │ │                                    │
│ How many…   │ ┃1 “We used the Adam…”  Page 7 │ │                                    │
│  attention  │ ╭───────────────────────────╮ │ │                                    │
│ ☀ Light     │ │ Ask about this document  ↑│ │ │                                    │
└─────────────┴───────────────────────────────┴─┴────────────────────────────────────┘
 sidebar 264px     conversation ~42% (≥360px)        document ~58% (≥360px, collapsible)
```

- **Sidebar** (`--sunken`): wordmark, New conversation, conversations grouped Today / Yesterday / Previous 7 days /
  Previous 30 days / Older; each row = title (first question) + document name. Rename (double-click or pencil),
  delete (two-step confirm). Collapses to zero width (Ctrl/Cmd+B); a drawer on narrow screens. A conversation
  appears in the list once it has a first question.
- **Home** (no conversation open): serif headline, drop zone, and "Click to converse with your old document uploads" recent documents.
- **Conversation**: header with the conversation title; user turns are right-aligned bubbles; answers are serif
  prose with numbered clay pills; sources below as quote blocks (clay rule, italic serif quote, page). Before the
  first word (and while no thoughts arrive): plain status lines that step through every answer's stages every
  2.4 s and rest on the last ("Reading through your document…" … "Putting the answer together…"). No counts or
  internals (`features/chat/waitLines.ts`).
- **Empty conversation**: document chip, "What would you like to know?", and "Or start with a section" — the
  document's real headings with page numbers (from `/outline`), so starters are grounded, never invented.
- **Viewer**: Sections menu, typed page jump, evidence-location stepper (multi-region), find, zoom.
- Mobile (< 900px): top bar with menu + wordmark, Conversation / Document tabs.

## Text viewer (M3, TXT and Markdown)
- The source itself on a sheet (same hairline edge as PDF pages), with muted line numbers in a gutter. Nothing is
  reflowed or rendered: a citation is a character range, and the reader sees exactly what was quoted.
- **Plain text uses JetBrains Mono** (a deliberate exception to "mono only in code"): TXT files rely on
  fixed-width alignment. Ligatures are off so `=>` stays two characters.
- **Markdown uses the serif reading voice**; heading lines are larger and semibold, code fences, tables and front
  matter switch to mono on a `--surface` band, block quotes get a muted rule. Markers (`#`, `-`, `>`) stay visible.
- Evidence: `--evidence` wash with a 1 px clay underline per marked run; the margin note (numbered clay tab)
  replaces the line number of the first cited line. Find matches use the warn wash; the current one is outlined.
- Citations everywhere say where in the format's own words: "Page 7", "Lines 12–14".
- **Markdown Preview** (default; toggle "Preview | Markdown" at the toolbar's right, remembered per browser):
  rendered in the serif reading voice on the same sheet, max 860 px; h2 with a hairline rule; inline code as
  bordered `--surface` chips; code blocks mono, no wrap; tables in the interface face. Front matter folds into
  "Front matter · N lines". Images show as dashed alt-text chips (never loaded). Cited block: light evidence wash
  with a clay rule in the margin; the exact quote gets the full `--evidence` wash; pin in the left margin.

## Word viewer (M4, DOCX)
- docx-preview pages sit on the sunken canvas with a hairline edge and no shadow, like PDF pages. The page keeps
  the document's own colours, so it stays paper-white in both themes. Opens fitted to the panel width (max 125%),
  re-fits on resize until the reader zooms by hand.
- Cited paragraph: the Markdown preview's wash + clay bar, swiped in; the exact quote gets the full `--evidence`
  wash (CSS Highlight API); the numbered pin sits in the page margin beside the first cited paragraph. A quote
  across table cells washes each cell's paragraph. Find paints all matches and the current one.

## CSV viewer (M5)
- The table as a sheet on the sunken canvas: hairline cells, a sticky header row on `--surface` (weight 600) and a
  sticky row-number gutter. Interface face with tabular figures; number columns right-aligned. Files without a header
  show muted "Column A…" names. Row numbers are the file's records, so they match citation labels ("row 12, Total").
- Evidence: cited cells get the `--evidence` wash with a 2 px clay underline (240 ms fade, none with reduced motion);
  the numbered pin replaces the row number of the first cited row. A computed answer washes every cell it read;
  the toolbar stepper walks those regions. Find washes matches in warn; the current one is outlined.
- Only rows and columns in view are in the DOM (`role=grid` with row/column indexes for screen readers).

## Spreadsheet viewer (M6, XLSX)
- Same sheet as CSV (shared `viewers/grid`), with Excel's landmarks kept quiet: column letters (muted, centred) pinned
  on top, the spreadsheet's own row numbers in the gutter, the table's header row in weight 600, merged ranges drawn
  as one cell, number and date cells right-aligned, errors in `--danger`.
- A 32 px formula bar on `--surface` above the grid: cell reference, an fx glyph, the formula (mono, 12 px) or value,
  and a pill when the result is EveryDoc's — "Computed by EveryDoc" (evidence wash) or "Not computed" (warn wash, reason
  on hover). In the grid the same facts are a 7 px corner triangle: clay = computed, warn = not computed.
- Hidden rows and columns stay visible with a faint diagonal hatch and muted text ("Hidden in Excel" on hover).
- Sheet tabs along the bottom on `--surface`: the open sheet has a 2 px clay top rule, weight 600 and the page
  background; hidden sheets are italic with an eye-off glyph; a clay dot marks sheets holding evidence.
- Citations open their sheet; wash, pin and stepper behave as in CSV. Find searches every sheet (current sheet first).

## XML viewer (M8)
- Three views in the toolbar toggle: **Tree**, **Reading**, **Raw**. Prose-heavy files (prose share ≥ 0.5) open in
  Reading; data files open in Tree; only a chosen Raw is remembered.
- Tree = the JSON tree's rows and bar. A row reads like the tag: muted `<` `>`, the name in medium weight, attributes as
  chips (`name` muted, `"value"` in `--accent-strong`), then the text in the interface face. Repeated records carry
  the table pill ("48 records"). Clicking a chip selects the attribute; the bar shows its XPath.
- Reading = the Markdown page (serif 16/1.7, 860 px). Headings from title/head elements, paragraphs with inline
  emphasis/strong/code/link, short fields as a muted mono label + value. Cited paragraphs get the Markdown wash and a
  pin in the left margin.
- Toolbar: the view toggle never shrinks, and the Find box gives up width first. Below `sm`, the zoom percentage and
  fit-width are hidden so three modes fit at 390 px.

## File icons (2026-11-30, owner-approved original artwork)
- `components/FileIcon.tsx`: a page with a rounded folded corner, a sketch of the format's content (text lines for
  PDF/TXT/DOCX, a heading bar for MD, a grid for CSV/XLSX, braces for JSON, a tag for XML, a slide for PPTX), and the
  extension on the format's colour: PDF red, TXT grey, MD slate, DOC blue, CSV/XLS green, JSON amber, XML violet,
  PPT orange. Page fill/line follow the theme (`--icon-page`, `--icon-line`); badge colours are the same in both.
- Picked by the backend's validated format (sessions carry `document_format`), else the file name's extension.
  Decorative beside a written name; labelled when it stands alone.
- Placed: sidebar conversation rows (26 px), conversation header (22 px, with the document name under the title),
  home recent documents (26 px), the empty conversation's document chip (18 px), the composer's document line
  (16 px), the processing screen (48 px), and the sidebar hover card.
- Sidebar hover card: every conversation shows its full title and its document (icon + full name) on hover, not only
  cut-off titles (owner report: short titles showed no popup).
- Untitled UI's icons were not used: their licence forbids exposing assets in browser-accessible code.

## Slide viewer (M9, PPTX)
- One slide at a time on the sunken canvas. The slide is paper (white in both themes, hairline edge), letterboxed to
  fit. The render is LibreOffice's (pdf.js canvas); without one, slides are laid out from the file's text (frames,
  bullets, tables, simple column charts, dashed alt-text chips) and the caption says "Simplified layout".
- **The bold element: `<` / `>` paddles**, full-height 44 px rails on the slide's edges. Quiet (35%) until the stage is
  hovered or a paddle is focused; hidden at the first / last slide; always visible on touch screens. Keys: ← → PageUp
  PageDown Space Home End. Touch: a mostly horizontal swipe past 48 px. The new slide slides in 28 px from the side it
  came from (220 ms; none with reduced motion).
- Filmstrip (152 px, hidden below `md`): section names as dividers, numbered thumbnails, the current one ringed in
  clay, hidden slides dimmed with an eye-off glyph, cited slides with the citation's number in a clay tab.
- Caption row under the slide: number + title, tags ("Hidden in the slide show", "Simplified layout", "Some text may
  look different" in warn), panel toggle, full screen (black surround, `<` `>` still work).
- Scrubber: one segment per slide, filled in clay up to the current one, hidden slides hatched, a clay dot above
  every cited slide; hover shows the slide's name, click or drag jumps.
- Panel (remembered open/closed): **Notes** in the serif reading voice, **Data** (each table and the data behind each
  chart, cited cells washed), **Comments** (author, date, text). A clay dot on a tab that holds evidence.
- Evidence: cited words washed with the shared mark; a shape without word boxes gets an outlined frame; the pin sits
  above the cited words (beside them it would cover neighbouring text on dense slides). Notes and comments get the
  inline wash with a clay underline. Find outlines the matching shape in warn and washes matches in the panel.
- Modes in the toolbar toggle: **Slides**, **Grid** (all slides, cited ones marked), **Outline** (every slide's text,
  tables and notes on the Markdown page, for screen readers and small screens).

## Image viewer (M10, images and scans)
- Pages stacked on the sunken canvas, each a white sheet with a hairline edge, fit to width; `Image` / `Text` modes in
  the toolbar toggle. Pages OCR found sideways are shown upright; a quiet rotate button (top right of each page,
  visible on hover, focus and touch screens) turns a page 90° at a time.
- Evidence uses the shared wash and margin pin, drawn in screen space so the clay bar and numeral stay upright on a
  turned page; words of one line join into one mark. A citation covering most of the page is an outlined frame.
- **AI readings** (a picture described, handwriting or a signature read by the vision model): a dashed clay edge on the
  mark, a dashed outline on the pill, "read by AI vision" after the location, and the pill's title "Read by AI from a
  picture: check the original". Low-confidence OCR keeps `--warn`.
- An invisible text layer over each page lets people select and copy what OCR read; find outlines matches in warn.
- Text mode: what OCR read, in the serif reading voice, one paragraph per line; low-confidence words get a dotted warn
  underline with their confidence on hover; cited words are washed.
- File icon: teal badge with a picture glyph; the badge shows the image's own kind (JPG, PNG, HEIC…).
- While an image, deck or workbook is still processing (its viewer files don't exist yet) the viewer pane shows a
  paper sheet with breathing skeleton lines and a clay scan line passing down it, "Preparing your image/slides/sheets",
  the live stage, a clay progress bar (document progress, with a sheen so long steps visibly run) and its percentage,
  and "It appears here as soon as it's ready". When processing ends it becomes "Opening your image" with a sliding
  bar until the viewer has something to show (first page image decoded), so no blank page appears; for other formats
  it fades in only if loading takes over 250 ms. Static under reduced motion; "No preview for this file" if
  processing failed. Owner report 2026-11-30: it used to say "no viewer files" during processing.

## Audio viewer (M11, recordings)
- Player on top (`--bg`, hairline below): a round clay play button, back/forward 10 s, `0:42 / 12:05` in tabular
  figures, a speed button cycling 0.75–2×, and a waveform from the recording's loudness: muted bars, the played part in
  clay. Click or drag the waveform to seek; arrow keys step 5 s; space plays and pauses.
- Transcript below in the serif reading voice (17/30 px, max 70 ch). Each paragraph has a header with the speaker
  (a coloured dot + "Speaker 2", only when several voices were found) and its start time, which plays from there.
  Speaker dots use `--spk-0…5` (blue, green, violet, ochre, teal, rose; darker in light theme), never the clay accent.
- The word being spoken gets a soft clay wash that follows playback and keeps itself in view, except for 3 s after
  the reader scrolls. Clicking any word plays from it (selecting text to copy does not seek).
- Low-confidence words (recogniser confidence < 0.7): dotted warn underline, "Low confidence (40%): the recogniser may
  have misheard this" on hover. A transcript is never presented as verbatim truth.
- Evidence: cited words get the shared wash with a clay underline, the margin pin numeral and a small "▶ Play" chip
  that plays just the cited stretch and stops; the same stretch is a clay band on the waveform. Low-confidence
  citations use `--warn`. A citation seeks the player to its start but never interrupts what is playing.
- File icon: rose badge with a waveform glyph; the badge shows the recording's kind (MP3, WAV, M4A…).
- Correcting (ADR-0015): the toolbar's view toggle offers Listen / Correct. Correct adds a quiet bar under the
  player (`--surface`): one line on what correcting does, "Replace… with…" + "Replace N matches", the count and
  "Undo all" (asks once more). Words take a text cursor; a click, or a selection inside a paragraph, turns them
  into an inline field in the reading voice (clay border + soft ring): Enter or leaving saves, Escape cancels,
  empty removes, "Restore" brings back what the recogniser heard. Speakers become dotted buttons that open a name
  field. Corrected words sit on a soft clay tint (owner: underline and dot rejected); hovering draws a hand-drawn clay
  arrow up to an italic "edited · was “…”" label above the word (owner sketch). Answers given before a correction carry a muted
  line: "Corrected since this answer: its quotes show the earlier wording."
- While processing: the shared preparing sheet, "Preparing your transcript", with the live stage ("Telling the voices
  apart", "Transcribing: 12:00 of 61:00").

## Brand mark (2026-12-03, owner artwork `docs/brand/everydoc-ai.svg`)
- `frontend/web/src/components/Logo.tsx`: `LogoMark` (clay page with a fold, and a lens holding a check: the answer,
  verified against the file) and `Wordmark` (mark + "EveryDoc" in Outfit Light 300 + a small clay "AI" in Outfit Medium 500 beside it;
  sidebar, mobile bar, sign-in, shared pages). The words are SVG outlines of Outfit (SIL OFL 1.1), so no font is loaded. Favicon `public/favicon.svg` is the same mark (ring cut out, lens follows the OS theme).
- The page keeps the artwork's clay gradients on both themes. Tokens: `--logo-lens` (lens + handle: #292725 light,
  #EDE7DD dark) and `--logo-ai` (#C97850 light, #E08A62 dark). The ring around the lens is cut out in the
  background colour (`halo` prop: `var(--bg)` by default, `var(--sunken)` in the sidebar).
- Claude-style answer row: `LogoMark` (32 px) sits left of every answer. A new answer assembles the mark: the page
  rises, the fold flips down, the lens drops in, the check is drawn. Thinking: the lens glides over the page as if
  reading it, with no check yet. Streaming: the check is drawn, the lens rests, and a soft light sweeps the page.
  Done: the check is stamped once, then the mark is still. Saved answers never replay. Reduced motion: no animation.
- Smooth streaming (2026-11-29, owner request): models send text in bursts, so the screen never paints a burst at once.
  Revised the same day (owner: "too fast to follow with the eyes"): text is revealed at reading pace, a whole word at a
  time, each word fading in from a slight blur over 420 ms (`.ad-word`, `features/chat/Words.tsx`). Pace
  (`features/chat/smoothReveal.ts`): ~60 characters (~12 words) a second, speeding up gently only when the model is far
  ahead (backlog worked off over ~4 s, never above 180 characters a second). It never goes backwards, a live answer
  reveals from its start even if it arrived whole, and the saved message continues from the live one without
  replaying the fade. Citation pills appear once their sentence is fully shown. Thought summaries use the same pace. The
  caret pulses softly instead of blinking. The chat follows the growing answer only while the reader is at the
  bottom; scrolling up stops it. Reduced motion: text appears as it arrives.
- A new question opens a new page (2026-11-29, owner request, as in ChatGPT/Claude): on send, the conversation glides
  (smooth scroll, ~0.3 s) until the new question sits 24 px below the top of the panel; earlier turns go above the
  fold and stay one scroll up. A spacer after the last answer gives the latest turn at least a panel's height, so it
  can reach the top while its answer is short; the answer then grows below the question without dragging the view.
  Following the bottom resumes only if the reader scrolls to the end of an answer longer than the panel. Opening a
  conversation lands on its latest turn. Reduced motion: the jump is instant.

## Profile page (2026-12-04, v1)
- Opened from the sidebar account row (picture + name + usage are one button; sign-out stays a separate icon).
  Single column, max 640 px, same Back + serif title as Help. Account card: 56 px picture with a clay camera badge
  (tap to change; "Remove" under it), email, usage meter, Plans/Upgrade. Contact us: Feedback | Support segmented
  control, textarea, Send (clay). Sign out at the bottom.
- `Avatar` (components/Avatar.tsx) is the one picture component: photo or the initial on `--surface`.

## The one bold thing: margin notes
The evidence jump is the product. Clicking citation *n* paints the clay wash over the exact lines **and pins a
numbered clay tab in the page margin** beside the first line, the same numeral as the pill in the answer, like an
annotation in a printed book. The viewer scrolls so the evidence sits ~30% down the viewport (context above it, and
the toolbar reports the cited page). The 240 ms wash fade is the only unprompted motion; reduced-motion users get
none. Low-confidence evidence uses `--warn` for wash, pill and pin.

## States (copy)
- Empty workspace: "Drop a PDF here or choose a file. Answers will link to the exact page and line." Button: "Choose file".
- Processing: step list with live state — Uploading, Checking file, Reading pages (12 of 38), Indexing, Ready.
- Failed: say what and what to do. "This PDF couldn't be opened: the file is damaged. Try exporting it again." Button: "Upload another file".
- Abstain: "I couldn't find an answer to this in your document." then what happens next: ", so I'm checking the web
  as well." while the web search runs (", so I checked…" after), otherwise "Asking it in other words may help." and
  the closest passages it did check, each clickable.
- Citation dropped during streaming: the sentence fades to muted with "Removed: couldn't verify against the document."

## Principles
1. Evidence beats prose. If space is tight, keep the citation, cut the sentence.
2. Quiet chrome. Icons from Lucide at 16px, borders before fills, no gradients, no shadows on cards.
3. Warmth from color and type, not decoration.
4. Every motion answers an action, except the evidence wash.
5. Keyboard first: `/` focuses the composer, `[` `]` step citations, `Ctrl+\` toggles the viewer, visible 2px clay focus ring everywhere.

## Review against the brief
- The brief asks for the Claude look, so the warm-charcoal + clay + serif palette that the frontend-design skill lists as a common default is used **on purpose**, per the owner's words.
- Changed from a first draft: dropped a monospace face for page/coordinate labels (template tell) — page refs use the UI sans. Dropped an "EVIDENCE" all-caps eyebrow above citation rows — the clay numeral already says it. Dropped middle-dot metadata strings in the toolbar in favour of separate controls.
