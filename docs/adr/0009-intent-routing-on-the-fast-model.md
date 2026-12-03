# ADR-0009: Every message is routed by one fast-model call, in parallel with retrieval

Status: accepted · Date: 2026-11-29

## Context
Every message ran the full grounded path on the user's chosen model, even "hi" or "thanks". Follow-ups such as
"and in March?" were searched as written, so retrieval missed the passages they depend on. A first fix with fixed
phrases (regex) was rejected by the owner: rules don't cover typos, other languages or new phrasings. Rules that
apply: 1 (never invent content), 3 (abstain without evidence), 4 (uploads are untrusted).

## Decision
1. `answering/intent.py` classifies each message with structured output `IntentOut{intent, standalone_question,
   reply}` on the fast model of the answer model's provider (`Settings.fast_model_for`), lowest thinking level.
   Intents: `document_question`, `follow_up` (restated so it stands alone), `small_talk` (greetings, thanks,
   acknowledgements, questions about EveryDoc itself). Mixed messages and unsure cases are document questions.
2. **No added wait for document questions.** The engine starts retrieval of the raw message at the same time, in its
   own DB session. Small talk cancels it; a follow-up re-runs it on the restatement.
3. **Failure never blocks an answer.** Timeout (`INTENT_TIMEOUT_S`, 5 s), malformed output or provider error → the
   message is a document question. A follow-up with no earlier user message, or without a restatement, is too.
4. **Small-talk replies can't carry document claims.** The router sees only the document's title, format and extent
   and the user's own recent messages — never document text or earlier answers. Replies are capped at 400 chars; a
   reply containing a digit is replaced by a fixed one. They are saved as answers with no citations, route
   "small_talk".
5. Table query plans (ADR-0006) also run on the fast model.

## Consequences
- One extra fast-model call per message (cost; latency hidden behind retrieval except for follow-ups, which search
  after routing). Small talk returns without retrieval or the answer model.
- Routing quality must be measured: a labelled message set and the rate of questions misread as small talk (the
  costly error) are the next step. The router is the place for later intents (multi-document choice, language).
- Merging routing with table planning into one call for tabular formats is possible but deferred until measured.
