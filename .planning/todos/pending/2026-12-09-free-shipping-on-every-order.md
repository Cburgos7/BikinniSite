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

- Pricing rule (decided 2026-12-09): **price = 6 × our cost**, so a $5 item
  sells for $30 and a $10 item for $60. Shipping is paid out of that margin.
  Replaces today's 2.75× with a $21.95 floor (commit 28760be, in
  `build_import.py`). Decide whether a minimum price is still needed.
- Check the new price still covers the affiliate commission and any discount
  codes on the cheapest items.
- Change the announcement bar to say free shipping with no threshold, and remove
  the "$X away from free shipping" progress bar from the cart drawer.
- Set Shopify's shipping rate to free for every order (Settings → Shipping).
- Update the shipping policy and FAQ copy to match.

## Progress (2026-12-09)

- [x] Theme copy: announcement bar, ticker, cart drawer and cart page say free
      shipping on every order; threshold settings and progress bar removed.
- [x] Pricing rule: 6x cost with a $29.95 floor in `build_import.py`.
- [x] Shipping policy draft in `.planning/research/POLICIES.md` updated.
- [ ] Shopify admin: set the shipping rate to free for every order
      (Settings → Shipping and delivery), and paste the updated shipping policy.
- [x] Theme live on the storefront (pushed to main 2026-12-09).
- [x] New prices pushed to the live store, all four catalogues; a re-run
      reports 0 variants left to change.
