---
gsd_state_version: 1.0
milestone: v1.0
milestone_name: milestone
status: complete
last_updated: "2026-06-17T00:00:00.000Z"
progress:
  total_phases: 6
  completed_phases: 6
  total_plans: 34
  completed_plans: 34
  percent: 100
---

# Project State — Soleil Noir

## Project Reference

See: `.planning/PROJECT.md` (updated 2026-06-02)

**Core value:** A visually striking, conversion-optimized Shopify storefront for swim/lingerie with seamless influencer attribution and frictionless US checkout.
**Current focus:** v1.0 milestone complete — all 6 phases shipped; store data setup (collections, pages, products) in progress
**Last session:** 2026-09-15
Last activity: 2026-12-10 - Completed quick task 261210-oag: dry-run order agent; 10 draft hosiery products published; Valentine's social calendar

## Current Phase

**All phases complete — v1.0 milestone reached**
Status: Complete
Next: Supply real integration credentials, run `06-HUMAN-CHECKPOINT.md`, deploy to production.

## Phase History

| Phase | Completed | Notes |
|-------|-----------|-------|
| 1 — Theme Foundation | 2026-06-05 | |
| 2 — Global Shell | 2026-06-09 | |
| 3 — Home Page | 2026-06-12 | |
| 4 — Collections & PDP | 2026-06-14 | 3 critical bugs fixed in review gate |
| 5 — Content Pages | 2026-06-17 | 6 findings fixed in review gate; CR-01 accepted (richtext trust boundary) |
| 6 — Integrations | 2026-06-17 | 2 critical XSS + 5 warnings fixed in review gate; INT-02 requires human checkout test with real credentials |

### Quick Tasks Completed

| # | Description | Date | Commit | Directory |
|---|-------------|------|--------|-----------|
| 260802-lvy | Re-trigger Shopify GitHub sync for sections/page-models.liquid to fix /pages/models 404 | 2026-08-02 | e86c094 | [260802-lvy-re-trigger-shopify-github-sync-for-secti](./quick/260802-lvy-re-trigger-shopify-github-sync-for-secti/) |
| 260817-res | Fix Shopify validation errors blocking 3 theme files from syncing (schema defaults + invalid Liquid comment) | 2026-08-17 | 43e46db, da88af3 | [260817-res-fix-invalid-schema-default-in-sections-p](./quick/260817-res-fix-invalid-schema-default-in-sections-p/) |
| 260817-s0a | Add data-driven color→hex swatch mapping so colors can use brand names instead of CSS keywords | 2026-08-17 | b8a291a | [260817-s0a-add-data-driven-color-to-hex-swatch-mapp](./quick/260817-s0a-add-data-driven-color-to-hex-swatch-mapp/) |
| 260818-rxc | Build Elegant Moments to Shopify product import pipeline (396 products / 1,004 variants; images still blocked) | 2026-08-19 | 00ba32c, ce7c92a, bc69740 | [260818-rxc-build-elegant-moments-to-shopify-product](./quick/260818-rxc-build-elegant-moments-to-shopify-product/) |
| 260818-s63 | Prepare Elegant Moments images (784 imgs, 448MB→81MB), merge plus-size twins (330 products), build Shopify Admin API push; blocked on API credentials | 2026-08-19 | 53c9daf, cba42b9, 4bd5b59, 43ee7c5 | [260818-s63-prepare-elegant-moments-images-and-build](./quick/260818-s63-prepare-elegant-moments-images-and-build/) |
| 260818-sew | Correct advertised size range from XXS–3XL to the real S–4X; real supplier measurements in size guide + One Size table | 2026-08-19 | 3997a4e, 4a35492 | [260818-sew-correct-size-range-from-xxs-3xl-to-real-](./quick/260818-sew-correct-size-range-from-xxs-3xl-to-real-/) |
| 260818-sjc | Load Shopify credentials from gitignored .env; verified live product+image push works; front-image ordering fix | 2026-08-19 | 84d1615 | [260818-sjc-load-shopify-credentials-from-gitignored](./quick/260818-sjc-load-shopify-credentials-from-gitignored/) |
| 260824-wq7 | Remove the dead customer-account surface: 5 unreachable customer templates, the unimplemented wishlist heart, the header account icon | 2026-08-24 | 033f77c | [260824-wq7-remove-dead-customer-account-surface](./quick/260824-wq7-remove-dead-customer-account-surface/) |
| 261209-amb | Brand Ambassadors page template (affiliate signup, how-it-works, contact email) + footer link | 2026-12-09 | 37a0009 | [261209-amb-brand-ambassador-page](./quick/261209-amb-brand-ambassador-page/) |
| 261210-oag | Dry-run order agent: stock check + supplier email/refund report, read-only | 2026-12-10 | 4f59d13 | [261210-oag-order-agent-dry-run](./quick/261210-oag-order-agent-dry-run/) |
| 260915-k4m | Fix the manual-send path printing DO NOT SHIP on every line (metafield shape drift from 3a4a28e); correct the SETUP.md step that told go-live to reinstate the `<pre>` wrapper that stops delivery | 2026-09-15 | uncommitted | [260915-k4m-fix-manual-send-metafield-shape](./quick/260915-k4m-fix-manual-send-metafield-shape/) |

## Decisions Log

| Date | Decision | Phase | Rationale |
|------|----------|-------|-----------|
| 2026-06-02 | Full US rebrand, no AU heritage | Init | Owner decision |
| 2026-06-02 | Activewear dropped at launch | Init | Not in scope |
| 2026-06-02 | Social feed via curated metaobjects | Init | Reliability over live sync |
| 2026-06-02 | UpPromote-hosted affiliates form | Init | No custom DB liability |
| 2026-06-02 | Models page metaobject-driven, hard cap 10 | Init | Owner-editable |
| 2026-06-02 | YOLO mode, Standard granularity | Init | Workflow config |
| 2026-06-14 | Native dialog.showModal() for PDP lightbox | 04-04 | No library dependency; browser handles focus trap and Escape |
| 2026-06-14 | pdp.js variant lookup uses title string includes() | 04-04 | Works for standard Shopify variant title format (size/color) |
| 2026-06-14 | FAQ richtext answers rendered without escape | 05-06 | Shopify richtext schema type sanitized by platform (same trust as product.description) |
| 2026-06-14 | faq.js standalone ES module, no import from pdp.js | 05-06 | Avoid coupling between page sections |
| 2026-08-24 | No customer accounts — guest checkout only | 260824-wq7 | Owner is a drop-ship middleman: order in, forward to Elegant Moments, pay the affiliate on referral. Accounts add nothing. Order tracking rides the confirmation email's status link. |
| 2026-08-24 | Wishlist removed rather than built | 260824-wq7 | Never implemented — markup with no JS behind it. If rebuilt, use localStorage so it works without an account. |
| 2026-12-10 | Out of stock: ship the rest, refund the missing items | 261210-oag | Owner decision. Agent sends only in-stock units; supplier told never to back-order (one shipment, one $3.50 fee). Data problems and all-out-of-stock orders still hold for the owner. |

## Accumulated Context

### Roadmap Evolution

- Phase 7 added 2026-08-19: Drop-Ship Order Automation — supplier order email, tracking write-back, exception handling, returns policy doc

### Pending Todos

Added 2026-12-09. Details in `.planning/todos/pending/`.

- [~] Free shipping on every order; price = 6× cost ($5 → $30) — live 2026-12-09; owner still sets the admin shipping rate and policy — [file](./todos/pending/2026-12-09-free-shipping-on-every-order.md)
- [x] Reprice the catalogue to match — pushed live 2026-12-09 — [file](./todos/pending/2026-12-09-reprice-catalogue.md)
- [~] Plan go-live for January 2027 — checklist in `LAUNCH-CHECKLIST.md`, target Mon Jan 11 — [file](./todos/pending/2026-12-09-go-live-january.md)
- [~] Valentine's Day collection and outfit posts — /collections/valentines live (21 products) and on the home page 2026-12-09; social posts and announcement bar remain, order-by Jan 31 — [file](./todos/pending/2026-12-09-valentines-day-collection.md)
- [~] Email agent that checks stock and forwards orders to the wholesaler — built and running in AWS Lambda every 15 min (`aws/README.md`), **rehearsal mode** (all mail to owner), refunds Cc Jim when live, stock feed fetched hourly from EM. Rehearsed #1009 through IONOS 2026-12-16. Owner confirmed 2026-12-17 the rehearsal mail landed in the inbox (not spam). **Not yet live:** EM agrees to ship-the-rest; owner turns off Shopify Flow; then `send_to: supplier` and a first real order end to end (Jim's Cc untested until then) — [file](./todos/pending/2026-12-09-email-order-agent.md)
- [~] Brand Ambassador page with affiliate signup and Gmail contact — live at /pages/brand-ambassadors 2026-12-09 (261209-amb); owner adds the Gmail in the theme editor — [file](./todos/pending/2026-12-09-brand-ambassador-page.md)
- [ ] 2027 Collection: 69 of 81 new styles not in EM's feed yet (pre-order, ship Jan). Rebuild `--catalogue 2027` once listed; photos from the public `em2027collection.zip`
- [ ] Shopify stock only syncs when `sync_stock.py` is run (last 2026-12-17). Optional: run it hourly in the Lambda after the feed refresh
- [ ] Valentine's: em-55069 sold out at EM (2026-12-17); swap it in /collections/valentines
- [ ] EM's feed is dated 2026-12-01, so the stale-stock alarm stays on. Ask EM how often it updates; raise the 48 h threshold to match
- [ ] **Review after go-live (first ~Feb 11 2027):** is the order agent's 15-minute schedule and AWS cost still right? Raise it with the owner at the start of sessions once live — [file](./todos/pending/2026-12-16-review-agent-schedule-and-cost.md)
