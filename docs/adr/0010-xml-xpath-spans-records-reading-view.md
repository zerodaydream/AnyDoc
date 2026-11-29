# ADR-0010: XML is read by our own span-tracking parser, cited by XPath + exact spans; repeated records are tables; prose gets a Reading view

Status: accepted (M8) · Date: 2026-11-30

## Context
Brief §2 order: XML after JSON; §6 says XML locations are XPath and structured formats use schema discovery plus
sandboxed queries. Owner decisions (2026-11-29): generic XML only (`.xml .xsd .xsl .rss .atom .gpx .kml .plist`; no
SVG, no XHTML); repeated sibling elements are queryable tables; the viewer works like JSON's (tree first, Raw toggle,
selected-node bar, attributes inline); prose-heavy XML gets a Reading view that opens by default. Rules that apply:
1, 2 (locations from the IR only), 4 (untrusted input), 6.

## Decision
1. **Parser** (`formats/xml/parse.py`, stdlib only): iterative, well-formed XML 1.0 without a DTD processor. The five
   predefined entities and character references are decoded; any other entity fails. A DOCTYPE is skipped and never
   fetched; one that declares `<!ENTITY` is refused (`dtd_entities`), so entity-expansion bombs and external entities
   (XXE) cannot happen. Depth cap 256, 2 M node cap. Nodes: element (span `<`…end tag), attribute (span `name="value"`),
   text (one run of character data / references / CDATA between other markup, whitespace-only runs dropped, span trimmed).
   Bytes decode as TXT does; the viewer mirrors the parser in TypeScript (parity fixture of 8 files).
2. **Paths**: XPath for people, `/catalogue/seeds/seed[3]/@sku`, with `[k]` only where same-name siblings exist; a
   run is `seed[position()>=3 and position()<=51]` (labelled `seed[3–51]`). Prefixed names are written as they appear
   (no namespace binding): readable, not guaranteed to run unchanged in an XPath engine.
3. **Blocks** (`extractor.py`): document-order walk. Two or more same-name siblings become a table through
   `extraction/tabular` when 90% of them are records: they have attributes (not `xmlns`) or child elements, are at most
   3,000 source chars, and hold no prose. Columns are `@attr`, child names, and `text()`; repeated children join with `; `
   in one cell. Everything else becomes path-value lines (`/shop/@vat_rate: "0.07"`). A mixed-content element (prose
   with inline markup) is one unit: its text as a reader sees it (a space wherever the source had whitespace between
   children, comments excluded). Long nested cells show `{4 elements}`, and their content follows as its own lines.
4. **Location** `XmlLocation{kind:"xml", regions:[{path, char_start, char_end, line_start, line_end, keys}], nodes,
   truncated}`: same shape as JSON's, so the validator re-locates from block metadata alone.
5. **Queries**: the shared table plan, plus `table` (the group's path) per query (`XmlPlan`). One group per query, no
   joins, no XPath from the model (a model-written expression would be executable syntax).
6. **Viewer** (`viewers/xml/`): Tree, Reading and Raw. The tree is virtualised and built from the JSON tree's styles.
   Rows show `<name attr="value">` with clickable attribute chips, text values inline, sizes, previews, and "N records"
   on groups the backend reads as tables. In **Reading**, title/head/h1–h6 elements are headings, mixed content and
   40+ char texts are paragraphs (inline emphasis/strong/code/link rendered), and short texts are label + value fields.
   It opens by default when the file's prose share (the same number the backend stores as `prose_share`) is ≥ 0.5.
   Raw is the TXT viewer. Regions match nodes by span. Citations wash nodes or chips in Tree, paragraphs in Reading,
   and exact text in Raw. Only a chosen Raw view is remembered.
7. **Feature flags** (same change): `ENABLED_FEATURES` in `config.json` turns uploads of a format off by name;
   unlisted formats stay on; stored documents keep working; unknown keys are logged at startup.

## Consequences
- No new dependency (backend or frontend). XML lazy chunk 23.4 KB / 8.8 KB gzip.
- XML that relies on DTD entities (some DocBook / TEI) is refused, with a message saying how to fix it.
- Non-UTF encodings are decoded like TXT (UTF-8 → Windows-1252), not by the `encoding=` declaration.
- The group heuristic can misjudge. Short document sections with no prose (title + short para) can become a table.
  They stay answerable and citable, and Reading view still shows them as text.
