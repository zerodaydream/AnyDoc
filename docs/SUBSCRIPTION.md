# EveryDoc subscriptions: Free and Pro (proposal)

Status: **plans, quotas and gates are built (M-Prod part 3, see PROGRESS.md). Billing (Razorpay) is not built yet.** Live limits are in config.json `PLANS`.

## 1. Principles

1. **Free must show the magic.** A new user should get a cited answer from a real PDF in under a minute, without paying.
2. **Gate what costs money.** Pro unlocks the features that use a lot of CPU, LLM tokens or storage. Core trust features stay free: citations, abstaining when evidence is thin, and highlighting the source.
3. **Never gate correctness.** Free answers use the same grounding and citation checks as Pro. Pro adds more, bigger and faster, never "more accurate".
4. **Limits are explained, not hidden.** Each limit shows what was hit, when it resets, and what Pro gives.
5. **Downgrade never deletes.** If Pro lapses, documents stay readable and chat keeps working. Only new Pro-only uploads stop, and old sessions stay readable but can't be continued past Free limits.

## 2. Where EveryDoc's costs come from

| Cost driver | Where in EveryDoc | Why it matters |
|---|---|---|
| Speech recognition and speaker labels | audio, video (sherpa-onnx, CPU) | Up to 2 h timeout and 3 GB RAM per job. The heaviest work. |
| OCR | scanned PDFs, images, video frames | Up to 30 min and 2 GB per job. |
| Vision model calls | images without text, video "AI frames" | Paid LLM calls, up to 40 per document. |
| Answer model tokens | every chat turn; up to 30k document tokens (full document or best passages) | The main cost that grows with use. |
| Large models and high thinking | `MODELS_ENABLED` (Gemini 4, 3.1 Pro), `high`/`xhigh` | Several times the per-token price of flash-lite. |
| Web search | `WEB_SEARCH_ENABLED` | Per-query API cost. |
| Storage | R2: originals, renders, video | Grows forever unless retention applies. |
| Embeddings | local model | CPU only, cheap. |

## 3. Proposed tiers

| | **Free** | **Pro** |
|---|---|---|
| Price | $0 | **$70 per year** (yearly only; see sections 3a and 3b) |
| Formats | PDF (text), DOCX, PPTX, TXT, MD, CSV, XLSX, JSON, JSONL, XML, images with text | All Free formats, plus **audio, video, scanned PDFs (OCR), handwriting, images without text (vision)** |
| Max file size | 20 MB | 100 MB documents, 500 MB video |
| Max pages per document | 100 | 500 |
| Audio and video length | none | 60 min per file, 10 h per month |
| Uploads | 10 documents per month | 300 documents per month |
| Storage | 500 MB total | 20 GB total |
| Active sessions | 5 | Unlimited (fair use) |
| Documents per session | 3 | 20 |
| Questions | 10 per day | 100 per day, 2,000 per month (fair use) |
| Models | Fast model only (flash-lite, or the Groq default) | Every model; large models (Pro or Gemini 4 class) capped at 150 questions per month |
| Thinking level | minimal and low | All levels, including `high` and `xhigh` |
| Web search in answers | 5 per day | 200 per day |
| Share links | Sources only (chat + cited passages), 30 days | Sources links, or **with the whole document** (viewer + download), 7 days |
| Ask about a selection (drag over text or an area in the viewer) | none | Yes (`ask_selection`; a text-less area is read by AI vision) |
| Speaker labels (diarization) | none | Yes |
| Video AI frame descriptions | none | Yes |
| Export answers with citations (Markdown or PDF) | none | Yes |
| Processing queue | Standard | Priority (jumps the Free queue) |
| Retention when idle | Documents deleted after 90 days without being opened (with an email warning) | Kept while subscribed, plus 30 days of grace after it ends |
| Support | Community and docs | Email, 2 business days |

### 3a. Pricing: yearly only

Owner decision (2026-12-02): Pro is sold **per year only**. There is no monthly plan.

- **Competitors charge $90 per year.** EveryDoc launches at **$79 per year** (about $6.58 a month). It is cheaper and offers more, because competitors rarely include audio, video or handwriting.
- **Launch offer:** the first 500 subscribers pay $59 for year one, then $79 on renewal. This rewards early users and gathers reviews.
- **Trial:** 14 days of Pro free, with no card. Yearly-only asks for a big commitment up front, and a trial removes that risk.
  - **Built (2026-12-05):** the trial is for invited emails only (open sign-up without an invite starts on Free). It is Pro with `PLAN_LIMITS.trial` laid over it: `trial_questions` (10 for the whole trial, a lifetime counter) and `excluded_models` (the Gemini 4 models and `gemini-3.8-flash`), both in `backend/config.json`.
- **Refund:** a full refund within 14 days of the first payment, no questions asked. This makes the yearly commitment safe for the buyer.
- **Renewal:** email a reminder 7 days before renewal. This is required in some regions and builds trust.
- **India price:** ₹4,999 per year if INR is offered (purchasing-power price; adjust to the provider's rules).
- **Cost check:** $79 a year is about $6.58 a month per user. Audio and video quotas (20 h a month) and big-model use must stay below that on average. Measure real cost per Pro user for the first 3 months, then adjust the fair-use limits, not the price.
- **Why not match $90:** a lower price with more features is a clearer message than "same price". $90 stays available as the later list price once EveryDoc has reviews.

### 3b. Costing and sustainability at $70 per year

Owner decision (2026-12-02): price is **$70 per year**, and billing is **Razorpay first**, with Stripe later. Every figure below is an estimate from public price pages (checked 2026-12-02; several conflict) plus assumed usage. None of it is measured on EveryDoc yet. Re-check after launch with real usage data.

**Revenue per Pro user**

| Item | Per year | Per month |
|---|---|---|
| Price | $70.00 | $5.83 |
| Razorpay fee: about 3% for international cards, plus 0.99% subscription fee, plus 18% GST on the fees (≈ 4.7%) | −$3.30 | −$0.28 |
| **Net** | **≈ $66.70** | **≈ $5.56** |

INR settlement and currency conversion may take a further 1–2%.

**Variable cost per Pro user per month**

Assumptions:

- flash-lite at $0.15–0.30 per million input tokens and $1.25–2.50 per million output tokens (the published figures conflict);
- an indexed (RAG) answer uses about 8k tokens in and 500 out, which costs $0.002–0.004;
- an answer uses at most about 30k document tokens in (before 2026-12-04: 120k, $0.02–0.04).

| Usage | Light | Typical | Heavy (at caps) |
|---|---|---|---|
| Questions | 100 | 300 | 2,000 |
| Answer tokens (10% full context) | $0.40 | $1.20 | $8.00 |
| Large-model questions | 0 | 20 → ~$0.50 | 150 → ~$4.00 (price not verified) |
| Vision calls (~$0.001 each) | $0.02 | $0.10 | $0.40 |
| Audio and video CPU (shared worker time) | 0 | 2 h → $0.05 | 10 h → $0.30 |
| R2 storage ($0.015 per GB-month) | $0.02 | $0.08 | $0.30 |
| **Total** | **≈ $0.45** | **≈ $1.95** | **≈ $13** |
| **Margin vs $5.56** | **+$5.10** | **+$3.60** | **−$7.40** |

A heavy user at every cap loses money. Most users don't hit every cap at once, which is why caps are monthly and large models have their own budget.

**Fixed cost per month** (deploy-ready stack, small scale)

| Item | Estimate |
|---|---|
| API and worker servers: 2 boxes of 4–8 vCPU (Hetzner prices rose sharply in June 2026; other hosts are similar) | $60–120 |
| Postgres (managed, or on the box with backups) | $0–25 |
| Supabase Auth (free tier up to its user limit, then Pro) | $0–25 |
| Email SMTP, such as Resend | $0–20 |
| Sentry and LangSmith (free tiers to start) | $0–30 |
| Domain and other small items | ~$5 |
| **Total** | **≈ $70–225** |

**Free users cost money too.** A typical free user asking about 50 questions a month on flash-lite costs about $0.10–0.20 a month. At 3% conversion, about 33 free users stand behind each Pro user, costing $3–6 a month. That can eat the whole Pro margin. Free limits therefore must stay tight:

- 10 questions a day;
- fast model only;
- no full-context answers;
- no OCR or vision.

**Break-even.** Contribution per Pro user is about $3.60 typical, minus about $1.50 of free-user burden (with the tight Free limits above), so about $2 a month. Fixed costs of $70–225 a month therefore need **≈ 35–110 Pro users**. Revenue at 100 Pro users is $7,000 a year.

**Verdict: yes, $70 per year sustains EveryDoc, under five conditions:**

1. **Monthly caps:** 2,000 questions, 150 large-model questions, and 10 h of audio and video.
2. **Tight Free limits:** 10 questions a day, fast model only.
3. **Full context only when needed:** full-context answers are used only when the question needs them (already the router's job).
4. **Real cost tracking:** cost per user is tracked from day one, using the `usage` table and LangSmith token counts.
5. **Self-hosted heavy work:** audio, video and OCR stay on our own CPU workers, never paid APIs.

If real costs come out higher, lower the caps first. Leave the price alone.

### Optional later: Team

Add a Team tier only after Pro has paying users.

- Shared workspaces. The `workspaces` table already exists, and `owner_id` / `workspace_id` scoping is in place.
- Roles: owner, editor, viewer.
- Seats billed per user.
- Admin controls: invite by domain, audit log, set retention.
- SSO through Supabase SAML. Supabase offers SAML only on its paid plans; check this before promising it.

## 4. What adds the most value as Pro (ranked)

1. **Audio and video Q&A with timestamps.** No common chat-with-PDF tool does this well. It is EveryDoc's strongest reason to pay.
2. **OCR and handwriting.** Scanned contracts, receipts and old reports. High value and clearly costly, so users accept it as paid.
3. **Bigger and longer documents.** Files of 500 pages and 100 MB, plus full-context answers.
4. **Best models and deep thinking.** Lets users choose quality for hard questions.
5. **Multi-document sessions.** Compare up to 20 documents with citations into each one.
6. **Export with citations.** Answers become a report a user can share.
7. **Speaker labels.** "What did the CFO say about Q3?" across a meeting recording.
8. **Priority processing.** Matters most for long video.
9. **Longer retention and more storage.**
10. **Web search blended with documents**, with higher limits.

Ideas for later (not built today; each needs its own milestone):

- Folders or collections, and saved searches.
- An API key for developers, with metered use.
- Connect Google Drive or Dropbox to sync a folder automatically.
- Scheduled summaries, such as "email me a digest of new documents".
- Custom instructions per workspace.
- Version comparison ("what changed between v1 and v2 of this contract").

## 5. Rate limits (how Free limits are enforced)

These fit into M-Prod part 6 (app rate limits). One mechanism serves both abuse protection and plan limits.

- **Per-minute burst limits apply to every plan.** They protect the service, not revenue. Examples: 10 uploads per minute, 20 questions per minute, 5 sign-in attempts per minute per IP.
- **Daily and monthly quotas come from the plan.** Examples: questions per day, uploads per month, audio minutes per month.
- **Counters live in Postgres:** a `usage` table keyed by (owner_id, metric, period). They are updated in the same transaction as the action, so a restart never loses them. Redis is optional later, for burst limits only.
- **Quotas are checked before work starts.** An upload over quota is refused before it is stored, and an audio file is measured by length before transcription starts.
- **Failed processing is not charged.** If extraction fails, the upload and the minutes are refunded.
- **The response shape is clear.** It is HTTP 429 with code `quota_exceeded` and fields `metric`, `limit`, `used`, `resets_at` and `upgrade: true`. The UI shows "You've used 30/30 questions today. Resets at 05:30. Pro gives 1,000."

## 6. How it would be built (outline)

### Data

- A `plans` table, or a typed table in code holding each plan's entitlements. Entitlements live in code or config, not scattered `if pro:` checks.
- `subscriptions`: owner_id, plan, status (active, trialing, past_due, canceled), current_period_end, provider_customer_id, provider_subscription_id.
- `usage`: owner_id, metric, period_start, used.

### Backend

- A single `entitlements(principal)` dependency returns the plan's limits. It is cached alongside the principal cache.
- Gate points:
  - **upload:** format, size, pages, monthly count, storage, audio and video minutes. The format gate lives in `registry`, so rule 6 holds and format modules stay plan-unaware.
  - **chat:** model, thinking level, web search, questions per day, documents per session.
  - **sessions:** active count.
  - **export:** Pro only.
- The worker queue gets priority by plan.
- A billing webhook endpoint is the only place that changes `subscriptions`. It verifies the signature, is idempotent, and never trusts the browser.

### Frontend

- `GET /api/me` returns `plan`, the limits and current usage.
- Locked items stay visible with a small "Pro" badge, such as audio in the upload picker or big models in the model menu. Clicking one opens the upgrade sheet.
- A usage meter in the account menu.
- A pricing page and a Checkout redirect. Card data never touches EveryDoc.

### Tests

- One test per gate.
- A quota reset at the period boundary.
- Webhook replay and forged signatures are rejected.
- Downgrade keeps documents readable.
- Two users can't see each other's usage.

## 7. Billing provider (decided: Razorpay first, Stripe later)

| Option | Fit | Notes |
|---|---|---|
| **Stripe Billing** | Best API, Checkout and customer portal, solid webhooks | The account holder handles sales tax and VAT (Stripe Tax is extra). Check Stripe India's account and international payment rules before choosing. |
| **Paddle or Lemon Squeezy** (merchant of record) | Handles global tax and invoicing for you | Higher fee per sale. Less control over checkout. |
| **Razorpay Subscriptions** | Best for Indian customers (UPI, cards) | Weaker for international buyers. |

Decision (2026-12-02): **Razorpay Subscriptions first.**

- It needs an Indian business account with KYC, and international card payments must be enabled on that account.
- International subscriptions on cards settle in INR, and UPI doesn't support foreign currencies.
- Add Stripe later if international buyers grow.
- The billing code sits behind one `BillingProvider` interface so the switch doesn't touch the gates.

Earlier note: decide by **where the paying users are**. Stripe suits a global first launch, and a merchant of record suits a solo founder who doesn't want to handle tax. Any of them adds a new dependency, so record the evidence in `TECHNOLOGY_EVALUATION.md` before building. These notes are general and were not verified against current provider terms.

## 8. Decisions for the owner

1. ~~Pricing model~~: decided, yearly only (section 3a). Still open: $79 or $90, USD only or INR too, and whether to run the launch offer.
2. ~~Billing provider~~: decided, Razorpay first (section 7).
3. Trial and refund: accept 14 days of trial with no card plus a 14-day refund (section 3a)?
4. Free limits: accept the numbers in section 3, or adjust them?
5. Are images without text (vision) and handwriting Free or Pro?
6. When to build it: as a new M-Prod part after rate limits (part 6), or as its own milestone after M-Prod?

## 9. Market check and honest recommendation (2026-12-02)

### Competitors (prices from third-party listings that often conflict; confirm on vendor pages)

| Product | Free | Paid, per year equivalent | Notes |
|---|---|---|---|
| NotebookLM (Google) | Very generous: about 50 chats a day, 50 sources per notebook | Inside Google AI Pro, ≈ $240 per year | The real threat: free, good, backed by Google |
| ChatGPT, Claude, Gemini apps | PDFs in chat | $240 per year | General tools, "good enough" for many users |
| ChatPDF | 2 documents a day | ≈ $60–240 per year (listings vary) | Pure PDF chat |
| Humata | 60 pages | ≈ $120 per year (student ≈ $24) | Charges per page |
| AskYourPDF, PDF.ai | Limited | ≈ $144–180 per year | Pure PDF chat |
| Adobe Acrobat AI Assistant | none | ≈ $60 per year add-on | Only inside Acrobat |
| Otter, Fireflies (audio) | 300 transcription minutes a month (Otter) | ≈ $100–120 per year | Meetings only, no documents |

### Honest view

1. **"Chat with PDF" alone is a commodity.** NotebookLM and the big chat apps give it away. EveryDoc cannot win on price or on free limits against Google.
2. **EveryDoc's real edge:**
   - **Verifiable answers.** Exact citations, the source highlighted in place, and abstaining when evidence is thin.
   - **One place for 13 formats,** including audio and video with timestamps, spreadsheets, JSON and XML.
   - Few tools do both.
   - **Sell to people who must trust the answer:** legal, finance, compliance, research, journalism, students with sources.
3. **The edge must be proven.** The evals milestone is not built yet. "Accurate, cited answers" is the core pitch, so finish evals before charging, and publish the numbers.
4. **$70 per year is a sensible price.** It sits below most pure PDF tools ($120–180) and below Otter for audio alone. Price is not the main risk. Weak differentiation and conversion are.
5. **Yearly only will hurt conversion for an unknown brand.** Almost every competitor offers monthly. This is a recommendation, not a reversal of the owner's decision:
   - keep yearly as the main offer;
   - add a monthly plan at $9, priced so yearly reads as "35% off";
   - or keep yearly only, but with the 14-day no-card trial plus the 14-day refund.
6. **Razorpay friction.** International buyers on an Indian gateway face more declines and INR on their statement. Plan to add Stripe or PayPal once more than about 30% of attempts come from outside India.

### What to change

- **Hybrid pricing: plan plus top-ups.** This is the 2026 norm for AI SaaS (Metronome, Oliver Wyman, Flexera). Pro includes allowances, and heavy users buy packs instead of being cut off:
  - +10 h of audio and video: $5;
  - +200 large-model questions: $5;
  - +1,000 OCR pages: $3.

  This fixes the money-losing heavy user (section 3b) without hurting typical users.
- **Cap what costs money; don't cap what is cheap.**
  - **Cap:** large models, `high`/`xhigh` thinking, full-context answers, audio and video hours, OCR pages, vision calls, storage.
  - **Soft fair use only:** fast-model indexed questions. They cost about $0.002–0.004 each.
- **Free: give one taste of the magic.**
  - 15 questions a day, fast model, 5 documents a month;
  - **one 10-minute audio or video file**, lifetime, with timestamped citations. It costs cents of CPU, and it is the moment that sells Pro;
  - 20 OCR pages a month.
- **Regional price:** ₹2,499 per year in India (price-sensitive market; Humata's student plan is ≈ $24 per year). USD $70 elsewhere.
- **Student price later:** $35 per year, verified by an academic email.
- **Team tier is where margin is:** $12–15 per seat per month billed yearly, with shared workspaces. Build it after Pro has about 100 paying users.
- **Cost levers before raising the price:**
  - context caching on repeated documents;
  - a cheaper model for Free;
  - full context only when the router needs it;
  - audio, video and OCR stay local;
  - R2 has no egress fees.

### Final recommendation

- **Keep $70 per year.**
- **Add top-ups and the caps above.**
- **Make Free taste audio and video once.**
- **Position EveryDoc as "answers you can verify, across every file type",** not as a PDF chat tool.
- **Ship evals before launch.**
- **Revisit price after 3 months of real cost and conversion data.** Raise it to $90 only if conversion is strong and the evals hold up.
