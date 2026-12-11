#!/usr/bin/env python3
"""Email order agent for Elegant Moments drop-ship orders. DRY RUN ONLY.

Phase 1 (MVP) of .planning/research/EMAIL-AGENT.md. For each paid order that is
not yet tagged em-sent / em-hold / em-error, it checks every line against the
supplier's liveinventory.csv and decides:

  SEND  every line is confirmed in stock. Prints the exact supplier email
        (to, subject, body) it WOULD send, rendered through the same template
        and code path as flow/render_order.py.
  HOLD  at least one line is short, discontinued, unknown, or has bad style
        data. Lists the problem lines and the refund owed for the short ones.
  SKIP  a scheduled run would not touch this order: not paid, cancelled, high
        fraud risk, or already tagged. It is only evaluated with --order.

HARD RULES, enforced in code rather than by convention:
  * Read-only. Every GraphQL document goes through ReadOnlyAdmin, which refuses
    anything containing a `mutation` operation before it reaches the network.
  * No email is sent, no order is tagged, no refund is issued. The places where
    those will go in phase 2 are the TODO stubs below. Nothing calls them.
  * There is no --live flag. Adding one is phase 2 work, with SMTP, tagging and
    the sending marker built at the same time (EMAIL-AGENT.md section 3).

USAGE
-----
    python order_agent.py                  # every paid, untagged order
    python order_agent.py --order 1006     # one order, whatever its tags
    python order_agent.py --min-stock 2    # treat the last 2 units as unavailable
    python order_agent.py --self-test      # offline checks, no network

Each run writes out/agent/run-<timestamp>.json and .txt (gitignored by
data/suppliers/*/out/). They hold customer addresses: keep them out of git.
"""
import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

HERE = Path(__file__).resolve().parent
FLOW = HERE / "flow"
INVENTORY = HERE / "source" / "liveinventory.csv"
OUT_DIR = HERE / "out" / "agent"

sys.path.insert(0, str(HERE))
sys.path.insert(0, str(FLOW))
from push_products import (  # noqa: E402
    load_env_file, mint_token, Admin, ShopifyError, STORE,
)
# The SAME line builder and Liquid renderer the manual send uses. render_order's
# line_item docstring explains why: building the line shape anywhere else let
# the template and the tests drift apart once already.
from render_order import line_item, TEMPLATE, CONFIG, PLACEHOLDER_ADDRESS  # noqa: E402
from render_test import render  # noqa: E402

SUPPLIER_TO = "dropship@elegantmomentslingerie.com"
DEFAULT_OWNER = "chris.velvettide@premierle.com"
SUPPLIER_VENDOR = "Elegant Moments"
STALE_AFTER_HOURS = 48
TAG_SENT, TAG_HOLD, TAG_ERROR = "em-sent", "em-hold", "em-error"
# A partial order is ALSO tagged em-sent (it went to the supplier); em-partial
# marks it for the owner's refund of the missing units.
TAG_PARTIAL = "em-partial"
# Out-of-stock policy (owner decision 2026-12-10): ship what is in stock, refund
# the rest. Only these codes are stock shortages; every other problem is a data
# problem and holds the whole order for the owner.
STOCK_CODES = ("SHORT", "DISCONTINUED")
CENT = Decimal("0.01")


# ─────────────────────────────────────────────────────────────────────────────
# Shopify, read-only
# ─────────────────────────────────────────────────────────────────────────────

_MUTATION = re.compile(r"\bmutation\b", re.I)


class ReadOnlyViolation(RuntimeError):
    pass


class ReadOnlyAdmin:
    """Wraps push_products.Admin and refuses every mutation.

    The test is deliberately crude. Any document containing the word `mutation`
    is rejected, even inside a string or a comment. A false refusal is a crash
    you can see. A false pass would be a write to a live store.
    """

    def __init__(self, admin):
        self._admin = admin

    def query(self, document, variables=None):
        if _MUTATION.search(document):
            raise ReadOnlyViolation("order_agent is dry-run only: refusing a "
                                    "GraphQL document that contains a mutation")
        return self._admin.query(document, variables)


ORDER_FIELDS = """
  id name createdAt test
  displayFinancialStatus displayFulfillmentStatus cancelledAt
  tags taxesIncluded currencyCode
  risk { recommendation assessments { riskLevel } }
  currentTotalPriceSet { shopMoney { amount } }
  totalShippingPriceSet { shopMoney { amount } }
  shippingAddress {
    firstName lastName company address1 address2
    city provinceCode zip countryCodeV2 phone
  }
  lineItems(first: 100) {
    nodes {
      id sku name quantity currentQuantity vendor
      originalUnitPriceSet { shopMoney { amount } }
      discountedUnitPriceAfterAllDiscountsSet { shopMoney { amount } }
      discountAllocations { allocatedAmountSet { shopMoney { amount } } }
      taxLines { title rate priceSet { shopMoney { amount } } }
      product { title }
      variant {
        id sku title
        selectedOptions { name value }
        metafield(namespace: "custom", key: "supplier_style") { value }
      }
    }
  }
"""

ORDERS_QUERY = """
query($q: String!, $cursor: String) {
  orders(first: 25, after: $cursor, query: $q, sortKey: CREATED_AT) {
    pageInfo { hasNextPage endCursor }
    nodes { %s }
  }
}
""" % ORDER_FIELDS

# The open queue. Same rule Flow applies, plus em-hold / em-error so a held
# order is not re-evaluated every 10 minutes. Test orders are not filtered out:
# every order #1001-#1006 is test:true and they are the only ones we have.
UNSENT_FILTER = (f"financial_status:paid -tag:{TAG_SENT} "
                 f"-tag:{TAG_HOLD} -tag:{TAG_ERROR}")

SUGGESTED_REFUND_QUERY = """
query($id: ID!, $lines: [RefundLineItemInput!]) {
  order(id: $id) {
    suggestedRefund(refundLineItems: $lines, refundShipping: false) {
      amountSet { shopMoney { amount } }
      subtotalSet { shopMoney { amount } }
      totalTaxSet { shopMoney { amount } }
    }
  }
}
"""


def connect():
    load_env_file(HERE / ".env")
    cid = os.environ.get("SHOPIFY_CLIENT_ID")
    sec = os.environ.get("SHOPIFY_CLIENT_SECRET")
    if not (cid and sec):
        sys.exit("Set SHOPIFY_CLIENT_ID / SHOPIFY_CLIENT_SECRET, or put them in "
                 f"{HERE / '.env'}")
    return ReadOnlyAdmin(Admin(STORE, mint_token(STORE, cid, sec)))


def fetch_orders(admin, search):
    nodes, cursor = [], None
    while True:
        conn = admin.query(ORDERS_QUERY, {"q": search, "cursor": cursor})["orders"]
        nodes += conn["nodes"]
        if not conn["pageInfo"]["hasNextPage"]:
            return nodes
        cursor = conn["pageInfo"]["endCursor"]


def fetch_order_by_number(admin, number):
    name = "#" + str(number).lstrip("#")
    hits = [n for n in fetch_orders(admin, f"name:{name}") if n["name"] == name]
    if not hits:
        # The app has read_orders but not read_all_orders, and read_orders only
        # sees the last 60 days. #1001-#1006 (2026-09) are past that window.
        sys.exit(f"order {name} not found. The app's read_orders scope only sees "
                 f"orders from the last 60 days; older ones need read_all_orders")
    return hits[0]


def suggested_refund(admin, order_id, short_lines):
    """Shopify's own figure for the short lines. Read-only, used as a cross-check.

    Returns (dict, None) or (None, error). It never decides anything: if the
    field shape differs in this API version, the run still completes and says so.
    """
    lines = [{"lineItemId": s["line_id"], "quantity": s["short_qty"]}
             for s in short_lines if s.get("line_id")]
    if not lines:
        return None, "no refundable line ids"
    try:
        data = admin.query(SUGGESTED_REFUND_QUERY, {"id": order_id, "lines": lines})
        sr = data["order"]["suggestedRefund"]
        amt = lambda k: (sr.get(k) or {}).get("shopMoney", {}).get("amount")  # noqa: E731
        return {"amount": amt("amountSet"), "subtotal": amt("subtotalSet"),
                "tax": amt("totalTaxSet")}, None
    except (ShopifyError, KeyError, TypeError) as exc:
        return None, str(exc)[:300]


# ─────────────────────────────────────────────────────────────────────────────
# Inventory
# ─────────────────────────────────────────────────────────────────────────────

def load_inventory(path=INVENTORY, now=None):
    """Returns (rows keyed by SKU, metadata including the age of the file)."""
    if not path.exists():
        sys.exit(f"missing {path}. Download liveinventory.csv from the EM B2B site")
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = {r["SKU"].strip(): r for r in csv.DictReader(fh)}
    mtime = dt.datetime.fromtimestamp(path.stat().st_mtime)
    now = now or dt.datetime.now()
    age_h = (now - mtime).total_seconds() / 3600
    return rows, {
        "path": str(path), "rows": len(rows),
        "modified": mtime.isoformat(timespec="minutes"),
        "age_hours": round(age_h, 1), "age_days": round(age_h / 24, 1),
        "stale": age_h > STALE_AFTER_HOURS,
    }


def lookup(inventory, sku):
    """Same lookup as render_order.py (and EMAIL-AGENT.md section 2), so the agent
    and the renderer cannot disagree. Returns (row, how_matched)."""
    if sku in inventory:
        return inventory[sku], "exact"
    prefix = sku.split("-", 1)[0]
    if prefix != sku and prefix in inventory:
        return inventory[prefix], "prefix-fallback"
    return None, None


# ─────────────────────────────────────────────────────────────────────────────
# Decision
# ─────────────────────────────────────────────────────────────────────────────

def money(x):
    return Decimal(str(x or "0"))


def cents(d):
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


def _amount(obj, key):
    return money(((obj or {}).get(key) or {}).get("shopMoney", {}).get("amount"))


def risk_level(order):
    risk = order.get("risk") or {}
    levels = {(a or {}).get("riskLevel") for a in risk.get("assessments") or []}
    if "HIGH" in levels or risk.get("recommendation") == "CANCEL":
        return "HIGH"
    for lvl in ("MEDIUM", "LOW", "NONE", "PENDING"):
        if lvl in levels:
            return lvl
    return risk.get("recommendation") or "UNKNOWN"


def skip_reason(order):
    """Why a scheduled run would leave this order alone. None means process it."""
    tags = set(order.get("tags") or [])
    if order.get("cancelledAt"):
        return "cancelled"
    if order.get("displayFinancialStatus") != "PAID":
        return f"financial status {order.get('displayFinancialStatus')}, not PAID"
    if risk_level(order) == "HIGH":
        return "fraud risk HIGH"
    for t in (TAG_SENT, TAG_HOLD, TAG_ERROR):
        if t in tags:
            return f"already tagged {t}"
    return None


def check_line(li, inventory, min_stock):
    """One line against the feed. `short_qty` is what we would refund."""
    variant = li.get("variant") or {}
    sku = (li.get("sku") or variant.get("sku") or "").strip()
    ordered = li.get("currentQuantity")
    ordered = li.get("quantity", 0) if ordered is None else ordered
    original_qty = li.get("quantity") or ordered or 1
    style = ((variant.get("metafield") or {}).get("value") or "").strip()

    # Net paid for the line: original price minus every discount allocation,
    # line-level and order-level alike (Shopify allocates order discounts down
    # to the lines). Pro-rated per unit on the ORIGINAL quantity, because the
    # allocations were computed against it.
    unit = _amount(li, "originalUnitPriceSet")
    alloc = sum((_amount(a, "allocatedAmountSet")
                 for a in li.get("discountAllocations") or []), Decimal(0))
    line_net = unit * original_qty - alloc
    line_tax = sum((money((t.get("priceSet") or {}).get("shopMoney", {}).get("amount"))
                    for t in li.get("taxLines") or []), Decimal(0))

    res = {
        "line_id": li.get("id"), "sku": sku, "title": li.get("name"),
        "qty": ordered, "style": style or None,
        "unit_price": str(unit),
        "unit_net": str(cents(line_net / original_qty)) if original_qty else "0.00",
        "shopify_unit_after_discounts": str(_amount(li, "discountedUnitPriceAfterAllDiscountsSet")),
        "status": "OK", "problems": [], "short_qty": 0,
        "available": None, "discontinued": None, "matched": None,
        "_line_net": line_net, "_line_tax": line_tax, "_orig_qty": original_qty,
    }

    def problem(code, msg, short):
        res["problems"].append(f"{code}: {msg}")
        res["short_qty"] = max(res["short_qty"], short)
        if res["status"] == "OK":
            res["status"] = code

    if ordered <= 0:
        res["status"] = "REMOVED"
        return res
    if (li.get("vendor") or SUPPLIER_VENDOR) != SUPPLIER_VENDOR:
        # Data problem, not a stock shortage, so short_qty stays 0. Under "hold
        # the whole order" policy nothing ships anyway; refund is the owner's call.
        problem("NOT_EM", f"vendor {li.get('vendor')!r} is not {SUPPLIER_VENDOR}", 0)
        return res
    if not sku:
        problem("UNKNOWN_SKU", "line has no SKU", ordered)
        return res

    row, how = lookup(inventory, sku)
    res["matched"] = how
    if row is None:
        problem("UNKNOWN_SKU", f"{sku} is not in liveinventory.csv", ordered)
    else:
        if how == "prefix-fallback":
            res["problems"].append(f"NOTE: matched CSV row {row['SKU']} by prefix, "
                                   "not exactly")
        avail = int(row.get("QTY_AVAILABLE") or 0)
        disc = (row.get("DISCONTINUED") or "").strip().lower() == "yes"
        res["available"], res["discontinued"] = avail, disc
        res["replenish_date"] = (row.get("REPLENISH_DATE") or "").strip() or None
        if disc:
            problem("DISCONTINUED", f"{sku} is discontinued", ordered)
        else:
            usable = max(0, avail - min_stock)
            if usable < ordered:
                margin = f" (after a safety margin of {min_stock})" if min_stock else ""
                problem("SHORT", f"{sku} ordered {ordered}, supplier shows {avail}"
                        f"{margin}", ordered - usable)
        csv_style = (row.get("STYLE") or "").strip()
        if style and csv_style and style != csv_style:
            problem("STYLE_MISMATCH", f"metafield style {style} != CSV STYLE "
                    f"{csv_style}", 0)

    if not style:
        # Never send a DO-NOT-SHIP line to the supplier (EMAIL-AGENT.md section 3).
        problem("MISSING_STYLE", "variant has no custom.supplier_style "
                "(run scripts/backfill-supplier-style.py)", 0)
    return res


def refund_for(lines, taxes_included):
    """Refund owed for the short units, from what the customer actually paid.

    Per line: line_net * short / qty, so a 20% order discount comes off the
    refund in proportion. Tax: the line's tax lines, pro-rated the same way,
    added only when prices EXCLUDE tax. With taxes_included, the net figure
    already contains it. Shipping: $0, since every order ships free.
    Rounded half-up to the cent, per line.
    """
    subtotal = tax = Decimal(0)
    for ln in lines:
        if not ln["short_qty"]:
            continue
        frac = Decimal(ln["short_qty"]) / Decimal(ln["_orig_qty"])
        ln_sub = cents(ln["_line_net"] * frac)
        ln_tax = Decimal(0) if taxes_included else cents(ln["_line_tax"] * frac)
        ln["refund"] = str(ln_sub + ln_tax)
        subtotal += ln_sub
        tax += ln_tax
    return {"subtotal": str(cents(subtotal)), "tax": str(cents(tax)),
            "shipping": "0.00", "total": str(cents(subtotal + tax)),
            "taxes_included": bool(taxes_included)}


def render_email(order, lines, cfg):
    """The exact supplier email. Same template and line builder as render_order.py.

    Plain text, NOT the Flow body: --flow-body indents everything for Flow's
    Markdown renderer. SMTP sends text/plain, which needs no such workaround.
    """
    items = []
    for li, res in lines:
        qty = res.get("ship_qty", res["qty"])
        if res["status"] == "REMOVED" or qty <= 0:
            continue
        v = li.get("variant") or {}
        variant = {"title": v.get("title") or "",
                   "selectedOptions": v.get("selectedOptions") or [],
                   "product": {"title": (li.get("product") or {}).get("title")
                               or li.get("name") or ""}}
        items.append(line_item(res["sku"], qty, variant, res["style"]))
    # A real address replaces every placeholder. A null field becomes "" so the
    # template's own defaults apply (PHONE ... not provided). Placeholders only
    # survive when there is no address at all, and that order is a HOLD anyway.
    shipping = order.get("shippingAddress")
    address = dict(PLACEHOLDER_ADDRESS)
    if shipping:
        address = {k: (shipping.get(k) or "") for k in PLACEHOLDER_ADDRESS}
    scope = {"order": {"name": order["name"], "lineItems": items,
                       "shippingAddress": address}}
    if cfg.get("account_number"):
        scope["account"] = cfg["account_number"]
    owner = cfg.get("sender_email") or DEFAULT_OWNER
    return {
        "from": owner, "to": SUPPLIER_TO, "cc": owner,
        "subject": f"Drop-ship order {order['name']} — Velvet Tide",
        "message_id": f"<{order['id'].rsplit('/', 1)[-1]}.{order['name'].lstrip('#')}"
                      f"@premierle.com>",
        "body": render(TEMPLATE.read_text(encoding="utf-8"), scope),
    }


def evaluate(order, inventory, min_stock=0, cfg=None):
    cfg = cfg or {}
    raw_lines = (order.get("lineItems") or {}).get("nodes") or []
    pairs = [(li, check_line(li, inventory, min_stock)) for li in raw_lines]
    lines = [r for _, r in pairs]
    live = [r for r in lines if r["status"] != "REMOVED"]

    order_problems = []
    if not live:
        order_problems.append("NO_LINES: order has no remaining line items")
    addr = order.get("shippingAddress") or {}
    if not (addr.get("address1") and addr.get("zip")):
        order_problems.append("NO_ADDRESS: shipping address missing or incomplete "
                              "(check the app's protected-customer-data access)")

    def data_problem(r):
        codes = [p.split(":", 1)[0] for p in r["problems"]]
        return any(c not in STOCK_CODES + ("NOTE",) for c in codes)

    for r in lines:
        r["ship_qty"] = 0 if r["status"] == "REMOVED" else max(0, r["qty"] - r["short_qty"])
    data_bad = [r for r in live if data_problem(r)]
    short = [r for r in live if r["short_qty"]]
    shippable = [r for r in live if r["ship_qty"]]
    if order_problems or data_bad:
        decision = "HOLD"        # owner looks at it; nothing goes to the supplier
    elif not short:
        decision = "SEND"
    elif shippable:
        decision = "PARTIAL"     # send what is in stock, refund the rest
    else:
        decision = "HOLD"
        order_problems.append("NOTHING_IN_STOCK: no line can ship; refund or "
                              "cancel the whole order")
    out = {
        "order": order["name"], "id": order["id"], "created": order.get("createdAt"),
        "test": order.get("test"), "tags": order.get("tags") or [],
        "financial_status": order.get("displayFinancialStatus"),
        "fulfillment_status": order.get("displayFulfillmentStatus"),
        "risk": risk_level(order),
        "scheduled_run_would_skip": skip_reason(order),
        "decision": decision, "order_problems": order_problems,
        "order_total": str(_amount(order, "currentTotalPriceSet")),
        "shipping_charged": str(_amount(order, "totalShippingPriceSet")),
        "lines": lines,
    }
    if decision in ("SEND", "PARTIAL"):
        out["email"] = render_email(order, pairs, cfg)
    if decision != "SEND":
        out["refund"] = refund_for(lines, order.get("taxesIncluded"))
        out["refund_full_order"] = out["order_total"]
    for r in lines:  # strip the Decimal working fields before JSON
        for k in ("_line_net", "_line_tax", "_orig_qty"):
            r.pop(k, None)
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Phase 2 stubs. NOT CALLED. Dry run has no path to any of them.
# ─────────────────────────────────────────────────────────────────────────────

def send_supplier_email(email):
    """TODO(phase 2): send via IONOS SMTP (smtp.ionos.com:465 SSL), From/Cc the
    owner, To the supplier, with the stable Message-ID from render_email().

    Order of operations, EMAIL-AGENT.md section 3:
      1. write a "sending" marker keyed by order GID; refuse if one exists
      2. smtplib send; only an accepted send (250) counts
      3. tag_order(order_id, TAG_SENT). Tag ONLY after SMTP accepts
      4. on failure: tag_order(order_id, TAG_ERROR), alert owner, no auto retry
    Credentials from the host's secret store / .env, never from the repo.
    """
    raise NotImplementedError("dry run: SMTP send is phase 2")


def tag_order(order_id, tag):
    """TODO(phase 2): tagsAdd mutation. Needs a separate, explicit write client.
    ReadOnlyAdmin will (correctly) refuse it."""
    raise NotImplementedError("dry run: tagging is phase 2")


def notify_owner_hold(decision):
    """TODO(phase 2): email the owner the notice from hold_notice().
    HOLD: then tag_order(id, TAG_HOLD).
    PARTIAL: only after send_supplier_email() succeeded and tagged em-sent, then
    tag_order(id, TAG_PARTIAL). The agent never refunds. The owner issues
    refundCreate by hand for the listed units, restock off, notify customer on."""
    raise NotImplementedError("dry run: owner notification is phase 2")


# ─────────────────────────────────────────────────────────────────────────────
# Report
# ─────────────────────────────────────────────────────────────────────────────

def hold_notice(d, inv_meta):
    if d["decision"] == "PARTIAL":
        lines = [f"PARTIAL {d['order']}: in-stock items sent to Elegant Moments. "
                 "Refund the customer for the items below."]
    else:
        lines = [f"HOLD {d['order']}: not sent to Elegant Moments."]
    for p in d["order_problems"]:
        lines.append(f"  ! {p}")
    for r in d["lines"]:
        if r["status"] in ("OK", "REMOVED") and not r["short_qty"]:
            continue
        extra = f", replenish {r['replenish_date']}" if r.get("replenish_date") else ""
        refund = f"  refund ${r['refund']}" if r.get("refund") else ""
        lines.append(f"  - {r['sku'] or '(no sku)'} x{r['qty']}  short {r['short_qty']}"
                     f"{extra}{refund}")
        for p in r["problems"]:
            lines.append(f"      {p}")
    rf = d["refund"]
    tax_note = ("prices include tax" if rf["taxes_included"]
                else f"tax ${rf['tax']} pro-rated from the line tax")
    lines.append(f"  Refund for short items: ${rf['total']} "
                 f"(goods ${rf['subtotal']}, {tax_note}, shipping $0.00)")
    if d["decision"] == "HOLD":
        lines.append(f"  Refund if the whole order is cancelled: ${d['refund_full_order']}")
    if d.get("suggested_refund"):
        s = d["suggested_refund"]
        lines.append(f"  Shopify suggestedRefund cross-check: ${s['amount']} "
                     f"(subtotal {s['subtotal']}, tax {s['tax']})"
                     + ("" if d.get("suggested_refund_matches") else "  ** MISMATCH **"))
    elif d.get("suggested_refund_error"):
        lines.append(f"  Shopify suggestedRefund unavailable: {d['suggested_refund_error']}")
    stamp = "STALE" if inv_meta["stale"] else "fresh"
    lines.append(f"  Stock data: {stamp}, {inv_meta['age_days']} days old")
    return "\n".join(lines)


def format_report(run):
    inv = run["inventory"]
    w = []
    w.append("=" * 66)
    w.append(f"ORDER AGENT. DRY RUN. Nothing sent, tagged or refunded.  {run['ran_at']}")
    w.append(f"store {run['store']}   query: {run['query']}   min-stock {run['min_stock']}")
    stale = ("STALE (older than %dh), so the stock check is advisory" % STALE_AFTER_HOURS
             if inv["stale"] else "fresh")
    w.append(f"inventory: {inv['rows']} SKUs, file modified {inv['modified']}, "
             f"{inv['age_days']} days old: {stale}")
    w.append("=" * 66)
    if not run["orders"]:
        w.append("No orders matched. Nothing to do.")
    for d in run["orders"]:
        w.append("")
        w.append(f"{d['order']}  test={d['test']}  {d['financial_status']}/"
                 f"{d['fulfillment_status']}  risk={d['risk']}  tags={d['tags']}")
        if d["scheduled_run_would_skip"]:
            w.append(f"  note: a scheduled run would SKIP this order "
                     f"({d['scheduled_run_would_skip']}). Evaluated because --order")
        for r in d["lines"]:
            avail = "?" if r["available"] is None else r["available"]
            w.append(f"  [{r['status']:<14}] {r['sku'] or '-':<14} qty {r['qty']}  "
                     f"avail {avail}  style {r['style'] or '-'}  "
                     f"paid/unit ${r['unit_net']}")
            for p in r["problems"]:
                w.append(f"        {p}")
        w.append(f"  DECISION: {d['decision']}")
        if d["decision"] in ("SEND", "PARTIAL"):
            e = d["email"]
            w.append("  WOULD SEND (not sent):")
            w.append("  " + "-" * 62)
            w.append(f"  FROM:    {e['from']}")
            w.append(f"  TO:      {e['to']}")
            w.append(f"  CC:      {e['cc']}")
            w.append(f"  SUBJECT: {e['subject']}")
            w.append(f"  MSG-ID:  {e['message_id']}")
            w.append("  " + "-" * 62)
            w.extend(e["body"].splitlines())
            w.append("  " + "-" * 62)
            w.append(f"  then, after SMTP accepts: tagsAdd {TAG_SENT} (not done)")
        if d["decision"] == "PARTIAL":
            w.append(f"  WOULD NOTIFY OWNER (not sent), then tag {TAG_PARTIAL} (not done):")
            w.extend("  " + ln for ln in hold_notice(d, inv).splitlines())
        elif d["decision"] == "HOLD":
            w.append("  WOULD NOTIFY OWNER (not sent), then tag em-hold (not done):")
            w.extend("  " + ln for ln in hold_notice(d, inv).splitlines())
    w.append("")
    c = run["counts"]
    w.append(f"SUMMARY: {c['SEND']} send, {c['PARTIAL']} partial, {c['HOLD']} hold, "
             f"of {len(run['orders'])} order(s) evaluated")
    return "\n".join(w)


def load_config():
    if CONFIG.exists():
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    return {}


def run(args):
    inventory, inv_meta = load_inventory()
    admin = connect()
    if args.order:
        nodes, query = [fetch_order_by_number(admin, args.order)], f"--order {args.order}"
    else:
        query = UNSENT_FILTER
        nodes = [n for n in fetch_orders(admin, UNSENT_FILTER) if not skip_reason(n)]
    cfg = load_config()
    decisions = []
    for node in nodes:
        d = evaluate(node, inventory, args.min_stock, cfg)
        if d["decision"] in ("HOLD", "PARTIAL"):
            short = [r for r in d["lines"] if r["short_qty"]]
            sr, err = suggested_refund(admin, node["id"], short)
            if sr:
                d["suggested_refund"] = sr
                d["suggested_refund_matches"] = (
                    sr["amount"] is not None
                    and cents(money(sr["amount"])) == cents(money(d["refund"]["total"])))
            else:
                d["suggested_refund_error"] = err
        decisions.append(d)
    report = {
        "dry_run": True, "ran_at": dt.datetime.now().isoformat(timespec="seconds"),
        "store": STORE, "query": query, "min_stock": args.min_stock,
        "inventory": inv_meta, "orders": decisions,
        "counts": {k: sum(d["decision"] == k for d in decisions)
                   for k in ("SEND", "PARTIAL", "HOLD")},
    }
    text = format_report(report)
    print(text)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stem = OUT_DIR / ("run-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    stem.with_suffix(".json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    stem.with_suffix(".txt").write_text(text + "\n", encoding="utf-8")
    print(f"\nreport: {stem.with_suffix('.json')}\n        {stem.with_suffix('.txt')}")
    return 0


# ─────────────────────────────────────────────────────────────────────────────
# Offline self-test
# ─────────────────────────────────────────────────────────────────────────────

def _fake_line(sku, qty, price, style="", color="Black", size="M", alloc=(),
               tax=(), vendor=SUPPLIER_VENDOR, current=None):
    m = lambda a: {"shopMoney": {"amount": str(a)}}  # noqa: E731
    opts = [{"name": "Color", "value": color}] + (
        [{"name": "Size", "value": size}] if size else [])
    return {
        "id": f"gid://shopify/LineItem/{abs(hash(sku)) % 10**8}", "sku": sku,
        "name": f"Test item {sku}", "quantity": qty,
        "currentQuantity": qty if current is None else current, "vendor": vendor,
        "originalUnitPriceSet": m(price),
        "discountedUnitPriceAfterAllDiscountsSet": m(price),
        "discountAllocations": [{"allocatedAmountSet": m(a)} for a in alloc],
        "taxLines": [{"title": "Tax", "rate": 0.08, "priceSet": m(t)} for t in tax],
        "product": {"title": f"Test product {sku}"},
        "variant": {"id": "gid://shopify/ProductVariant/1", "sku": sku,
                    "title": " / ".join(o["value"] for o in opts),
                    "selectedOptions": opts,
                    "metafield": {"value": style} if style else None},
    }


def _fake_order(name, lines, tags=(), taxes_included=False, total="0", risk="NONE",
                address=True):
    return {
        "id": "gid://shopify/Order/9" + name.lstrip("#"), "name": name,
        "createdAt": "2026-12-10T00:00:00Z", "test": True,
        "displayFinancialStatus": "PAID", "displayFulfillmentStatus": "UNFULFILLED",
        "cancelledAt": None, "tags": list(tags), "taxesIncluded": taxes_included,
        "currencyCode": "USD",
        "risk": {"recommendation": "ACCEPT", "assessments": [{"riskLevel": risk}]},
        "currentTotalPriceSet": {"shopMoney": {"amount": total}},
        "totalShippingPriceSet": {"shopMoney": {"amount": "0.0"}},
        "shippingAddress": ({"firstName": "Dana", "lastName": "Test", "company": None,
                             "address1": "1 Test St", "address2": None,
                             "city": "Testville", "provinceCode": "CA", "zip": "90000",
                             "countryCodeV2": "US", "phone": None}
                            if address else None),
        "lineItems": {"nodes": lines},
    }


def self_test():
    def row(sku, style, qty, disc="No", replen=""):
        return {"SKU": sku, "STYLE": style, "QTY_AVAILABLE": str(qty),
                "DISCONTINUED": disc, "WHOLESALE_PRICE": "6", "REPLENISH_DATE": replen}

    inv = {r["SKU"]: r for r in [
        row("2990BP", "2990", 50), row("11022X-1X", "11022X", 3),
        row("L2316XP", "L2316X", 1), row("OLD1", "OLD1", 99, disc="Yes"),
        row("FEW", "FEW", 2), row("PFX", "PFX", 10),
    ]}
    cfg = {"account_number": "TEST-ACCT", "sender_email": "owner@example.test"}
    results = []

    def check(name, cond, detail=""):
        cond = bool(cond)
        results.append(cond)
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not cond else ""))

    print("order_agent self-test (offline, fabricated orders)")

    # 1. SEND: everything in stock, plus-size merged variant keeps its own SKU.
    d = evaluate(_fake_order("#T1", [
        _fake_line("2990BP", 1, "29.95", style="2990", color="Baby Pink/Black", size=None),
        _fake_line("11022X-1X", 2, "44.95", style="11022X", size="1X"),
    ], total="119.85"), inv, 0, cfg)
    check("SEND when every line is in stock", d["decision"] == "SEND", d["decision"])
    body = d.get("email", {}).get("body", "")
    check("email goes to the supplier, Cc owner",
          d.get("email", {}).get("to") == SUPPLIER_TO
          and d["email"]["cc"] == "owner@example.test")
    check("subject matches Flow's", d.get("email", {}).get("subject")
          == "Drop-ship order #T1 — Velvet Tide")
    check("body carries styles from the metafield, not the SKU",
          "STYLE ....... 2990\n" in body and "STYLE ....... 11022X\n" in body)
    check("body carries plus size and qty", "SIZE ........ 1X" in body
          and "QTY ......... 2" in body)
    check("real address replaces placeholders; null phone -> 'not provided'",
          "PHONE ....... not provided" in body and "«" not in body)
    check("body has the account and no DO NOT SHIP line",
          "Dropship account: TEST-ACCT" in body and "DO NOT SHIP" not in body)
    check("no refund block on SEND", "refund" not in d)

    # 2. PARTIAL: short qty ships what exists, refunds the rest (policy 2026-12-10).
    d = evaluate(_fake_order("#T2", [
        _fake_line("L2316XP", 3, "30.00", style="L2316X"),
        _fake_line("2990BP", 1, "29.95", style="2990"),
    ], total="119.95"), inv, 0, cfg)
    short = d["lines"][0]
    body = d.get("email", {}).get("body", "")
    check("PARTIAL when ordered qty exceeds QTY_AVAILABLE", d["decision"] == "PARTIAL",
          d["decision"])
    check("short qty = ordered - available", short["status"] == "SHORT"
          and short["short_qty"] == 2 and short["ship_qty"] == 1,
          f"{short['status']} {short['short_qty']} {short.get('ship_qty')}")
    check("supplier email carries the available qty, not the ordered qty",
          "STYLE ....... L2316X\n" in body
          and body.count("QTY ......... 1") == 2 and "QTY ......... 3" not in body, body[:0])
    check("refund covers only the short units ($60.00, in-stock line untouched)",
          d["lines"][1]["short_qty"] == 0 and d["refund"]["subtotal"] == "60.00",
          d["refund"])

    # 3. Discontinued: the whole line is short even with stock on hand.
    d = evaluate(_fake_order("#T3", [_fake_line("OLD1", 2, "20.00", style="OLD1")]),
                 inv, 0, cfg)
    check("HOLD when nothing can ship (DISCONTINUED despite QTY_AVAILABLE 99)",
          d["decision"] == "HOLD" and d["lines"][0]["status"] == "DISCONTINUED"
          and d["lines"][0]["short_qty"] == 2 and d["refund"]["total"] == "40.00"
          and any(p.startswith("NOTHING_IN_STOCK") for p in d["order_problems"])
          and "email" not in d, d["lines"][0])
    d = evaluate(_fake_order("#T3b", [
        _fake_line("OLD1", 1, "20.00", style="OLD1"),
        _fake_line("2990BP", 1, "29.95", style="2990"),
    ]), inv, 0, cfg)
    body = d.get("email", {}).get("body", "")
    check("PARTIAL drops a discontinued line from the supplier email",
          d["decision"] == "PARTIAL" and "STYLE ....... OLD1" not in body
          and "STYLE ....... 2990" in body and d["refund"]["total"] == "20.00", d["decision"])
    d = evaluate(_fake_order("#T3c", [
        _fake_line("L2316XP", 3, "30.00", style="L2316X"),
        _fake_line("2990BP", 1, "29.95", style=""),
    ]), inv, 0, cfg)
    check("a data problem on any line holds the whole order, even with a shortage",
          d["decision"] == "HOLD" and "email" not in d, d["decision"])

    # 4. Unknown SKU: not confirmed, never guessed.
    d = evaluate(_fake_order("#T4", [_fake_line("NOPE-M", 1, "25.00", style="NOPE")]),
                 inv, 0, cfg)
    check("HOLD on SKU missing from the feed",
          d["decision"] == "HOLD" and d["lines"][0]["status"] == "UNKNOWN_SKU"
          and d["refund"]["total"] == "25.00", d["lines"][0])

    # 5. Discount-proportional refund plus pro-rated tax.
    #    2 x $40 with $8 of allocations (line or order discount) = $72 paid,
    #    $5.76 tax. Short 1 of 2 means refund $36.00 + $2.88 tax.
    d = evaluate(_fake_order("#T5", [
        _fake_line("FEW", 2, "40.00", style="FEW", alloc=("5.00", "3.00"), tax=("5.76",)),
    ]), inv, 1, cfg)   # min-stock 1: 2 available, 1 usable
    rf = d["refund"]
    check("min-stock margin makes the last unit unavailable",
          d["lines"][0]["short_qty"] == 1, d["lines"][0])
    check("refund uses the discounted price, not list",
          rf["subtotal"] == "36.00", rf)
    check("tax pro-rated when prices exclude tax", rf["tax"] == "2.88"
          and rf["total"] == "38.88", rf)
    d = evaluate(_fake_order("#T5b", [
        _fake_line("FEW", 2, "40.00", style="FEW", alloc=("8.00",), tax=("5.33",)),
    ], taxes_included=True), inv, 1, cfg)
    check("no tax added when prices include tax",
          d["refund"]["tax"] == "0.00" and d["refund"]["total"] == "36.00", d["refund"])
    d = evaluate(_fake_order("#T5c", [
        _fake_line("FEW", 3, "10.00", style="FEW", alloc=("1.00",)),
    ]), inv, 0, cfg)
    check("odd-cent discount rounds half-up per line ($29/3 x 1 = 9.67)",
          d["refund"]["subtotal"] == "9.67", d["refund"])

    # 6. Data problems hold without inventing a refund.
    d = evaluate(_fake_order("#T6", [_fake_line("2990BP", 1, "29.95", style="")]),
                 inv, 0, cfg)
    check("HOLD on missing supplier_style (never send DO NOT SHIP)",
          d["decision"] == "HOLD" and d["lines"][0]["status"] == "MISSING_STYLE"
          and d["refund"]["total"] == "0.00", d["lines"][0])
    d = evaluate(_fake_order("#T7", [_fake_line("2990BP", 1, "29.95", style="2999")]),
                 inv, 0, cfg)
    check("HOLD when metafield style disagrees with CSV STYLE",
          d["lines"][0]["status"] == "STYLE_MISMATCH")
    d = evaluate(_fake_order("#T8", [_fake_line("2990BP", 1, "29.95", style="2990")],
                             address=False), inv, 0, cfg)
    check("HOLD when the shipping address is missing", d["decision"] == "HOLD"
          and d["order_problems"])
    d = evaluate(_fake_order("#T9", [_fake_line("PFX-L", 1, "9.00", style="PFX")]),
                 inv, 0, cfg)
    check("prefix fallback matches like render_order.py and is flagged",
          d["decision"] == "SEND" and d["lines"][0]["matched"] == "prefix-fallback")

    # 7. Queue rules and the read-only guard.
    check("em-sent order is skipped by a scheduled run",
          skip_reason(_fake_order("#T10", [], tags=["em-sent"])) == "already tagged em-sent")
    check("em-sent-retry does not count as em-sent",
          skip_reason(_fake_order("#T11", [], tags=["em-sent-retry"])) is None)
    check("HIGH risk order is skipped", skip_reason(_fake_order("#T12", [], risk="HIGH"))
          == "fraud risk HIGH")

    class Boom:
        def query(self, *a, **k):
            raise AssertionError("network reached")
    try:
        ReadOnlyAdmin(Boom()).query('mutation { tagsAdd(id: "x", tags: ["em-sent"]) '
                                    '{ userErrors { message } } }')
        guarded = False
    except ReadOnlyViolation:
        guarded = True
    check("ReadOnlyAdmin refuses a mutation before the network", guarded)
    check("ORDERS_QUERY and SUGGESTED_REFUND_QUERY are not mutations",
          not _MUTATION.search(ORDERS_QUERY) and not _MUTATION.search(SUGGESTED_REFUND_QUERY))
    stubs_raise = True
    for fn, a in ((send_supplier_email, ({},)), (tag_order, ("x", TAG_SENT)),
                  (notify_owner_hold, ({},))):
        try:
            fn(*a)
            stubs_raise = False
        except NotImplementedError:
            pass
    check("phase-2 stubs raise rather than act", stubs_raise)

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


def main():
    ap = argparse.ArgumentParser(description="EM order agent: DRY RUN only.")
    ap.add_argument("--order", metavar="N",
                    help="evaluate one order (e.g. 1006) regardless of its tags")
    ap.add_argument("--min-stock", type=int, default=0, metavar="N",
                    help="safety margin: treat the last N units as unavailable")
    ap.add_argument("--self-test", action="store_true",
                    help="offline checks with fabricated orders, no network")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):  # em dashes on a cp1252 console
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.self_test:
        return self_test()
    if args.min_stock < 0:
        ap.error("--min-stock must be >= 0")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
