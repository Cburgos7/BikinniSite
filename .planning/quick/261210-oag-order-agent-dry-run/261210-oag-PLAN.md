---
quick_id: 261210-oag
mode: quick
created: 2026-12-10
branch: feat/order-agent-dry-run
---

# Quick Task 261210-oag: Email order agent, dry-run MVP

Phase 1 of `.planning/research/EMAIL-AGENT.md` §7. Poll Shopify for paid orders that are not yet
`em-sent` / `em-hold` / `em-error`, check each line against `liveinventory.csv`, and decide SEND or
HOLD. **Dry-run only**: there is no live mode, no SMTP, no tagging, no refunds, no GraphQL mutation.

## Task 1: `data/suppliers/elegant-moments/order_agent.py`

- Reuse `push_products.{load_env_file, mint_token, Admin, STORE}`. Wrap `Admin` in a read-only guard
  that refuses any document containing a `mutation` operation.
- Fetch: `financial_status:paid -tag:em-sent -tag:em-hold -tag:em-error`, or `--order N` for one
  order regardless of tags.
- Stock check per line (§3): the SKU lookup is the same as `render_order.py` (exact, then the
  `split("-")[0]` fallback, flagged). Not confirmed if the row is missing, `DISCONTINUED=Yes`, or
  `QTY_AVAILABLE - min_stock < qty`. A missing `supplier_style`, or one that disagrees with the CSV
  STYLE, also holds the order (it is a data problem, not a refund).
- SEND renders the exact email through `flow/render_order.line_item` and `flow/render_test.render`
  (the same template and code path as a manual send).
- HOLD lists the short lines, with refund = line net after all discount allocations × short/qty, plus
  pro-rata line tax when taxes are not included. Shipping is $0. Cross-check against Shopify's
  read-only `Order.suggestedRefund` when online.
- Report the age of the inventory feed. Mark STALE when it is older than 48 h.
- Write stdout plus `out/agent/run-<ts>.json` and `.txt`.
- TODO stubs: SMTP send, then `tagsAdd em-sent` only after SMTP accepts; a sending marker;
  `em-hold` / `em-error` tagging.
- `--self-test`: offline, with fabricated orders covering SEND, HOLD on short qty, discontinued,
  unknown SKU, and a discount-proportional refund.

## Task 2: README section "Order agent (dry run)"

## Verify

- `python order_agent.py --self-test` passes.
- `python order_agent.py --order 1006` and `python order_agent.py` both run against the live store,
  read-only.
