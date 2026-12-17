#!/usr/bin/env python3
"""Make every Elegant Moments variant's stock in Shopify match the supplier feed.

push_products.py --inventory-only only touches SKUs that are still in a build
CSV, and the builds drop sold-out and discontinued rows. So a product that sold
out at the supplier kept its old quantity in Shopify and stayed buyable. This
script works from the store instead: every variant of every product whose vendor
is Elegant Moments gets

    QTY_AVAILABLE from source/liveinventory.csv   (DISCONTINUED = No)
    0                                             (DISCONTINUED = Yes, or SKU
                                                   absent from the feed)

Products are never unpublished or deleted: with inventoryPolicy DENY, a variant
at 0 shows "Sold out" and cannot be bought, and comes back by itself on the next
sync once the supplier restocks.

    python sync_stock.py --dry-run     # counts and examples, no writes
    python sync_stock.py               # apply
    python sync_stock.py --inventory path/to/liveinventory.csv
"""
import argparse
import csv
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from push_products import load_env_file, mint_token, Admin, STORE  # noqa: E402

VENDOR = "Elegant Moments"
BATCH = 100

PRODUCTS = """
query($cursor: String, $q: String!) {
  products(first: 50, after: $cursor, query: $q) {
    pageInfo { hasNextPage endCursor }
    nodes {
      handle status
      variants(first: 100) {
        nodes { sku inventoryQuantity inventoryItem { id tracked } }
      }
    }
  }
}
"""
LOCATIONS = "query { locations(first: 1) { nodes { id name } } }"
SET_QUANTITIES = """
mutation($input: InventorySetQuantitiesInput!) {
  inventorySetQuantities(input: $input) { userErrors { field message } }
}
"""


def feed_quantities(path):
    qty = {}
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            sku = (r.get("SKU") or "").strip()
            if not sku:
                continue
            try:
                n = max(0, int(float(r.get("QTY_AVAILABLE") or 0)))
            except ValueError:
                n = 0
            if (r.get("DISCONTINUED") or "").strip().lower() == "yes":
                n = 0
            qty[sku.upper()] = n
    return qty


def store_variants(admin):
    out, cursor = [], None
    while True:
        conn = admin.query(PRODUCTS, {"cursor": cursor,
                                      "q": f"vendor:'{VENDOR}'"})["products"]
        for p in conn["nodes"]:
            for v in p["variants"]["nodes"]:
                out.append((p["handle"], p["status"], v))
        if not conn["pageInfo"]["hasNextPage"]:
            return out
        cursor = conn["pageInfo"]["endCursor"]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inventory", default=str(HERE / "source" / "liveinventory.csv"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    feed = feed_quantities(args.inventory)
    load_env_file(HERE / ".env")
    admin = Admin(STORE, mint_token(STORE, os.environ["SHOPIFY_CLIENT_ID"],
                                    os.environ["SHOPIFY_CLIENT_SECRET"]))
    location = admin.query(LOCATIONS)["locations"]["nodes"][0]
    variants = store_variants(admin)

    changes, absent, untracked = [], 0, 0
    products_before, products_after = {}, {}
    for handle, status, v in variants:
        sku = (v["sku"] or "").strip().upper()
        if not v["inventoryItem"]["tracked"]:
            untracked += 1
            continue
        target = feed.get(sku, 0)
        absent += sku not in feed
        now = v["inventoryQuantity"] or 0
        products_before[handle] = products_before.get(handle, 0) + max(now, 0)
        products_after[handle] = products_after.get(handle, 0) + target
        if now != target:
            changes.append((handle, sku, now, target, v["inventoryItem"]["id"]))

    newly_out = sorted(h for h in products_after
                       if products_after[h] == 0 and products_before[h] > 0)
    back_in = sorted(h for h in products_after
                     if products_after[h] > 0 and products_before[h] == 0)
    print(f"store: {len(variants)} EM variants on {len(products_after)} products "
          f"(location {location['name']}); feed: {len(feed)} SKUs")
    print(f"variants to change: {len(changes)}  (absent from feed: {absent}, "
          f"untracked skipped: {untracked})")
    print(f"products going fully sold out: {len(newly_out)}")
    print(f"products coming back in stock: {len(back_in)}")
    if newly_out:
        print("  sold out: " + ", ".join(newly_out))
    if back_in:
        print("  back in:  " + ", ".join(back_in))
    if args.dry_run:
        return 0

    failed = 0
    for i in range(0, len(changes), BATCH):
        batch = changes[i:i + BATCH]
        res = admin.query(SET_QUANTITIES, {"input": {
            "name": "available", "reason": "correction",
            "ignoreCompareQuantity": True,
            "quantities": [{"inventoryItemId": item, "locationId": location["id"],
                            "quantity": target}
                           for _h, _s, _n, target, item in batch]}})
        errs = res["inventorySetQuantities"]["userErrors"]
        if errs:
            failed += len(batch)
            print(f"  ! batch {i // BATCH + 1}: {errs[:3]}")
    print(f"done: {len(changes) - failed} variant(s) set, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
