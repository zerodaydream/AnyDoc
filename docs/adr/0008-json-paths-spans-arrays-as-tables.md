# ADR-0008: JSON is read by our own span-tracking parser, cited by JSONPath + exact spans, arrays of objects are tables

Status: accepted (M7) · Date: 2026-11-29

## Context
Brief §2 order: JSON after XLSX; §6 says JSON locations are JSONPath and structured formats use schema discovery plus
sandboxed queries, not flattened chunks. Owner decisions (2026-11-29): JSON Lines (.jsonl/.ndjson) are in M7;
comments and trailing commas are tolerated (the file is then "JSONC"); the viewer opens as a tree with a Raw toggle
and must be easy to read. Rules that apply: 1, 2 (locations from the IR only), 4, 6.

## Decision
1. **Parser** (`formats/json/parse.py`, stdlib only): iterative, depth cap 256, node cap 2 M. Strings go through the
   stdlib's C `json.decoder.scanstring` (escapes, control characters); numbers by RFC 8259's grammar. Every node keeps
   its exact value span (code points into the text decoded as TXT is) and its member name. Comments (`//`, `/* */`)
   and one trailing comma per container are accepted in `.json`/`.jsonc` and counted; NaN, Infinity, single quotes,
   unquoted keys and leading zeros fail with "line, column". JSON Lines: each non-blank line is one value; records are
   the elements of a virtual root array spanning the file (path `$[i]`). Duplicate keys are kept as separate nodes.
   The viewer mirrors the parser in TypeScript (parity fixture of 8 files, node by node).
2. **Two handlers, one module**: `json` (`.json`, `.jsonc`) and `jsonl` (`.jsonl`, `.ndjson`): the stored original has
   no extension, so the format name carries the mode. Sniff: text whose first value byte (after BOM, whitespace,
   comments) can start JSON.
3. **Blocks** (`extractor.py`): a document-order walk. An array of 2+ objects becomes a table through
   `extraction/tabular` (row 1 = member names, element k = row k + 2, rows labelled with the element's path
   `$.orders[4]: …`). Everything else becomes path-value lines (`$.server.port: 8080`; long strings continue on
   `(continued)` lines). A nested value in a cell shows inline up to 200 chars; longer ones show `{12 keys}` and their
   values follow as their own lines or tables, so nothing is dropped. Null and missing members are empty cells.
4. **Location** `JsonLocation{kind:"json", regions:[{path, char_start, char_end, line_start, line_end, keys}],
   nodes, truncated}`. One value: its normalised JSONPath (RFC 9535 dot form) and exact span. A computed result over
   many elements: a slice path (`$.products[3:51]`, or `…['category','stock']`) with the span of the run and the member
   names read in `keys`. Block metadata stores the spans the locator needs (`nodes`, or `array` + per-element `elems`
   limited to the rows a block names), so the validator re-locates from the IR alone. Label = the path.
5. **Table queries**: the CSV plan plus `table` (the array's path) per query; one array per query, no joins. Run
   over the re-parsed original in the sandbox. The shared engine's `Target` gained `row_label` (CSV/XLSX unchanged).
   `QueryTool.wanted(meta)` (one generic line in the engine) skips the planning call for documents with nothing to
   compute over — a JSON config with no arrays of objects.
6. **Viewer** (`viewers/json/`): the browser parses the original (no rendition: the file is already text and the
   Raw view needs it). Tree rows: file line number, member name / element position / `line N` for records, value
   coloured by type, containers with their size (`3 keys`, `60 records` + table icon for arrays read as tables) and a
   preview when collapsed; virtualised fixed-height rows. A bar shows the selected value's JSONPath, type and full
   value, the syntax (JSON / JSONC / JSON Lines) and expand/collapse all. Raw mode is the TXT viewer on the same file
   (comments visible). Backend regions are matched to tree nodes **by span**, never by path text; citations expand
   their branches, wash the exact values (or only the `keys` members of a run), pin the note, and carry over to Raw.

## Consequences
- No new dependency (backend or frontend). JSON lazy chunk 15.9 KB / 6.4 KB gzip.
- Arrays nested inside table records (orders[*].items) are separate small tables, not queryable as one flattened table.
- Null and a missing member both read as an empty cell in tables (the path-value lines still show `null`).
- A duplicate key appears twice in the tree and lines, but the table keeps the last one.
