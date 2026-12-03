# ADR-0007: XLSX is read as one table per sheet, unsaved formulas are computed by our own engine, and the viewer reads renditions

Status: accepted (M6) · Date: 2026-11-29

## Context
Brief §2 order: XLSX after CSV. A workbook adds what CSV lacks: several sheets, number formats, merged cells, hidden
sheets/rows/columns, and formulas. Excel saves each formula's result in the file, but files written by scripts
(openpyxl, pandas, many exports) save the formula only. Owner decision (2026-11-28): formulas without a saved result
must be computed too; hidden content is read and labelled. Rules that apply: 1 (never invent content), 2 (the model
never supplies locations), 4 (uploads are untrusted), 6 (format logic stays in its module).

## Decision
1. **Shared modules, extracted once.** `extraction/ooxml.py` (package safety: per-part size and ratio caps, DTD and
   entity declarations refused, OLE/password files refused, nothing written to disk), used by DOCX and XLSX (and
   later PPTX). `extraction/tabular/` (header and title-line rules, row blocks with cell spans, the cell locator, the
   table query engine), used by CSV and XLSX. A `Table` may carry the exact number behind a cell's shown text.
2. **Reading** (`formats/xlsx/workbook.py`): stdlib zipfile + ElementTree, worksheets streamed with `iterparse`.
   Shared strings, styles (number formats), shared formulas expanded per cell (relative references shifted), merged
   ranges, hidden flags, widths, defined names (workbook- and sheet-scoped), 1904 date system. `.xlsm` refused.
3. **Formulas** (`formula.py`, `functions.py`, `evaluate.py`): our own parser to a tuple tree and an evaluator that
   walks it with Excel's value rules; ~95 functions (maths, statistics, conditional aggregates, logic, text, lookups,
   dates). **A result Excel saved is kept, never recomputed.** Only formulas with no saved result are computed. The
   evaluator stops on a cell it still needs, computes that first and walks again (flat stack, cycle detection, IF
   branches never taken are never read). A formula is reported *not computed, with the reason* when it uses a
   function outside the list, a volatile function (TODAY, NOW, RAND, INDIRECT, OFFSET…), table or external
   references, array constants, unions, is in a cycle, depends on such a cell, or the workbook exceeds 5 M evaluation
   steps. No code is generated or executed.
4. **Display** (`numfmt.py`): cells show what the spreadsheet shows (decimals, thousands, %, currency, scientific,
   literal text, sections), halves rounded away from zero like Excel. **Dates and times are always ISO**
   (2026-01-05, 14:05), so they read unambiguously and compare as text in table queries. The exact value is kept when
   the text doesn't give it back (a "1,235" cell sums as 1234.56; results keep the column's shown decimals).
5. **Blocks**: one table per sheet, header found with the CSV rules (title lines above it are the preamble; non-blank
   rows span the sheet's width so a title alone in A1 reads as sparse). Rows and columns are the spreadsheet's own.
   Section = `Sheet <name>` (+ " (hidden sheet)"); rows `Row 20 (hidden row):`; columns `… (hidden column)`. Formulas
   appear under their row, `Formula in D5: =SUM(D2:D4)`, marked "(no saved result; computed by EveryDoc)" or "(… EveryDoc
   couldn't compute it: <reason>)"; the formula text maps to its cell. Cached formulas are listed only on sheets with
   ≤ 500 formulas (computed/uncomputed ones always).
6. **Location** `XlsxLocation{kind:"xlsx", sheet, sheet_name, regions:[CellRegion], rows, columns, truncated}`,
   labelled as Excel writes it for one rectangle (`Summary!A6:B6`, `'Q3 2026'!B4`), else `Sales, 47 rows, Region`.
7. **Table queries**: the CSV plan plus `sheet` per query (`WorkbookPlan`); one sheet per query, no joins. The tool
   re-reads the original and computes only the sheets queried (and the cells they need).
8. **Renditions (one-time generic hook).** `ExtractResult.renditions` lets extraction emit files for the viewer. The
   pipeline stores them content-addressed like originals (`Storage.put_bytes`), records their keys in the version's
   metadata, serves them at `GET /api/documents/{id}/renditions/{name}` (owner-scoped, gzip, immutable cache) and
   purge deletes them with the document once unused. XLSX emits `workbook.json` + `sheet-N.json` (shown text, kinds,
   formulas, computed/uncomputed cells with reasons, merges, hidden rows/columns, widths). **The browser never parses
   the workbook**, so what the grid shows is exactly what answers cite, and the formula engine exists once.
9. **Viewer**: the CSV grid became `viewers/grid/Grid.tsx` (format-free virtualised grid with merges); CSV and XLSX
   viewers are thin models over it. XLSX adds sheet tabs, column letters, a formula bar and workbook-wide find.

## Consequences
- Answers can use formula results the file never stored, and say which ones EveryDoc computed; nothing is guessed.
- No new dependency (backend or frontend). The engine is ours to maintain; unsupported functions are named, not
  silently wrong. Results can differ from Excel where our list differs from Excel's (documented in PROGRESS).
- Stale saved results (a file saved with manual calculation) are shown as saved: the file is the source of truth.
- One extra planning call per question (as CSV). Queries re-read the original; measured 8 s for one query over a
  generated 100k-row sheet whose 100k formulas all lack saved results (13 s extraction), ~2 s at 20k rows.
- Renditions are reusable by later formats whose viewer shouldn't parse the original (PPTX, images with OCR).
