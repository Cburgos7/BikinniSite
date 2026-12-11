# Drop-ship order forwarding — setup

Builds the outbound half of Phase 7: a paid, fraud-screened order is emailed to
Elegant Moments automatically, formatted for a human to key into their
order-entry screen.

Shopify Flow workflows can only be built in the admin UI — there is no API for
creating them — so steps 5–10 are yours. Everything that *could* be automated
already has been.

---

## What is already done

| Piece | State |
|---|---|
| `custom.supplier_style` variant metafield | **Created and populated on all 1,522 live variants**, admin access `PUBLIC_READ_WRITE` so Flow can read it |
| Email body template | `supplier-order-email.liquid` in this folder |
| Correctness tests | `render_test.py` — 51 checks, all passing (section `[2]` additionally needs the supplier fixtures, or it reports `SKIP`) |

### Proven end to end — orders #1001 to #1005 (2026-09-10)

Paid order → Flow → email at `chris.velvettide@premierle.com`, correctly
formatted, one field per line:

```
    ITEM 1
        STYLE ....... 2990
        COLOR ....... Baby Pink/Black
        SIZE ........ One size (no size option on this item)
        QTY ......... 1
        (our ref: Satin leg garters — Style 2990 / SKU 2990BP)
```

`2990` came from the variant metafield on a live order, which is the one thing
no offline test could establish — the SKU is `2990BP` and the `BP` is a colour
code, so any derivation would have ordered a style that does not exist.

Four findings from those five orders:

- **Flow renders the body as Markdown, not HTML.** Consecutive unindented lines
  reflow into a single paragraph — that is what collapsed the ITEMS block on
  #1001–#1003. `SHIP TO` survived throughout because it was the one block
  preceded by a blank line and indented four spaces, i.e. already a code block.
  `--flow-body` now indents the whole message. **Wrapping it in `<pre>` instead
  stopped delivery entirely** — do not reach for HTML here.
- **Metafield dot notation is rejected.** Loop over `li.variant.metafields` and
  match on namespace and key.
- **Index access is rejected.** `parts[0]` fails validation; the `variant.title`
  fallback was deleted rather than rewritten.
- **A risk assessment *does* run on test orders** (`riskLevel: NONE`,
  `provider: null` — Shopify's own), so `Order risk analyzed` fires normally.

### The outbound path is complete

Order **#1006** closed the last gap: Flow applied `em-sent` itself. The full
chain is now proven on live data —

```
Order risk analyzed  →  fully paid AND not already em-sent
                     →  Send internal email  (correctly formatted)
                     →  Add order tags: em-sent
```

`#1006  paid=True  tags=['em-sent']`, applied by the workflow rather than by
hand. The duplicate guard is live rather than decorative: a re-run of the same
order now fails the condition and cannot send twice.

### Still outstanding

- [ ] **Re-run the catalogue-wide style check first — it gates the switch below.**
      `render_test.py` section `[2]` reports `SKIP` unless
      `source/liveinventory.csv` and `out/live_variants_full.json` are present,
      and a clone without them proves only that the template is well-formed, not
      that the catalogue behind it is. It is the check that catches a variant
      added since the last backfill, which reaches the supplier as `DO NOT SHIP`:

      ```bash
      python scripts/backfill-supplier-style.py --apply
      python data/suppliers/elegant-moments/flow/render_order.py --refresh --sku 2990BP
      python data/suppliers/elegant-moments/flow/render_test.py   # expect no SKIP
      ```

- [ ] **Add `dropship@elegantmomentslingerie.com`** as a second comma-separated
      recipient in the email action's To field. Until this is done the orders
      only reach us. This is the switch that turns the automation on.
- [ ] Before real customers: **deactivate the Test payment gateway** and confirm
      a real payment provider is live. The store currently accepts only fake
      cards — every order #1001–#1006 is `test: true`.
- [ ] Authenticate `premierle.com` as a Shopify sender (CNAME + DMARC at IONOS).
      Mail currently goes out via `shopifyemail.com`; Flow gives no delivery
      receipt, so a filtered order fails silently.

Test orders #1001–#1006 can be left in place or archived; they are flagged
`test: true` and do not affect reporting.

| Question | Answer |
|---|---|
| Is Flow available on this store? | **Yes** — free, and available on Basic since Shopify extended it beyond higher tiers |
| Can it email a supplier at another company? | **Yes** — the documented limit is that the address can't be a *variable*; a static external address is fine |
| Can it also copy us? | **Yes** — comma-separate a second recipient. There is no Cc field |
| Can it read our style metafield? | **Yes, confirmed on #1001** — by looping over `li.variant.metafields`. Dot notation is rejected outright |
| Does the plan limit us? | Only `Send HTTP request` (Grow+). Not used here |

Re-run the backfill after every product import, or new variants arrive with no
style and their order lines will print `DO NOT SHIP`:

```bash
python scripts/backfill-supplier-style.py          # dry run
python scripts/backfill-supplier-style.py --apply
```

---

## The thing that nearly went wrong

The Phase 7 research concluded the supplier style could be derived from the SKU:
`sku | split: "-" | first`. Checked against the STYLE column of the supplier's
own `liveinventory.csv`, **that rule is wrong for 466 of our 1,522 live variants
(31%)**:

| SKU | derived | actual STYLE | |
|---|---|---|---|
| `L1249BL` | `L1249BL` | `L1249` | trailing colour code |
| `L2316P` | `L2316P` | `L2316` | |
| `L2316XP` | `L2316XP` | `L2316X` | the `X` **is** style, the `P` is not |
| `L1237SALE` | `L1237SALE` | `L1237` | |
| `82509` | `82509` | `85209` | the supplier's own transposition |

`L2316P → L2316` but `L2316XP → L2316X`. A trailing letter is sometimes part of
the style and sometimes a colour code, and nothing in the SKU says which.

The product title is no better: **220 of 673 titles name a style number that no
orderable variant actually has.** `"Leather heart pasties — Style L1263"` has
exactly one variant, and it is `L1263PU`.

So the style is carried as data, per variant, from the supplier's own column.
Nothing derives it. If you ever edit the email template, do not reintroduce a
derivation — run `render_test.py` and it will catch you.

---

## Build the workflow

### 1. Install Shopify Flow

Apps → search "Flow" → install. Free. **Confirmed available on this store's
Basic plan.**

> The research assumed an Advanced plan. This store is on **Basic**, which means
> Flow's `Send HTTP request` action is *not* available (Grow and up only). It
> makes no difference to this build — Stage 1 uses `Send internal email`, which
> Basic has — but it does rule out the Stage 1.5 "call our own endpoint" option
> if you ever want it. Upgrading to Grow would restore it.

### 2. Create the workflow

Flow → Create workflow.

### 3. Trigger: **Order risk analyzed**

Not `Order created`. Fraud analysis has not finished when an order is created,
and a fraudulent order that ships costs the refund *plus* goods *plus* the $3.50
drop-ship fee *plus* shipping *plus* the Shopify Payments fee, which is not
returned on a chargeback.

### 4. Conditions — all three must pass

| Condition | Why |
|---|---|
| `Order → Financial status` **is** `Paid` | The $3.50 fee and postage are unrecoverable if payment later fails |
| Risk assessment **is not** `High` | See above |
| **`None of`** `order / tags` **`Equal to`** `em-sent` | Duplicate guard — their PDF warns that duplicates get shipped and billed twice |

> ⚠️ **The list operator matters more than the comparison.** Flow offers `All
> of`, `At least one of` and `None of` for list fields, and they differ on an
> empty list:
>
> | Operator | Empty list |
> |---|---|
> | `All of` | true (vacuous) |
> | `At least one of` | **false** |
> | `None of` | true |
>
> `At least one of order/tags does not include em-sent` looks right and is
> wrong twice over. On an untagged order — which is *every* new order — there is
> no item to satisfy "at least one", so it evaluates false and **no email is ever
> sent**. And on `["em-sent", "vip"]` the tag `vip` does not include `em-sent`,
> so "at least one" is satisfied and a **duplicate goes out**, which is the exact
> thing the guard exists to prevent.
>
> Use `None of ... Equal to`. It is Shopify's documented idiom for an absent tag,
> and their reference warns that "a common mistake is to try to negate the
> operator by using is not equal to". `Equal to` also beats `Does not include`
> here because the latter is a substring test — a later tag such as
> `em-sent-retry` would match `em-sent` and silently block a legitimate send.
>
> **Enter the value as a plain chip, not in code mode.** The field has a `</>`
> toggle. In code mode the value renders as `["em-sent"]` and is compared as
> that literal string, brackets and quotes included, which never equals the tag
> `em-sent` — so `None of` is always true and the guard silently passes
> everything. The summary card must read `Tags is equal to em-sent`. If it shows
> brackets, it is wrong.

### Verifying the guard — the empty-tag test proves nothing

Testing against an untagged order cannot distinguish a working guard from a
broken one: with no tags, `None of` is vacuously true either way, so the
condition passes for the right reason and the wrong reason alike.

Tag a test order first, then test against it:

```bash
# adds em-sent to the most recent order
python - <<'EOF'
import os, sys
sys.path.insert(0, "data/suppliers/elegant-moments")
import push_products as pp
pp.load_env_file("data/suppliers/elegant-moments/.env")
a = pp.Admin(pp.STORE, pp.mint_token(pp.STORE, os.environ["SHOPIFY_CLIENT_ID"],
                                     os.environ["SHOPIFY_CLIENT_SECRET"]))
o = a.query('{ orders(first:1, sortKey:CREATED_AT, reverse:true, query:"status:any")'
            '{ nodes{ id name tags } } }')["orders"]["nodes"][0]
a.query('mutation($id: ID!, $tags: [String!]!){ tagsAdd(id: $id, tags: $tags)'
        '{ userErrors{ message } } }', {"id": o["id"], "tags": ["em-sent"]})
print(o["name"], "tagged em-sent")
EOF
```

The condition must then evaluate **False**. If it comes out True, the value is
in code mode — see above.

### A test run does not send anything

Shopify: *"Actions that change something outside the workflow run, such as Add
order tags or Send Internal Email, will not run"* in a test. Tests evaluate
conditions and render Liquid against **real store data**, but send no email and
write no tags.

So an empty inbox after a test is expected and means nothing. Read the
highlighted path and the condition's True/False branch instead — and use a real
order to confirm delivery.

> The risk condition's exact field name is unverified. Shopify moved from
> `OrderRiskLevel` to `RiskAssessmentResult` in 2024-04 and the Flow picker's
> current label is not documented. Find it in the condition picker under the
> `Order risk analyzed` trigger. **If you cannot find a risk field at all, do not
> skip this — instead add `Order → Risk level is not High` if offered, or hold
> the launch and ask.** Shipping unscreened orders is the expensive failure.

### 5. Action: **Send internal email**

- **To:** see the box below — **not the supplier on your first run**
- **Subject:** `Drop-ship order {{ order.name }} — Velvet Tide`
- **Body:** generate it, rather than copying by hand out of the template:

  ```bash
  python data/suppliers/elegant-moments/flow/render_order.py --flow-body
  ```

  That strips the documentation comments, inlines the account number, and
  leaves every other Liquid tag for Flow to evaluate.

> ### ⚠️ Point the first run at yourself
>
> Two variable paths in the body cannot be tested outside Flow:
> `li.variant.metafields.custom.supplier_style` and
> `li.variant.selectedOptions`. If either comes back empty, the email says
> `** MISSING — DO NOT SHIP THIS LINE **`.
>
> That is the template working as designed — a visible stall beats a wrong
> garment — but it is not what you want as your first ever contact with a
> supplier's order desk.
>
> So set **To:** to your own address alone for the first order:
>
> ```
> chris.velvettide@premierle.com
> ```
>
> Place a real order, read what arrives, and only then add
> `dropship@elegantmomentslingerie.com` as a second comma-separated recipient.
> If the first email is correct you can simply forward it — the supplier order
> still goes out the same day, and nothing is lost by checking first.

> **There is no Cc field on this action.** Shopify's reference documents `To`
> only. Use a second comma-separated recipient instead — "to send emails to
> multiple people, separate their email addresses with a comma" — which achieves
> the same thing. Your copy is what you paste tracking numbers from, so do not
> skip it.

> **The recipient must be typed literally, not built from a variable.** Shopify:
> *"You can't use variables to customize the email address to which the message
> is sent."* That restriction does not affect us — the supplier address never
> changes — but it does mean you cannot make the destination conditional later.
>
> Some summaries read that limitation as "internal email is staff-only". It is
> not. The constraint is on *variables*, not on the recipient's domain; a static
> external address is fine.

### 6. Fill in the account number

The body carries `{{ account }}` with a placeholder default, because **this repo
is public on GitHub** and the account number identifies us to Elegant Moments'
billing. Flow workflows are not stored in the repo, so type the number straight
into the action body there.

For manual sends, `render_order.py` reads it from `order_config.json`, which is
gitignored. Copy `order_config.example.json` if you need to recreate it.

### 6b. Set the sender address

Settings → Notifications → **sender email**. This is *not* settable through the
Admin API — `emailSenderConfiguration` does not exist on `Shop` — so it is a
manual change.

Target: `chris.velvettide@premierle.com`. The store is still on
`jcarlson2003@gmail.com` as of 2026-08-24.

**Then authenticate the domain, or the mail goes out looking borrowed.** DNS for
`premierle.com`, checked 2026-08-24:

| Record | Value | Verdict |
|---|---|---|
| MX | `mx00.ionos.com`, `mx01.ionos.com` | Real mailbox, hosted at IONOS |
| SPF | `v=spf1 include:_spf-us.ionos.com ~all` | Exists, but **does not include Shopify** |
| DMARC | `v=DMARC1; p=none;` | Exists — meets Shopify's minimum |

The good news is that this domain **can** be authenticated, which `gmail.com`
never could — you have DNS control at IONOS, since SPF and DMARC are already
set. Add Shopify's CNAME records (Settings → Notifications → authenticate) to
the IONOS DNS zone. Shopify's CNAMEs cover DKIM and SPF together.

Until that is done, Shopify sends on your behalf and the supplier sees the mail
as `via shopifyemail.com`. Replies still reach the sender address either way, so
tracking numbers are not at risk — but unauthenticated mail from a domain that
publishes SPF and DMARC is markedly more likely to be filtered, and **Flow's
email action returns no delivery receipt**. A filtered order is a silent one.

> ⚠️ **The sender address is store-wide, not Flow-only.** It is the From on
> customer order confirmations too. Customers will see `premierle.com` on mail
> from a shop called Velvet Tide — a mismatch worth a decision before launch.
> Related: task #13, the Soleil Noir / Velvet Tide brand split, and task #12,
> the personal Gmail still on the legal pages.

### 7. Action: **Add order tags** → `em-sent`

Must come *after* the email action. This is what the step 4 condition checks.

### 8. Turn the workflow on

### 9. Verify with one real order — do not skip this

`render_test.py` proves the formatting and the style logic. It **cannot** prove
that Flow exposes these two variable paths, because there is no way to test a
Flow workflow offline:

- `li.variant.metafields.custom.supplier_style`
- `li.variant.selectedOptions`

Both are assumptions. The template fails *loudly* rather than silently if either
comes back empty — a missing style prints `** MISSING — DO NOT SHIP THIS LINE **`
— but you want to find that out on a test order, not a customer's.

Place a real order (this doubles as task #5, confirming payments work), let the
workflow fire, and check the Cc copy:

- [ ] Every `STYLE` line shows a style number, none show `MISSING`
- [ ] `COLOR` and `SIZE` are populated and not merged into one field
- [ ] Order at least one plus-size item and check its style ends in `X`
- [ ] Line breaks survived. **Order #1001 proved they do not by default** —
      Flow renders the body as *Markdown*, so consecutive unindented lines
      reflow into one paragraph and the whole ITEMS block arrived on one line.
      `--flow-body` now indents every line by four spaces, which makes the
      message a code block and holds the newlines. Regenerate and repaste if
      your body predates 2026-09-10.
      **Do not reach for `<pre>` or `| escape`** — an earlier attempt wrapped
      the body in `<pre>` and the email stopped arriving at all, and escaping
      inside a code block would print `Vinyl &amp; Velour` to the supplier
- [ ] The order picked up the `em-sent` tag
- [ ] Refund the test order — and **untick restock**. Shopify inventory here is
      a supplier snapshot, not stock we hold; restocking oversells the item

### 10. Add a non-reply alarm

Elegant Moments ships in 24–48h **Monday to Friday**. A Friday evening order has
no reply until Tuesday, and Flow's `Send internal email` returns no delivery
receipt — a dropped order email is silent, and a paid order can sit unshipped
for days.

Second workflow: `Scheduled time` (daily) → `Get order data` → for orders tagged
`em-sent`, unfulfilled, and older than 72 hours → send yourself an email.

---

## What this does not cover

**Tracking back to the customer is manual.** Elegant Moments emails a tracking
number to the Cc mailbox; you paste it into the order's fulfilment dialog in
Shopify admin. Roughly 45 seconds per order. Do not build a parser until you have
20+ real tracking emails to write one against — the format is undocumented and
nobody has seen it yet.

When you do fulfil, Shopify's own notification handles the customer email —
just make sure **notify customer** stays ticked. It defaults to off in the API
and that failure is silent.

**Returns are still unresolved (task #8).** Parcels carry Elegant Moments'
warehouse as the return address, so a "return to sender" ships your goods to a
company with no agreement to credit you. That is a commercial conversation, not
an engineering one, and it blocks the refund policy.

**Out-of-stock handling: ship the rest, refund the missing items** (owner
decision 2026-12-10). The email above tells them to ship what they have and
never back-order or send the missing items later — a second shipment would mean
paying the $3.50 fee twice. We refund the customer for what did not ship. The FTC Mail Order Rule gives you
30 days to ship or you must offer a refund — so do not let an out-of-stock reply
sit.
