---
created: 2026-12-09
title: Make a Brand Ambassador page where people can sign up as affiliates
area: affiliates, storefront
files:
  - sections/page-affiliates.liquid
  - templates/page.affiliates.json
---

## Problem

We want a Brand Ambassador page that lets people sign up to be affiliates and
gives them a Gmail address to contact us.

## Solution

- An affiliates page already exists at `/pages/affiliates`, with the UpPromote
  signup form embedded (Oct 7). Decide whether to rebrand it as
  "Brand Ambassadors" (new URL, keep a redirect) or build a separate page.
- Keep the UpPromote signup form as the way to sign up.
- Create the Gmail address and show it on the page as the contact.
- Link the page from the header/footer.
