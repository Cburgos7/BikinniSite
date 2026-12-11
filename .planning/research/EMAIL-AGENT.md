# Email Order Agent — Design

**Researched:** 2026-12-09 · **Status:** proposal, nothing built · **Scope:** Elegant Moments (EM) drop-ship orders only

The owner wants something in the middle of the order pipeline. It picks up each paid order, checks that
EM has every line in stock, and then does one of two things: forwards the order to
`dropship@elegantmomentslingerie.com`, or holds it and tells the owner which items are out and how
much to refund.

## TL;DR — recommendation

1. **Plain code, not an LLM.** We generate the order email ourselves. Parsing it, checking stock and
   working out a refund are all deterministic. An LLM is optional and only useful later, for reading
   EM's free-text replies (§4).
2. **Trigger: poll the Shopify Admin API on a schedule, not the IONOS inbox.** The order email
   carries no prices (see `supplier-order-email.liquid`), so the agent has to call the Admin API to
   work out a refund and to write the `em-sent` tag. Once it is calling the API anyway, the inbox is
   an extra hop that adds nothing. IMAP stays as a fallback design (§1).
3. **Send via IONOS SMTP from `chris.velvettide@premierle.com`**, To: supplier, Cc: owner. This
   replaces Flow's `Send internal email`, which gives no delivery receipt.
4. **Host: AWS Lambda + EventBridge Scheduler, every 10 min, ~$0/mo.** The runner-up is Windows Task
   Scheduler on the owner's PC, which also costs $0 but stops whenever the PC is off.
5. **The biggest unknown is stock freshness.** `liveinventory.csv` is downloaded by hand. The local
   copy is dated **2026-08-18**, almost 4 months old. Until a programmatic feed exists, the stock
   check is advisory and EM remains the real check (§2).

---

## 1. Trigger options

What exists today (`flow/SETUP.md`):

- Flow `Order risk analyzed` → paid AND risk not High AND `None of tags = em-sent` → `Send internal email`
  to our IONOS mailbox only → tag `em-sent`.
- The store is on **Basic**.

| | (a) IMAP poll of IONOS inbox | (b) Flow `Send HTTP request` / webhook push | (c) **Scheduled Admin API poll** *(recommended)* |
|---|---|---|---|
| How | Flow keeps emailing us. Agent reads new mail over IMAP, parses the template, sends via SMTP | Shopify calls our HTTPS endpoint per order | Every N min: `orders(query:"financial_status:paid -tag:em-sent -tag:em-hold")`, then check risk and process each |
| Plan fit | Works on Basic | **Flow HTTP needs Grow/Advanced/Plus** [1]. An app webhook (`webhookSubscriptionCreate`) works on Basic | Works on Basic, using the existing custom app and client credentials |
| Data | Text only: style, colour, size, qty, address. **No prices**, so it still needs the API for the refund and the tag | Full order JSON | Full order, including discount allocations and the risk assessment |
| Reliability | Depends on Flow email delivery (no receipt) plus IMAP plus parsing. A mail filtered to spam goes silently missing | Shopify retries 8× over 4 h, then **deletes the subscription** [2]. Needs a public endpoint that is always up | Self-healing. If the agent is down, the next run picks up every untagged paid order. No inbound endpoint |
| Duplicate risk | Medium. Re-reading a message, or Flow re-firing, means dedupe has to key on the order name and the Shopify tag | Higher. Shopify can deliver the same webhook more than once [2], and Flow HTTP retries 5xx for up to 24 h [1]. That is the documented "Pitfall 4" in 07-RESEARCH | Low. The `em-sent` tag is the queue state, and one run processes one order at a time |
| Effort | Medium: IMAP plus a parser plus the Admin API anyway | Medium-high: HMAC verification, hosting, idempotency store | **Lowest**: one script, reusing `push_products.Admin` and `mint_token` |
| Latency | Minutes | Seconds | ≤ poll interval (10 min is fine, since EM ships in 24–48 h) |

**Why not (a), even though it matches the owner's mental model:** the mailbox would become a fragile
copy of data that Shopify already holds, and the agent would need Shopify credentials anyway to work
out the refund and to tag the order. Keep the IONOS mailbox as the **human-readable audit trail**:
the owner is Cc'd on every supplier email and receives every hold notice.

**Verified connection details:**

- IONOS IMAP: `imap.ionos.com:993` SSL/TLS
- IONOS SMTP: `smtp.ionos.com:465` SSL/TLS, or `587` STARTTLS
- The username is the full address, and SMTP auth is required.
- IONOS allows only sender addresses on the same domain as the mailbox [3].

Sending through IONOS SMTP from `premierle.com` also fixes the "via shopifyemail.com" problem noted
in SETUP.md 6b, because IONOS SPF already covers this path.

**Flow changes if (c) is adopted:**

- Turn off the Flow email-and-tag workflow, or retarget it to tag `em-queued` only, so that Flow and
  the agent cannot both send.
- `em-sent` then means "the supplier email was accepted by SMTP", which is the honest meaning of the
  tag.

## 2. Stock source

| Source | Freshness | Automatable? |
|---|---|---|
| `liveinventory.csv` from `b2b.elegantmoments.com` → My account → Downloads (README) | Only as fresh as the last manual download. **Local copy: 2026-08-18.** How often EM regenerates the file is **unknown** | **Unknown.** No documented URL, FTP or API. 07-RESEARCH says "no supplier API". Third-party integrators (Inventory Source, Flxpoint) advertise EM feeds, but Flxpoint lists EM as "request-only" [4][5], which suggests EM *can* provide a feed to partners. Scripting the logged-in B2B site (cookie or session replay) is possible in principle, but brittle and possibly against their terms. **Ask EM first** |
| Shopify inventory (`push_products.py --inventory-only`) | Built from the same CSV, then decremented by our own sales. **Never fresher than the CSV** | Yes, but it is a copy of the same stale data |
| EM itself (OOS reply email) | Ground truth, after the fact | Only by reading replies (§4) |

Columns the agent uses:

- `SKU`
- `QTY_AVAILABLE`
- `DISCONTINUED`
- `REPLENISH_DATE` (present in the feed, useful in hold notices)

Use the same lookup that `render_order.py` uses, `inventory.get(sku) or inventory.get(sku.split("-")[0])`,
so the agent and the renderer cannot disagree.

**Honest framing:** with a manual feed, the pre-check catches *discontinued* and *long-sold-out*
items. It does not reliably catch a unit that sold yesterday, because 498 rows hold fewer than 10 units.

Rules:

- Stamp the feed's download time (file mtime, or a sidecar `fetched_at`).
- If the feed is **older than 48 h**, the agent still decides, but marks every decision `stock: STALE`
  in the owner notice.
- Whether stale data should block sending is owner question Q2.

## 3. Decision logic

```
for order in paid, risk != HIGH, not tagged em-sent / em-hold / em-error:
    lines = order.lineItems (sku, qty, supplier_style metafield)
    if any line has no supplier_style -> HOLD reason=MISSING_STYLE   (never send DO-NOT-SHIP to EM)
    for each line: row = inventory[sku]
        OOS if row missing, DISCONTINUED == "Yes", or QTY_AVAILABLE < qty (+ buffer, default 0)
    if no OOS lines:
        body = render template (same text Flow produced; port the Liquid to Python/Jinja once)
        smtp.send(To=dropship@, Cc=owner, Message-ID=<order-gid@premierle.com>)
        on SMTP 250 -> tagsAdd em-sent            # tag ONLY after accepted send
        on failure -> tagsAdd em-error, alert owner, do NOT retry automatically
    else:
        refund = suggestedRefund(order, OOS lines)  # Shopify computes discounts + tax
        tagsAdd em-hold; email owner: OOS items, qty, refund amount, replenish date, stock age
```

**Refund amount.** Do not compute it by hand. The amount needs per-line prices *after* both line-level
and order-level discount allocations, plus the tax on those lines, plus any shipping. Shipping is
currently free, so it is $0 unless the whole order is cancelled. Shopify's `Order.suggestedRefund`
does exactly this calculation. Cross-check it against
`originalTotal − Σ discountAllocations + taxLines` and alert on any mismatch.

The notice reports two figures:

- the partial amount (OOS lines only)
- the full-order amount, in case the owner chooses to cancel

**The agent never issues refunds itself.** Moving money stays with the owner, using `refundCreate`
with `@idempotent` and restock **off** (07-RESEARCH Pitfall 6).

**Duplicate guard:**

- `em-sent` is applied only after SMTP accepts the message.
- The agent runs with **concurrency 1**: Lambda reserved concurrency 1, or a lock file on the PC.
- If the process crashes *between* the send and the tag, the next run could send a second time. To
  close that gap:
  - write a local or DynamoDB "sending" marker keyed by order GID before sending, and refuse to
    send while one exists;
  - a marker that exists without the tag means "unknown". Tag the order `em-error` and ask the owner.
- Every send also carries the order number and a stable `Message-ID`, so the weekly card
  reconciliation can spot any duplicate that does get through.

**Decided 2026-12-10: ship the rest, refund the missing items.** On a stock shortage the agent
sends the supplier only what is in stock (decision PARTIAL) and tells the owner the refund owed for
the rest. The supplier email says never to back-order or send missing items later, so there is one
shipment and one $3.50 fee. Data problems (unknown SKU, style mismatch, missing address) and orders
where nothing is in stock still HOLD the whole order for the owner. The agent never refunds itself.

## 4. Is an LLM needed?

**Not for the core path.** Every input to the core path is structured: Shopify JSON, a CSV, and a
template we wrote ourselves. An LLM would add cost, nondeterminism and a new failure mode to a path
that moves money and goods.

Where an LLM does add value (Phase 3, optional):

- **Classifying EM's reply emails** in the IONOS inbox:
  - tracking number
  - OOS / backorder notice (with which styles)
  - invoice
  - other

  The format is undocumented, and 07-RESEARCH says to wait for about 20 real examples first. The
  LLM's output would be structured (JSON schema) and would only **propose** actions: tag the order,
  draft a note to the owner. It never sends anything to EM or the customer, and never refunds.
- **Drafting the customer apology / refund email** for the owner to approve.

Model: default `claude-opus-5-5` ($4 / $20 per MTok). A reply email is roughly 2K tokens in and 300
out, about $0.015 each, which is negligible at this volume. `claude-haiku-5-5` ($0.10 / $0.50) is the
cheaper option if the owner prefers it. Credentials go in the host's secret store, never in this
public repo.

## 5. Hosting and cost

| Option | Monthly cost | Pros | Cons |
|---|---|---|---|
| **AWS Lambda + EventBridge Scheduler (every 10 min)** | **~$0.** About 4.3K invocations/mo, far inside the free tier. Secrets Manager ~$0.40/secret, or use SSM Parameter Store standard (free) | Always on, built-in retries and logs, CloudWatch alarm on errors | One-time AWS setup |
| Owner's PC: Windows Task Scheduler | $0 | Simplest. Reuses the repo's Python and `.env` | Stops when the PC sleeps or is off. Weekend orders wait (EM doesn't ship weekends anyway) |
| Vercel Cron | Hobby: **once per day only** [6]. Pro: $20/mo for per-minute | Same vendor if the site moves there | Hobby is too infrequent. Pro is overkill for one job |
| GitHub Actions cron | $0 | Easy | **Repo is public.** Run logs would sit next to customer names and addresses. Avoid |

**Recommendation for a one-person business:**

- Build and run it on the PC first (MVP, dry-run).
- Move the same script to Lambda before turning on real sends, so orders never wait on a sleeping PC.

## 6. Failure handling and alerting

| Failure | Behaviour | How the owner hears |
|---|---|---|
| Agent down or PC off | Nothing is lost. Untagged paid orders wait for the next run | **Dead-man check:** a separate daily Flow (or the existing SETUP.md step 10 alarm) emails the owner if any paid order is older than 2 h without `em-sent` / `em-hold` |
| SMTP rejects or times out | No tag. `em-error` plus alert. No automatic retry, because of duplicate risk | Email to the owner. If SMTP itself is down, the alert path also fails, so add a second channel: SNS SMS, or Lambda error → CloudWatch alarm → SMS/email |
| SMTP accepts but EM never acts | Out of the agent's reach | Existing 72 h "em-sent and unfulfilled" alarm (SETUP.md step 10) |
| Stock data stale (> 48 h) | Decision still made, flagged STALE in every notice. Daily nag to refresh the feed | Email |
| SKU not in feed / style metafield missing | HOLD, never guess | Email naming the SKU |
| Shopify API error or token mint failure | Run aborts, nothing is sent | After 3 consecutive failed runs → alert |
| Crash between send and tag | Sending marker → `em-error` → human decides | Email |

## 7. Phased build plan

1. **MVP: dry-run (≈1 day).**
   - `order_agent.py`: Admin API poll, CSV stock check, and a decision written to a log.
   - Emails the *owner only* with "would send" / "would hold (refund $X)".
   - Runs on the PC alongside the existing Flow.
   - Compare its output against real orders for one to two weeks.
2. **Live send.**
   - Port the Liquid template to Python. Reuse the `render_test.py` checks against the new renderer.
   - Send through IONOS SMTP, To: EM, Cc: owner. Tag after send.
   - Disable the Flow email action. Add the sending marker and the dead-man alarm.
   - Move to Lambda.
3. **Stock feed automation**, depending on EM's answer to Q1:
   - scheduled fetch plus a freshness stamp;
   - also run `push_products.py --inventory-only` so the storefront stops overselling.
4. **Optional LLM reply reader (IMAP).**
   - Classifies EM replies, extracts tracking numbers, and proposes fulfilment or a hold to the owner.
   - Only after about 20 real replies have been collected.

## Open questions (owner only)

1. **Will EM give us a direct inventory feed?** A stable URL, FTP or emailed file, and how often it
   regenerates. This is the deciding question for whether the stock check is real or advisory.
2. **When stock data is stale, should the agent still send** (EM is the final check anyway) **or hold
   everything for a manual look?**
3. ~~Partial OOS: hold or ship the rest?~~ **Decided 2026-12-10: ship the rest, refund the missing
   items.** Refunds stay manual (agent notifies only).
4. **Safety buffer:** treat `QTY_AVAILABLE` ≤ N as out of stock? N = 0 is the default; 2 would absorb
   snapshot lag.
5. **Hosting:** is an AWS account acceptable, or should it stay on the PC? Is the PC on during business
   hours?
6. **Alert channel** besides email (SMS / phone push) for when IONOS itself is the thing that is broken.
7. **Sender identity:** confirm `chris.velvettide@premierle.com` as the From for supplier mail, and
   confirm Reply-To so that EM's OOS and tracking replies land there.

## Sources

1. Shopify Flow — Send HTTP request (plans, 24 h retry): https://help.shopify.com/en/manual/shopify-flow/reference/actions/send-http-request
2. Shopify webhooks over HTTPS (8 retries / 4 h, subscription deletion, `X-Shopify-Webhook-Id` dedupe, HMAC): https://shopify.dev/docs/apps/build/webhooks/subscribe/https
3. IONOS mail server details (IMAP 993, SMTP 465/587, same-domain sender rule): https://www.ionos.com/help/email/general-topics/ionos-mail-server-details-for-imap-pop3-and-smtp/ and https://www.ionos.com/help/email/general-topics/settings-for-your-email-programs-imap-pop3/
4. Inventory Source — Elegant Moments: https://www.inventorysource.com/dropshippers/elegant-moments
5. Flxpoint — Elegant Moments as Source ("request-only"): https://support.flxpoint.com/en_US/other-source-integrations/elegant-moments-as-source
6. Vercel cron usage and pricing (Hobby = once per day): https://vercel.com/docs/cron-jobs/usage-and-pricing
7. Internal: `data/suppliers/elegant-moments/{README.md, flow/SETUP.md, flow/render_order.py, flow/supplier-order-email.liquid}`, `.planning/phases/07-*/07-RESEARCH.md`, `.planning/research/POLICIES.md`, `REFERRALS.md`

*Unverified (check before building): the exact field shape of `Order.suggestedRefund` in API version
2026-04, and Lambda/Secrets Manager prices. Both were quoted from general knowledge, not fetched this session.*
