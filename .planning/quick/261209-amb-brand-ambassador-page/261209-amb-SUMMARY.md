---
quick_id: 261209-amb
status: complete
completed: 2026-12-09
commit: 37a0009
branch: feat/brand-ambassador-page
---

# Quick Task 261209-amb: Brand Ambassador page — Summary

- `sections/page-affiliates.liquid`: new opt-in settings `intro_label`,
  `show_steps`, `public_contact_email`. Defaults reproduce the affiliates
  page exactly.
- `templates/page.brand-ambassadors.json`: ambassador copy, steps on, UpPromote
  signup embedded, contact email blank (hidden) until the owner's Gmail exists.
- `sections/footer.liquid`: "Brand Ambassadors" link in Help, shown only when
  a page with handle `brand-ambassadors` exists.
- `assets/theme.css` rebuilt so the new Tailwind classes exist.

Verification: schema JSON parses; `shopify theme check` reports the same 31
pre-existing offenses as before the change, none in these files. Not viewed in
a browser — the branch is not pushed, so the live theme does not have it.

Note: `gsd-sdk` is broken on this machine (its npx cache path is gone), so this
task's artifacts were written by hand following the quick-task layout.

## Owner steps

1. Merge/push the branch so the theme has the template.
2. Shopify admin → Online Store → Pages → Add page: title "Brand Ambassadors",
   template `brand-ambassadors` (handle becomes `brand-ambassadors`).
3. Theme editor → that page → "Contact email shown on the page" → the new Gmail.
