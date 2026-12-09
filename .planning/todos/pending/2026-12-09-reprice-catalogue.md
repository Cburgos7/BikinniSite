---
created: 2026-12-09
title: Reprice the whole catalogue to the new free-shipping prices
area: pricing, products
files:
  - data/suppliers/elegant-moments/build_import.py
  - scripts/build-product-payload.js
---

## Problem

Once the new pricing rule is settled (see free-shipping todo), every product in
Shopify still has the old 2.75× price.

## Solution

- Change the multiplier to 6× (and revisit the floor) in `build_import.py`, regenerate the import.
- Push the new prices to Shopify through the Admin API pipeline (update
  existing variants rather than recreating products).
- Decide whether to keep a "compare at" price to show a discount.
- Spot-check a few products on the live store afterwards.

Depends on: free-shipping-on-every-order.

## Done 2026-12-09

All four catalogues repriced at 6x with a $29.95 floor and pushed live.
Only the compare-at price question is left open.
