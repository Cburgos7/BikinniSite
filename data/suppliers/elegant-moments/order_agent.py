#!/usr/bin/env python3
"""Email order agent for Elegant Moments drop-ship orders.

Plan: .planning/research/EMAIL-AGENT.md. For each paid order not yet tagged
em-sent / em-hold / em-error, it checks every line against the supplier's
liveinventory.csv and decides:

  SEND     every line is in stock: email the supplier the whole order.
  PARTIAL  some units are short or discontinued: email the supplier only what is
           in stock and tell the owner the refund owed for the rest
           (owner policy 2026-12-10: ship the rest, refund the missing items).
  HOLD     a data problem (unknown SKU, bad style data, no address) or nothing
           in stock: nothing goes to the supplier; the owner is told.
  SKIP     not paid, cancelled, high fraud risk, or already tagged.

MODES
  default   DRY RUN. Read-only (ReadOnlyAdmin refuses every mutation). Prints
            what it would do. Nothing is emailed or tagged.
  --send    Acts, but only if order_config.json has "agent": {"send_enabled":
            true} and .env has IONOS_SMTP_USER / IONOS_SMTP_PASSWORD.
            agent.send_to "owner" (default) = REHEARSAL: every email goes to the
            owner, nothing is tagged. agent.send_to "supplier" = LIVE.

HARD RULES, enforced in code
  * Never refunds. The write client (TagOnlyAdmin) allows tagsAdd and nothing else.
  * Tags em-sent only after the SMTP server accepted the email.
  * A marker file is written before each send. If a run dies mid-send, the next
    run never resends: it tags em-error and asks the owner.
  * A failed send is not retried automatically (em-error + owner alert).
  * One run at a time (lock file). A live --order run still obeys the queue
    rules (never resends an em-sent order).

USAGE
    python order_agent.py                  # dry run over every open order
    python order_agent.py --order 1006     # one order, whatever its tags
    python order_agent.py --min-stock 2    # treat the last 2 units as unavailable
    python order_agent.py --send           # act (see MODES)
    python order_agent.py --self-test      # offline checks, no network

Each run writes out/agent/run-<timestamp>.json and .txt; markers live in
out/agent/markers/. All gitignored: they hold customer addresses.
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


def connect(write=False):
    load_env_file(HERE / ".env")
    cid = os.environ.get("SHOPIFY_CLIENT_ID")
    sec = os.environ.get("SHOPIFY_CLIENT_SECRET")
    if not (cid and sec):
        sys.exit("Set SHOPIFY_CLIENT_ID / SHOPIFY_CLIENT_SECRET, or put them in "
                 f"{HERE / '.env'}")
    admin = Admin(STORE, mint_token(STORE, cid, sec))
    return TagOnlyAdmin(admin) if write else ReadOnlyAdmin(admin)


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
# Phase 2: sending. OFF unless --send AND agent.send_enabled in the config AND
# IONOS SMTP credentials in .env. Default target is the owner (rehearsal).
# ─────────────────────────────────────────────────────────────────────────────

import smtplib  # noqa: E402
from email.message import EmailMessage  # noqa: E402
from email.utils import formatdate  # noqa: E402

MARKER_DIR = OUT_DIR / "markers"
LOCK = OUT_DIR / "agent.lock"
LOCK_STALE_MINUTES = 30
AGENT_DEFAULTS = {
    "send_enabled": False,        # master switch; --send alone does nothing
    "send_to": "owner",           # "owner" = rehearsal, "supplier" = live
    "smtp_host": "smtp.ionos.com",
    "smtp_port": 465,             # 465 = implicit TLS; 587 = STARTTLS
    "smtp_security": "ssl",       # "ssl" | "starttls" | "none" (local tests only)
    # Who else gets every notice that involves a customer refund (Cc), so refunds
    # are tracked by the person who issues them. Live mode only; a rehearsal
    # notice names them but goes to the owner alone.
    "refund_cc": [],
}

TAGS_ADD = """
mutation($id: ID!, $tags: [String!]!) {
  tagsAdd(id: $id, tags: $tags) { userErrors { field message } }
}
"""
_MUTATION_NAME = re.compile(r"\bmutation\b[^{]*\{\s*(\w+)", re.I)


class SendRefused(RuntimeError):
    pass


class TagOnlyAdmin:
    """Write client that allows exactly one mutation: tagsAdd. Reads still pass
    through. Anything else (refunds, order edits) is refused before the network."""

    def __init__(self, admin):
        self._admin = admin

    def query(self, document, variables=None):
        if _MUTATION.search(document):
            m = _MUTATION_NAME.search(document)
            if not m or m.group(1) != "tagsAdd":
                raise ReadOnlyViolation("order_agent may only run tagsAdd; refused "
                                        f"{m.group(1) if m else 'an unnamed mutation'}")
        return self._admin.query(document, variables)


def tag_order(wadmin, order_id, tags):
    r = wadmin.query(TAGS_ADD, {"id": order_id, "tags": list(tags)})["tagsAdd"]
    if r["userErrors"]:
        raise ShopifyError(f"tagsAdd {tags}: {r['userErrors']}")


class Mailer:
    def __init__(self, host, port, security, user, password):
        self.host, self.port, self.security = host, int(port), security
        self.user, self.password = user, password

    def send(self, msg):
        """Raises on anything short of the server accepting every recipient."""
        if self.security == "ssl":
            smtp = smtplib.SMTP_SSL(self.host, self.port, timeout=60)
        else:
            smtp = smtplib.SMTP(self.host, self.port, timeout=60)
        with smtp:
            if self.security == "starttls":
                smtp.starttls()
            if self.user:
                smtp.login(self.user, self.password)
            refused = smtp.send_message(msg)
        if refused:
            raise smtplib.SMTPRecipientsRefused(refused)


def make_message(sender, to, cc, subject, body, message_id=None):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, to, subject
    if cc and cc != to:
        msg["Cc"] = cc
    msg["Date"] = formatdate(localtime=True)
    if message_id:
        msg["Message-ID"] = message_id
    msg.set_content(body)
    return msg


def supplier_message(d, owner, rehearsal):
    e = d["email"]
    if rehearsal:
        return make_message(owner, owner, None, "[REHEARSAL - not sent to supplier] "
                            + e["subject"], e["body"])
    return make_message(e["from"], e["to"], e["cc"], e["subject"], e["body"],
                        e["message_id"])


def refund_due(d):
    try:
        return Decimal(d.get("refund", {}).get("total", "0")) > 0
    except Exception:
        return False


def owner_message(d, owner, inv_meta, rehearsal, extra="", refund_cc=()):
    amount = d.get("refund", {}).get("total", "?")
    if d["decision"] == "PARTIAL":
        subject = (f"[Velvet Tide agent] REFUND NEEDED {d['order']}: ${amount} "
                   "(items out of stock, rest shipped)")
    elif d["decision"] == "HOLD" and refund_due(d):
        subject = (f"[Velvet Tide agent] HOLD {d['order']}: not shipped, "
                   f"refund up to ${amount} may be needed")
    else:
        subject = f"[Velvet Tide agent] {d['decision']} {d['order']}: needs you"
    if rehearsal:
        subject = "[REHEARSAL] " + subject
    body = (extra + "\n\n" if extra else "") + (
        hold_notice(d, inv_meta) if d.get("refund") else "")
    cc = list(refund_cc) if refund_due(d) else []
    if cc and rehearsal:
        body += ("\n\nRehearsal: in live mode this notice also goes to "
                 + ", ".join(cc) + ".")
        cc = []
    return make_message(owner, owner, ", ".join(cc) or None, subject,
                        body.strip() + "\n")


def _marker(order_id, rehearsal):
    folder = MARKER_DIR / ("rehearsal" if rehearsal else "live")
    return folder / (order_id.rsplit("/", 1)[-1] + ".json")


def _write_marker(path, state, **extra):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"state": state, "at": dt.datetime.now().isoformat(
        timespec="seconds"), **extra}), encoding="utf-8")


def act(d, ctx):
    """Carry out one decision. Returns a short outcome string for the report.

    Order of operations (EMAIL-AGENT.md section 3): sending marker, then SMTP,
    then tag only after the server accepted. A marker left in 'sending' means a
    crash mid-send: never resend, flag em-error for the owner instead.
    """
    rehearsal, owner = ctx["rehearsal"], ctx["owner"]
    mailer, wadmin, inv = ctx["mailer"], ctx["wadmin"], ctx["inv_meta"]
    marker = _marker(d["id"], rehearsal)

    def tag(*tags):
        if not rehearsal:
            tag_order(wadmin, d["id"], tags)

    def alert(text):
        try:
            mailer.send(owner_message({"decision": "ERROR", "order": d["order"]},
                                      owner, inv, rehearsal, text))
        except Exception as exc:  # the alert path is down too: say so loudly
            print(f"  !! could not alert the owner: {exc}", file=sys.stderr)

    if marker.exists():
        prev = json.loads(marker.read_text(encoding="utf-8"))
        if prev["state"] == "sent":
            if rehearsal:
                return "already rehearsed (marker)"
            # Sent earlier but the tag did not stick: tag only, never resend.
            tags = [TAG_SENT] + ([TAG_PARTIAL] if prev.get("decision") == "PARTIAL" else [])
            tag(*tags)
            return "already sent; re-applied tags " + ",".join(tags)
        if prev["state"] in ("sending", "failed"):
            tag(TAG_ERROR)
            alert(f"{d['order']}: a previous send attempt ended in state "
                  f"'{prev['state']}' at {prev['at']}. It was NOT resent. Check "
                  "the Sent folder / ask Elegant Moments, then remove the "
                  f"em-error tag and the marker {marker.name} to retry.")
            return f"marker {prev['state']}: tagged {TAG_ERROR}, owner alerted"
        if prev["state"] == "held" and rehearsal:
            return "already rehearsed (marker)"

    if d["decision"] in ("SEND", "PARTIAL"):
        _write_marker(marker, "sending", decision=d["decision"])
        try:
            mailer.send(supplier_message(d, owner, rehearsal))
        except Exception as exc:
            _write_marker(marker, "failed", decision=d["decision"], error=str(exc)[:300])
            tag(TAG_ERROR)
            alert(f"{d['order']}: the supplier email FAILED and was not retried:\n"
                  f"{exc}\nNothing was sent. Fix the cause, remove the em-error tag "
                  f"and the marker {marker.name}, and the next run will send it.")
            return f"SMTP failed: tagged {TAG_ERROR}, owner alerted"
        _write_marker(marker, "sent", decision=d["decision"])
        tags = [TAG_SENT] + ([TAG_PARTIAL] if d["decision"] == "PARTIAL" else [])
        try:
            tag(*tags)
        except Exception as exc:
            alert(f"{d['order']}: sent to the supplier but tagging failed ({exc}). "
                  "The marker prevents a resend; the next run re-applies the tags.")
            return "sent; tagging failed (marker blocks resend)"
        if d["decision"] == "PARTIAL":
            try:
                mailer.send(owner_message(d, owner, inv, rehearsal,
                                          refund_cc=ctx.get("refund_cc", ())))
            except Exception as exc:
                print(f"  !! sent, but the refund notice failed: {exc}", file=sys.stderr)
                return "sent; refund notice to owner FAILED (see stderr)"
        where = "owner (rehearsal)" if rehearsal else "supplier"
        return f"sent to {where}" + ("" if rehearsal else f"; tagged {','.join(tags)}")

    # HOLD: tell the owner first; tag only once the notice went out, so a failed
    # notice is simply retried on the next run.
    mailer.send(owner_message(d, owner, inv, rehearsal,
                              refund_cc=ctx.get("refund_cc", ())))
    if rehearsal:
        _write_marker(marker, "held")
    tag(TAG_HOLD)
    return "owner notified" + ("" if rehearsal else f"; tagged {TAG_HOLD}")


class RunLock:
    """One agent at a time (design: concurrency 1). A lock older than
    LOCK_STALE_MINUTES is treated as left behind by a crash."""

    def __enter__(self):
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        if LOCK.exists():
            age = (dt.datetime.now().timestamp() - LOCK.stat().st_mtime) / 60
            if age < LOCK_STALE_MINUTES:
                raise SendRefused(f"another run holds {LOCK} ({age:.0f} min old)")
            LOCK.unlink()
        fd = os.open(str(LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return self

    def __exit__(self, *exc):
        LOCK.unlink(missing_ok=True)


def send_context(cfg):
    """Every gate checked here; any miss refuses before anything is sent."""
    agent = dict(AGENT_DEFAULTS, **(cfg.get("agent") or {}))
    if agent["send_enabled"] is not True:
        raise SendRefused('--send given, but "agent": {"send_enabled": true} is not '
                          f"set in {CONFIG}")
    if agent["send_to"] not in ("owner", "supplier"):
        raise SendRefused(f'agent.send_to must be "owner" or "supplier", not '
                          f"{agent['send_to']!r}")
    refund_cc = agent["refund_cc"]
    if isinstance(refund_cc, str):
        refund_cc = [refund_cc]
    if not all(isinstance(a, str) and "@" in a for a in refund_cc):
        raise SendRefused(f"agent.refund_cc must be a list of email addresses, "
                          f"not {agent['refund_cc']!r}")
    load_env_file(HERE / ".env")
    user = os.environ.get("IONOS_SMTP_USER", "")
    password = os.environ.get("IONOS_SMTP_PASSWORD", "")
    if agent["smtp_security"] != "none" and not (user and password):
        raise SendRefused(f"set IONOS_SMTP_USER and IONOS_SMTP_PASSWORD in {HERE / '.env'}")
    return {
        "rehearsal": agent["send_to"] != "supplier",
        "owner": cfg.get("sender_email") or DEFAULT_OWNER,
        "mailer": Mailer(agent["smtp_host"], agent["smtp_port"],
                         agent["smtp_security"], user, password),
        "refund_cc": refund_cc,
    }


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
    if run.get("dry_run", True):
        w.append(f"ORDER AGENT. DRY RUN. Nothing sent, tagged or refunded.  {run['ran_at']}")
    else:
        w.append(f"ORDER AGENT. {run['mode']}. No refunds, ever.  {run['ran_at']}")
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
        if d.get("outcome"):
            w.append(f"  OUTCOME: {d['outcome']}")
    w.append("")
    c = run["counts"]
    w.append(f"SUMMARY: {c['SEND']} send, {c['PARTIAL']} partial, {c['HOLD']} hold, "
             f"of {len(run['orders'])} order(s) evaluated")
    return "\n".join(w)


def load_config(path=None):
    path = Path(path) if path else CONFIG
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


REPORT_KEEP_DAYS = 30


def prune_reports(keep_days=REPORT_KEEP_DAYS):
    cutoff = dt.datetime.now().timestamp() - keep_days * 86400
    for f in OUT_DIR.glob("run-*.*"):
        if f.stat().st_mtime < cutoff:
            f.unlink()


def run(args):
    cfg = load_config(args.config)
    ctx = None
    if args.scheduled:
        # The timer always runs --scheduled. It sends only when the config switch
        # is on; otherwise it is a dry run. Flipping the switch needs no change
        # to the Windows task.
        agent = dict(AGENT_DEFAULTS, **(cfg.get("agent") or {}))
        args.send = agent["send_enabled"] is True
        if args.order:
            sys.exit("--scheduled works on the queue; do not combine it with --order")
        prune_reports()
    if args.send:
        try:
            ctx = send_context(cfg)
        except SendRefused as exc:
            sys.exit(f"refusing to send: {exc}")
    with (RunLock() if ctx else _NoLock()):
        return _run(args, cfg, ctx)


class _NoLock:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _run(args, cfg, ctx):
    inventory, inv_meta = load_inventory()
    live = bool(ctx and not ctx["rehearsal"])
    admin = connect(write=live)
    if args.order:
        nodes, query = [fetch_order_by_number(admin, args.order)], f"--order {args.order}"
    else:
        query = UNSENT_FILTER
        nodes = [n for n in fetch_orders(admin, UNSENT_FILTER) if not skip_reason(n)]
    if ctx:
        ctx.update(wadmin=admin, inv_meta=inv_meta)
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
        if ctx:
            why = skip_reason(node)
            if live and why:
                # --order can point at anything; a live send never overrides the
                # queue rules (em-sent, high risk, unpaid, cancelled).
                d["outcome"] = f"not acted on: {why}"
            else:
                try:
                    d["outcome"] = act(d, ctx)
                except Exception as exc:
                    d["outcome"] = f"ERROR: {exc}"
        decisions.append(d)
    mode = ("DRY RUN" if not ctx else
            "SEND (rehearsal: everything goes to the owner)" if ctx["rehearsal"]
            else "SEND (LIVE: supplier emails and tags)")
    report = {
        "dry_run": not ctx, "mode": mode, "ran_at": dt.datetime.now().isoformat(timespec="seconds"),
        "store": STORE, "query": query, "min_stock": args.min_stock,
        "inventory": inv_meta, "orders": decisions,
        "counts": {k: sum(d["decision"] == k for d in decisions)
                   for k in ("SEND", "PARTIAL", "HOLD")},
    }
    text = format_report(report)
    print(text)
    if args.scheduled and not decisions:
        return 0   # empty queue: no report file every 15 minutes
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
    # 8. Phase 2 sending, with a fake mail server and a fake Shopify. No network.
    import tempfile
    global MARKER_DIR
    saved_markers = MARKER_DIR
    MARKER_DIR = Path(tempfile.mkdtemp(prefix="agent-markers-"))
    inv_meta = {"stale": False, "age_days": 0}

    class FakeMailer:
        def __init__(self, fail=lambda m: False):
            self.sent, self.fail, self.log = [], fail, None

        def send(self, msg):
            self.log.append(("mail", msg["To"], msg["Subject"], msg["Cc"]))
            if self.fail(msg):
                raise smtplib.SMTPDataError(554, b"rejected (test)")
            self.sent.append(msg)

    class FakeShopify:
        def __init__(self, log):
            self.log = log

        def query(self, doc, variables=None):
            self.log.append(("tag",) + tuple(variables["tags"]))
            return {"tagsAdd": {"userErrors": []}}

    def ctx_for(rehearsal, mailer=None):
        log = []
        mailer = mailer or FakeMailer()
        mailer.log = log
        return {"rehearsal": rehearsal, "owner": "owner@example.test", "mailer": mailer,
                "wadmin": TagOnlyAdmin(FakeShopify(log)), "inv_meta": inv_meta,
                "refund_cc": ["refunds@example.test"]}, log

    send_d = evaluate(_fake_order("#P1", [_fake_line("2990BP", 1, "29.95", style="2990")]),
                      inv, 0, cfg)
    c, log = ctx_for(False)
    out = act(send_d, c)
    check("live SEND: supplier email first, then tag em-sent",
          [x[0] for x in log] == ["mail", "tag"] and log[0][1] == SUPPLIER_TO
          and log[1] == ("tag", TAG_SENT), log)
    check("live SEND keeps the stable Message-ID",
          c["mailer"].sent[0]["Message-ID"] == send_d["email"]["message_id"])
    c, log = ctx_for(False)
    out = act(send_d, c)
    check("re-run on a sent marker re-tags and never resends",
          [x[0] for x in log] == ["tag"] and "already sent" in out, log)

    part_d = evaluate(_fake_order("#P2", [
        _fake_line("L2316XP", 3, "30.00", style="L2316X"),
        _fake_line("2990BP", 1, "29.95", style="2990")]), inv, 0, cfg)
    c, log = ctx_for(False)
    act(part_d, c)
    check("live PARTIAL: supplier email, tags em-sent+em-partial, then refund notice",
          [x[0] for x in log] == ["mail", "tag", "mail"]
          and log[1] == ("tag", TAG_SENT, TAG_PARTIAL)
          and log[2][1] == "owner@example.test" and "REFUND NEEDED #P2: $60.00" in log[2][2],
          log)
    check("refund notice is copied to refund_cc; the supplier email is not",
          log[2][3] == "refunds@example.test" and log[0][3] != "refunds@example.test", log)

    fail_d = evaluate(_fake_order("#P3", [_fake_line("2990BP", 1, "29.95", style="2990")]),
                      inv, 0, cfg)
    c, log = ctx_for(False, FakeMailer(fail=lambda m: m["To"] == SUPPLIER_TO))
    out = act(fail_d, c)
    check("SMTP failure: tagged em-error only, owner alerted, never em-sent",
          ("tag", TAG_ERROR) in log and not any(x[:2] == ("tag", TAG_SENT) for x in log)
          and any(x[0] == "mail" and x[1] == "owner@example.test" for x in log), log)
    c, log = ctx_for(False)
    out = act(fail_d, c)
    check("after a failed send the next run does not retry on its own",
          not any(x[0] == "mail" and x[1] == SUPPLIER_TO for x in log)
          and ("tag", TAG_ERROR) in log, log)

    reh_d = evaluate(_fake_order("#P4", [_fake_line("2990BP", 1, "29.95", style="2990")]),
                     inv, 0, cfg)
    c, log = ctx_for(True)
    act(reh_d, c)
    check("rehearsal: supplier email goes to the owner, marked, and nothing is tagged",
          len(log) == 1 and log[0][1] == "owner@example.test"
          and log[0][2].startswith("[REHEARSAL"), log)
    c, log = ctx_for(True)
    out = act(reh_d, c)
    check("rehearsal does not repeat an order it already rehearsed", not log, log)

    hold_d = evaluate(_fake_order("#P5", [_fake_line("NOPE", 1, "25.00", style="NOPE")]),
                      inv, 0, cfg)
    c, log = ctx_for(False)
    act(hold_d, c)
    check("live HOLD: owner notice, then em-hold",
          [x[0] for x in log] == ["mail", "tag"] and log[1] == ("tag", TAG_HOLD), log)
    check("HOLD with a refund (unknown SKU, $25) is copied to refund_cc",
          log[0][3] == "refunds@example.test" and "refund up to $25.00" in log[0][2], log)
    data_d = evaluate(_fake_order("#P7", [_fake_line("2990BP", 1, "29.95", style="")]),
                      inv, 0, cfg)
    c, log = ctx_for(False)
    act(data_d, c)
    check("HOLD with no refund (data problem) is not copied to refund_cc",
          log[0][3] is None, log)
    reh_p = evaluate(_fake_order("#P8", [
        _fake_line("L2316XP", 3, "30.00", style="L2316X"),
        _fake_line("2990BP", 1, "29.95", style="2990")]), inv, 0, cfg)
    c, log = ctx_for(True)
    act(reh_p, c)
    body = c["mailer"].sent[-1].get_content()
    check("rehearsal refund notice goes to the owner only and names refund_cc",
          log[-1][3] is None and "also goes to refunds@example.test" in body, log)
    hold2 = evaluate(_fake_order("#P6", [_fake_line("NOPE", 1, "25.00", style="NOPE")]),
                     inv, 0, cfg)
    c, log = ctx_for(False, FakeMailer(fail=lambda m: True))
    try:
        act(hold2, c)
        raised = False
    except smtplib.SMTPException:
        raised = True
    check("HOLD notice failure leaves the order untagged for the next run",
          raised and not any(x[0] == "tag" for x in log), log)

    class Raw:
        def query(self, *a, **k):
            return {"tagsAdd": {"userErrors": []}}
    refused = 0
    for doc in ('mutation { refundCreate(input: {}) { refund { id } } }',
                'mutation($i: OrderInput!) { orderUpdate(input: $i) { order { id } } }'):
        try:
            TagOnlyAdmin(Raw()).query(doc)
        except ReadOnlyViolation:
            refused += 1
    check("write client refuses refundCreate and orderUpdate", refused == 2)
    check("write client allows tagsAdd", TagOnlyAdmin(Raw()).query(TAGS_ADD, {}) is not None)
    for bad, why in (({}, "send_enabled"),
                     ({"agent": {"send_enabled": True, "send_to": "everyone"}}, "send_to")):
        try:
            send_context(bad)
            ok = False
        except SendRefused as exc:
            ok = why in str(exc)
        check(f"--send refused without a valid {why}", ok)
    try:
        send_context({"agent": {"send_enabled": True, "refund_cc": ["not-an-address"]}})
        ok = False
    except SendRefused as exc:
        ok = "refund_cc" in str(exc)
    check("--send refused when refund_cc holds a non-address", ok)
    MARKER_DIR = saved_markers

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


def main():
    ap = argparse.ArgumentParser(description="EM order agent (dry run unless --send).")
    ap.add_argument("--order", metavar="N",
                    help="evaluate one order (e.g. 1006) regardless of its tags")
    ap.add_argument("--min-stock", type=int, default=0, metavar="N",
                    help="safety margin: treat the last N units as unavailable")
    ap.add_argument("--send", action="store_true",
                    help="act on decisions. Needs agent.send_enabled in the config "
                         "and IONOS_SMTP_USER/PASSWORD; agent.send_to defaults to "
                         "the owner (rehearsal)")
    ap.add_argument("--scheduled", action="store_true",
                    help="for the timer: sends if agent.send_enabled is true in the "
                         "config, otherwise a dry run; writes a report only when "
                         "there were orders; prunes reports older than 30 days")
    ap.add_argument("--config", metavar="PATH",
                    help=f"config file (default {CONFIG})")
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
