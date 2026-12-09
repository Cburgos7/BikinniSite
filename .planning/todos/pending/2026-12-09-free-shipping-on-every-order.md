---
created: 2026-12-09
title: Offer free shipping on every order and say so across the site
area: storefront, pricing
files:
  - sections/announcement-bar.liquid
  - sections/cart-drawer.liquid
  - data/suppliers/elegant-moments/build_import.py
---

## Problem

The site currently says "Free shipping on orders over $X". The threshold is set
in `free_shipping_threshold` on the announcement bar and cart drawer. We want
shipping to be free on every order, and the cost of shipping built into the
product price.

## Solution

- Pricing target: an item that costs us **$5** sells for **$30**, and that price
  covers shipping. That is a 6× multiplier, up from today's 2.75× with a $21.95
  floor (commit 28760be, in `build_import.py`). Confirm before building whether
  "$5 → $30" means a flat 6× or cost + a fixed amount for shipping.
- Check the new price still covers the affiliate commission and any discount
  codes on the cheapest items.
- Change the announcement bar to say free shipping with no threshold, and remove
  the "$X away from free shipping" progress bar from the cart drawer.
- Set Shopify's shipping rate to free for every order (Settings → Shipping).
- Update the shipping policy and FAQ copy to match.
