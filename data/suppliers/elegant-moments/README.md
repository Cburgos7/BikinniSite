# Elegant Moments → Shopify import

Turns the Elegant Moments B2B wholesale exports into a Shopify product import CSV
for `velvet-tide-2.myshopify.com`.

## ⚠ Supplier data is not committed

`source/` and `out/` are gitignored. **This repo is public**, and the Elegant
Moments licence (the `Information` sheet of the descriptions workbook) states the
data is *"for your sole use as an Elegant Moments wholesale customer. Do not
distribute or redistribute this information without prior written consent."*
The price lists are also our cost basis. Never commit them.

The licence also requires their name to appear in advertising content, which is
why every product body carries a `Brand: Elegant Moments` line and `Vendor` is set
to `Elegant Moments`. Do not strip these. Images may not be distorted or
recropped in a way that changes model proportions.

## Source files

Download from `b2b.elegantmoments.com` → My account → Downloads, into `source/`:

| File | What it gives us |
|---|---|
| `liveinventory.csv` | Live stock and wholesale cost for **every** catalogue. **Required.** Its `DESCRIPTION` column is truncated to 30 chars and unusable as copy. |
| `2026_Collection_Descriptions.xlsx` | Real product copy, fabric, country of origin, weight, categories, image filenames. |
| `2026-2027_Vivace_Descriptions.xlsx` | Same, for the Vivace catalogue (incl. swimwear). |
| `2026_Holiday_Descriptions.xlsx` | Same, for the Holiday catalogue. |
| `2025-2026_Hosiery_Descriptions.xls` | Same, for hosiery. Legacy binary `.xls` — needs `xlrd`. |
| `*_Price_List.xlsx` | Reference only — prices reconcile with the inventory feed (2026: 436/448 exact; Vivace: 169/172 exact). The inventory feed is the cost basis, since it is the one that moves. |
| `DROPSHIPINFORMATION.pdf` | Reference only. |

Descriptions join to inventory on `STYLE` ↔ `Style`.

## Catalogues

Each supplier release is a **catalogue**: the same layout with different sheet
names, a `Size`/`Sizes` spelling difference, a different number of `Image N`
columns, and a different plus-size style suffix. They are described by the
`CATALOGUES` table at the top of `build_import.py` — adding one is a config
entry, not a new code path.

| Catalogue | Workbook | Sheets | Image cols | Plus suffix | Output |
|---|---|---|---|---|---|
| `2026` (default) | `2026_Collection_Descriptions.xlsx` | Lingerie, Leather, Vinyl, Costumes, Hosiery Items | 1–4 | `X` (11022 / 11022X) | `out/` |
| `vivace` | `2026-2027_Vivace_Descriptions.xlsx` | Swimwear, Vivace, Panties, Menswear | 1–8 | `Q` (8590 / 8590Q) | `out/vivace/` |
| `holiday` | `2026_Holiday_Descriptions.xlsx` | 2026 Holiday | 1–4 | `Q`, `X` | `out/holiday/` |
| `hosiery` | `2025-2026_Hosiery_Descriptions.xls` | 2025-2026 Hosiery | 1–3 | `Q`, `X` | `out/hosiery/` |
| `2027` | `2027_Collection_Descriptions.xlsx` | Lingerie, Leather, Vinyl, Costumes, Hosiery Items | 1–4 | `X` | `out/2027/` |

`2027` (added 2026-12-17) is the 2026 Collection's successor: 379 of its 460 styles
are 2026 carry-overs, which `follows` leaves to the earlier builds. Of its 81 new
styles only 12 were in the stock feed (pre-order, shipping January), and all 12
are also in the Holiday/Vivace workbooks, so the 2027 build currently writes 0
products. Rebuild it once the feed lists the new styles; photos come from
`em2027collection.zip` (public link in the *Catalog Images* PDF).

Workbooks overlap — 14 of Holiday's sellable styles are already carried by the
2026 and Vivace releases. Each catalogue's `follows` list names the ones imported
before it, and those styles are left to whichever catalogue shipped them first,
so nothing collides on the `em-<style>` product handle.

## Running it

```bash
python -m pip install openpyxl xlrd     # xlrd only for the legacy .xls
python build_import.py                  # the 2026 collection
python build_import.py --catalogue vivace
```

Options:

| Flag | Default | Notes |
|---|---|---|
| `--catalogue` | `2026` | Which workbook to build. |
| `--markup` | `6` | Retail = wholesale × markup, rounded to nearest `.95`. |
| `--price-floor` | `29.95` | Minimum retail price. Every order ships free, so the floor keeps the cheapest items profitable after postage. `0` disables. |
| `--image-base` | *(empty)* | Base URL for product images. While empty, `Image Src` is left blank. |
| `--status` | `draft` | Products import unpublished so you can review before they go live. |
| `--out` | *(catalogue's out dir)* | Output path. |
| `--no-follows` | off | Do not skip styles owned by an earlier catalogue. |

## Current output

| Catalogue | Products | Variants | Units | Notes |
|---|---|---|---|---|
| `2026` | 330 | 1,004 | | live |
| `vivace` | 154 | 215 | 80,404 | 38 of them swimwear |
| `holiday` | 9 | 28 | | no images shipped yet |
| `hosiery` | 180 | 275 | | no images shipped yet |

From 1,539 sellable inventory rows; discontinued styles (875 rows) and zero-stock
rows (251) are filtered out. With all four catalogues loaded, only **14** sellable
styles still have no matching copy.

### Merged plus sizes

Elegant Moments splits sizing across two styles — `11022` (S–XL) and `11022X`
(1X–4X). Left alone that lists the same garment twice and sends plus shoppers to a
separate page. The builder folds each plus style into its parent, so one product
carries the full range. The suffix differs by catalogue: the 2026 collection uses
`X`, while Vivace and Holiday use `Q` for Queen (`8590` = O/S, `8590Q` = Q/S).

66 of 67 pairs merged in the 2026 catalogue, taking 396 products down to 330;
13 pairs in Vivace; 4 in Holiday; 46 in hosiery. Variant count is unchanged —
nothing is dropped. Supplier SKUs stay distinct per size (`11022-L`,
`11022X-1X`) so drop-ship order entry still identifies the right style, and both
styles are tagged (`em-style-11022`, `em-style-11022X`) plus an `Extended Sizing`
tag for collection filtering. Plus sizes keep their own price, since they cost
about $1 more wholesale.

The one pair left unmerged, `L9859`/`L9859X`, both stock `Q/S` — merging would
create a duplicate Color+Size pair, which Shopify rejects. The builder detects any
such size overlap and skips the merge rather than producing an invalid product.

Pass `--no-merge-plus` to keep the supplier's split structure.

## Images

The *Catalog Images – Download Links* PDF only links four collection ZIPs — there
are **no per-image URLs**, so the Shopify CSV importer (which fetches `Image Src`
over HTTP) cannot be used for images. We upload the bytes ourselves instead.

Extract the collection ZIP, then:

```bash
python prepare_images.py --src /path/to/extracted/Items
python prepare_images.py --catalogue vivace --src /path/to/vivace/Items
```

The supplier ships ~1200×1800 JPEGs at very low compression. Re-encoding at
quality 82 keeps identical pixel dimensions and cuts the payload ~5×. Dimensions
are never altered — the licence forbids modifying images in a way that distorts
proportions. Shopify re-encodes and serves responsive derivatives from its CDN
regardless.

The source tree is searched **recursively**. The 2026 ZIP was flat; the Vivace
ZIP splits its files across `1200pxw/` and `Editorials/` while the workbook still
references bare filenames.

| Catalogue | Referenced | Present | Converted |
|---|---|---|---|
| `2026` | 784 | 783 | 448 MB → 81 MB. `l1127_b.jpg` absent from the ZIP. |
| `vivace` | 492 | 491 | 343 MB → 57 MB. `8005_b.jpg` absent; that product keeps its front shot. |
| `holiday` | 85 | 57 | those 57 belong to styles already live from the 2026 collection; the Holiday image ZIP has not been downloaded. |
| `hosiery` | 597 | 12 | the hosiery image ZIP has not been downloaded. |

Vivace swim styles carry editorial/lifestyle shots as well as front and back,
which is why that layout runs to `Image 8`. Front (`_f`) shots stay in position 1
regardless.

## Pushing to Shopify

Create a `.env` beside the scripts (gitignored — never commit it):

```
SHOPIFY_CLIENT_ID=...
SHOPIFY_CLIENT_SECRET=...
```

Both come from **dev.shopify.com → Apps → Velvet tide → Client credentials**. The
store admin's Apps page shows permissions but never reveals credentials.

```bash
python push_products.py --dry-run          # inspect a payload, no API calls
python push_products.py --limit 1          # smoke-test one product end to end
python push_products.py                    # full run
python push_products.py --inventory-only   # backfill stock on existing products
python push_products.py --publish          # set ACTIVE + publish to Online Store

# a non-default catalogue:
python push_products.py --out-dir out/vivace --limit 1
```

`--out-dir` points at a catalogue's build directory (`shopify_products.csv`,
`image_manifest.json`, `images/`); it defaults to `out/`, the 2026 collection.

Creates each product through the GraphQL Admin API as **draft**, then stages and
attaches its images. Re-running skips products whose handle already exists, so an
interrupted run can simply be restarted.

`--publish` is a separate pass. It leaves any product with no image as a draft —
an empty card on a collection grid looks broken, and those products have no photo
only because the supplier has not shipped one yet. `--publish-without-images`
overrides that.

## Collections

```bash
python sync_collections.py --dry-run
python sync_collections.py
```

Products land tagged by supplier category; the theme's navigation points at
specific collection handles. `COLLECTION_TAGS` maps tags → collection, with an
`exclude` list (Vivace ships men's thongs and briefs, which match the garment
tags but do not belong in a women's lingerie collection).

`RENAMED_FROM` handles storefront renames: `swimwear` was originally built as
`bikinis`, so the existing collection is renamed in place — handle and title —
with `redirectNewHandle` set, rather than leaving an empty duplicate behind.
Missing collections are created.

### Required scopes

| Scope | Needed for |
|---|---|
| `write_products` | creating products and variants |
| `write_files` | uploading images (already granted) |
| `read_locations`, `write_inventory` | setting stock levels |

Without location access the push still runs, but every variant lands at zero
stock; `--inventory-only` backfills once the scope is added. Scope changes need a
new app version released **and** the install re-approved in the store admin — a
new version alone does not grant them.

## Known gaps

**1. Size range is S–4X, not XXS–3XL.** There is no XXS or XS anywhere in the
inventory feed. Note `O/S` fits roughly dress 2–12 and `Q/S` roughly 14–18 per the
supplier size chart. Brand copy promising XXS is not supportable on this supplier.

**1a. Swimwear is effectively One Size.** 37 of the 38 sellable Vivace swim
styles stock only `O/S` (≈ dress 2–12); the 38th (`11025`) is S/M + L/XL. There
is **no Q/S, 1X–4X or any plus swim** in the feed at all. The storefront's
inclusive S–4X positioning holds for lingerie but not for swim, and the swim PDPs
will show a single size option. Either a second swim supplier or softened
category copy is needed.

**2. Fulfilment is manual.** Per the drop-ship sheet there is no API — orders go by
email to `dropship@elegantmomentslingerie.com`, one order per email, with a $3.50
per-order fee (not per item) and blind packaging. Someone re-keys every order.

## Refreshing

Inventory moves constantly. The order agent's Lambda keeps the feed fresh in S3
(`aws/README.md`). To push stock levels into Shopify:

```bash
python sync_stock.py --dry-run   # what would change, which products sell out
python sync_stock.py             # every EM variant := feed QTY (0 if discontinued/absent)
```

Use `sync_stock.py`, not `push_products.py --inventory-only`: the builds drop
sold-out rows, so `--inventory-only` never zeroes them and they stay buyable.
New products and price changes come from rebuilding each catalogue against the
fresh feed, then `push_products.py --out-dir <dir>` (creates only handles not yet
in the store) and `--update-prices`. Watch for plus-size handles (`em-1496q`)
whose regular-size parent is sold out: they rebuild as separate products but
belong to the existing listing, so do not create them.

The feed has typos: `44243X-2X` is listed with SIZE `1X` (fixed by hand when
pushing em-44243 on 2026-12-17).

## Order agent (dry run)

`order_agent.py` is phase 1 of `.planning/research/EMAIL-AGENT.md`. It reads paid
orders not yet tagged `em-sent` / `em-hold` / `em-error`, checks every line against
`source/liveinventory.csv`, and reports one of two decisions:

- **SEND**: prints the exact supplier email (From, To, Cc, Subject and body). The body
  is rendered through `flow/render_order.py`'s line builder and the same
  `supplier-order-email.liquid` template.
- **PARTIAL** (some lines short or discontinued): sends the supplier only what is in
  stock, at the available quantity, and lists the refund owed for the rest. Policy
  decided 2026-12-10: ship the rest, refund the missing items, never back-order.
- **HOLD**: nothing goes to the supplier. Used for data problems (unknown SKU, bad
  style data, missing address) and when nothing at all is in stock.

**Dry run is the default.** Every GraphQL call goes through a read-only wrapper that
refuses mutations. Nothing is emailed, tagged or refunded.

**Sending (`--send`) is off until you switch it on.** Three things must all be true:

1. `flow/order_config.json` (gitignored) has
   `"agent": {"send_enabled": true, "send_to": "owner"}`.
2. `.env` has `IONOS_SMTP_USER=chris.velvettide@premierle.com` and
   `IONOS_SMTP_PASSWORD=...` (the mailbox password; `.env` is gitignored).
3. You run `python order_agent.py --send`.

`send_to: "owner"` is a **rehearsal**: the supplier email and the refund notice come
to your own inbox marked `[REHEARSAL]`, and no order is tagged. When those look right
for a few real orders, turn Shopify Flow off and set `send_to: "supplier"` to go live.
Live mode emails `dropship@elegantmomentslingerie.com` (Cc you), then tags `em-sent`
(plus `em-partial` when items were short). It never refunds: you do that in Shopify.

Safety: em-sent is tagged only after IONOS accepts the email; a marker in
`out/agent/markers/` stops a resend if a run dies mid-send (the order gets `em-error`
and you get an email); failed sends are never retried on their own; one run at a time.
SMTP defaults: `smtp.ionos.com`, port 465, SSL (override with `smtp_host`,
`smtp_port`, `smtp_security` under `agent`).

**Timer.** Windows Task Scheduler runs `run_agent.ps1` every 15 minutes as the task
"VelvetTide Order Agent" (only while you are logged in to this PC). It calls
`order_agent.py --scheduled`, which sends only when `send_enabled` is true and is a
dry run otherwise, so turning sending on or off never needs a change to the task.
Output goes to `out/agent/scheduler.log`; a report file is written only when there
were orders, and reports older than 30 days are deleted. Pause it with
`Disable-ScheduledTask -TaskName "VelvetTide Order Agent"`.

```bash
python order_agent.py                 # every paid, untagged order
python order_agent.py --order 1006    # one order, whatever its tags
python order_agent.py --min-stock 2   # treat the last 2 units as unavailable
python order_agent.py --self-test     # offline, fabricated orders, no network
```

Each run writes `out/agent/run-<timestamp>.json` and a matching `.txt` copy of the
stdout report. These files contain customer addresses. They are gitignored and must
stay that way.

Rules:

- A line is confirmed when its SKU is in the feed (exact match first, then the same
  `split("-")[0]` fallback that `render_order.py` uses, which is flagged), the row is
  not `DISCONTINUED`, and `QTY_AVAILABLE - min_stock >= qty`.
- A missing `custom.supplier_style`, or a style that disagrees with the CSV `STYLE`,
  also holds the order. It never sends a DO NOT SHIP line.
- Refund per short line = the line's net paid after all discount allocations × short/qty.
  Tax is pro-rated from the line's tax lines and added only when prices exclude tax.
  Shipping is $0.
- On a HOLD, the agent also queries Shopify's read-only `Order.suggestedRefund` as a
  cross-check and flags any mismatch.
- The feed's age is printed on every run and marked STALE after 48 h. While it is
  stale, the check is advisory.

**Scope limit:** the app has `read_orders` but not `read_all_orders`, so the API
sees only the last 60 days of orders. `--order 1006` (from 2026-09) returns "not found"
until that scope is added. That does not affect live use, because new orders are
picked up within minutes.
