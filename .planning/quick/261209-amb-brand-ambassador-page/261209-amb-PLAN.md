---
quick_id: 261209-amb
mode: quick
created: 2026-12-09
branch: feat/brand-ambassador-page
---

# Quick Task 261209-amb: Brand Ambassador page

Make a Brand Ambassadors page where people sign up as affiliates and can see a
contact email. Reuse the existing affiliates section rather than duplicate it;
`/pages/affiliates` must render exactly as before.

## Task 1 — Extend `sections/page-affiliates.liquid` (opt-in additions)

- New settings, all defaulting so the affiliates page is unchanged:
  - `intro_label` (default "Join Our Creator Community", the current string).
  - `show_steps` checkbox, default false: a 3-step "How it works" row
    (Apply → Share your link and code → Earn).
  - `public_contact_email` text, blank by default: when set, an always-visible
    "Questions? Email …" line with a mailto. Hidden when blank. No address is
    invented — the owner is creating a Gmail.
- verify: affiliates template has none of the new settings → identical markup.

## Task 2 — `templates/page.brand-ambassadors.json`

- Uses the `page-affiliates` section with heading "Become a Brand Ambassador",
  ambassador subtitle, `show_steps: true`, same UpPromote registration URL.

## Task 3 — Footer link

- Add "Brand Ambassadors" to the footer Help column, guarded by
  `pages['brand-ambassadors'].id` like the existing links, so it appears only
  once the owner creates the page.

## Owner steps (not code)

- Shopify admin → Online Store → Pages → Add page, title "Brand Ambassadors",
  handle `brand-ambassadors`, template `brand-ambassadors`.
- Theme editor → that page → set the contact email once the Gmail exists.
