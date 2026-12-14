---
quick_id: 261210-oag
commit: 4f59d13
status: complete
completed: 2026-12-10
branch: feat/order-agent-dry-run
---

# Quick Task 261210-oag: Email order agent, dry-run MVP: Summary

## Built

- `data/suppliers/elegant-moments/order_agent.py`, phase 1 of `.planning/research/EMAIL-AGENT.md`:
  - **Shopify access.** Reuses `push_products.{load_env_file, mint_token, Admin, STORE}`, wrapped in
    `ReadOnlyAdmin`, which refuses any GraphQL document containing `mutation` before it reaches the
    network.
  - **Order selection.** The queue is `financial_status:paid -tag:em-sent -tag:em-hold -tag:em-error`.
    Orders that are cancelled, not PAID, or HIGH risk are skipped. `--order N` evaluates one order
    regardless of its tags and says whether a scheduled run would skip it.
  - **Stock check.**
    - SKU lookup: exact match first, then the `render_order.py` prefix fallback, which is flagged.
    - Holds on: unknown SKU, `DISCONTINUED=Yes`, or `QTY_AVAILABLE - --min-stock < qty`.
    - Also holds on a missing or mismatched `supplier_style` and on a missing address.
  - **SEND.** Renders the exact email (From/To/Cc/Subject/Message-ID/body) with
    `flow/render_order.line_item`, `flow/render_test.render` and the same Liquid template. The body
    is plain text, not the indented Flow-Markdown body.
  - **HOLD.**
    - Refund = line net after all discount allocations × short/qty, rounded half-up per line.
    - Tax is pro-rated from the line's tax lines and added only when `taxesIncluded` is false.
      Shipping is $0.
    - Also reports the full-order total.
    - Cross-checks against the read-only `Order.suggestedRefund`.
  - **Output.** Stdout report plus `out/agent/run-<ts>.json` / `.txt` (gitignored). The inventory age
    is printed and marked STALE after 48 h.
  - **Phase 2 stubs.** `send_supplier_email`, `tag_order` and `notify_owner_hold` raise
    `NotImplementedError` and are never called. Their docstrings give the phase 2 sequence: sending
    marker → SMTP → tag `em-sent` only after SMTP accepts. On failure: `em-error`, no auto retry.
  - **Self-test.** `--self-test` runs 29 offline checks.
- `data/suppliers/elegant-moments/README.md` has a new section, "Order agent (dry run)".

## Verification

```
$ python order_agent.py --self-test
...
29/29 passed            (exit 0)

$ python order_agent.py
inventory: 2572 SKUs, file modified 2026-08-18T20:07, 114.0 days old: STALE (older than 48h) ...
No orders matched. Nothing to do.
SUMMARY: 0 send, 0 hold, of 0 order(s) evaluated

$ python order_agent.py --order 1006
order #1006 not found. The app's read_orders scope only sees orders from the last 60 days; older ones need read_all_orders
```

- **Why #1006 is not found.** The app's granted scopes include `read_orders` but not
  `read_all_orders`, and `ordersCount(query:"status:any")` returns 0. Orders #1001 to #1006
  (2026-09) are outside the 60-day window.
- **The queries are still valid.** Shopify accepted the full `ORDERS_QUERY` field selection
  (`risk`, `discountedUnitPriceAfterAllDiscountsSet`, `discountAllocations`, `taxLines`,
  `variant.metafield`) and the `suggestedRefund` query with no schema errors on API 2025-10.
- **Offline replay on live catalogue data.** A fabricated order rendered a correct SEND email for
  `2990BP` (style 2990). A fabricated short order on `1791` (4 in stock, 5 ordered) gave HOLD with a
  $19.95 refund.
- **SKU matching.** All 1,522 variants in `out/live_variants_full.json` match a CSV SKU exactly:
  0 prefix fallbacks, 0 style mismatches. Merged plus-size variants such as `L1193X-1X` keep the
  supplier's own SKU.

## Left for phase 2

- Add the `read_all_orders` scope, or place a fresh test order, to run the live path end to end.
- SMTP send (IONOS), tagging with a separate write client, a sending marker / lock (concurrency 1),
  and the owner notice email.
- Turn off Flow's email action.
- Check that `orders(query:)` returns `test:true` orders, which is unverified because no orders are
  visible.
- Decide a policy for the stale feed (owner Q2), the default for `--min-stock` (Q4), and partial
  orders (Q3).
- Automate the stock feed.

## Live test (2026-12-10)

Two test orders created via Admin API `orderCreate` (`test: true`, bogus
gateway, no receipts, `inventoryBehaviour: BYPASS`, tagged `agent-test`):

| Order | Lines | Agent decision | Check |
|---|---|---|---|
| #1008 | 4445R-M ×1 | **SEND** — supplier email rendered: STYLE 4445 / Red / M / qty 1, ship-to correct | ✓ |
| #1009 | 4445R-M ×1, 1791 ×5, 10% code AGENTTEST10 | **HOLD** — 1791 short 1 (4 available, replenish 10/15/26); refund $26.96 | ✓ matches Shopify `suggestedRefund` $26.96 |

Finding: Shopify Flow tagged both orders `em-sent` within seconds of creation
(and emailed the owner's inbox), so the agent's default query skipped them;
they were evaluated with `--order`. **Before the agent goes live the Flow
"Send internal email" workflow must be turned off**, or Flow and the agent will
both claim every order.

## Policy change: ship the rest (2026-12-10)

Owner chose "ship what's in stock, refund the rest". Added decision **PARTIAL**:
supplier email carries in-stock lines at the available quantity; owner notice
lists the refund for the missing units; tag plan `em-sent` + `em-partial`.
HOLD remains for data problems and all-out-of-stock orders. Supplier template
wording changed to "ship the rest now ... do not back-order". Self-test 31/31.
Re-run on #1009: PARTIAL — 4445R-M ×1 and 1791 ×4 to the supplier, refund
$26.96 for 1 unit of 1791 (matches Shopify `suggestedRefund`).

## Phase 2: sending, behind a switch (2026-12-10)

`--send` added, gated by `agent.send_enabled` in order_config.json plus
IONOS_SMTP_USER/PASSWORD in .env. `send_to: "owner"` (default) is a rehearsal:
everything goes to the owner, nothing tagged. `send_to: "supplier"` is live.
Write client allows only `tagsAdd`. Order: marker → SMTP → tag. Crash mid-send
→ em-error + owner alert, never resend. Failed SMTP → em-error, no auto retry.
Lock file = one run at a time. Self-test 44/44 (fake SMTP + fake Shopify).
Local SMTP catcher run on #1009 (rehearsal): two emails to the owner (supplier
order with 4445 ×1 + 1791 ×4, refund notice $26.96); second run did not repeat.
Live mode with `--order 1009` refused to act (already em-sent). Not yet run
against real IONOS: needs the mailbox password.

## Real tagging + timer (2026-12-14)

- Real `tagsAdd` through the agent's TagOnlyAdmin on test order #1009: tag
  appeared; the client refused `tagsRemove`; cleanup removed the test tag.
- `--scheduled` mode: sends only if `agent.send_enabled`, otherwise dry run;
  no report file on an empty queue; prunes reports > 30 days.
- Windows task "VelvetTide Order Agent" runs `run_agent.ps1` every 15 min
  (logged-on user only). First run: exit 0, dry run, 0 orders (Flow still
  tags every paid order em-sent).
