# Launch checklist — target Mon Jan 11, 2027

Audited 2026-12-09 against the live store (read-only Admin API) and the repo.
Launching by Jan 11 leaves three weeks of Valentine's selling before the
Jan 31 order-by date (see `.planning/research/VALENTINES.md`).

Legend: ✅ done · ⚠️ needs the owner · 🔧 Claude can do once approved

## Must have before real orders

| # | Item | State | Who |
|---|---|---|---|
| 1 | Real payment provider; turn off the test gateway | Test gateway only — every order so far is `test: true` | ⚠️ Owner (Settings → Payments) |
| 2 | Shipping rate set to **free on every order** | Theme says free; admin rate unverified (app lacks `read_shipping`) | ⚠️ Owner (Settings → Shipping and delivery) |
| 3 | Shipping policy updated to "free on every order" | Draft in `.planning/research/POLICIES.md` §B | ⚠️ Owner (Settings → Policies) |
| 4 | Order forwarding to Elegant Moments switched on | 2026-12-17: email agent runs in AWS in **rehearsal** (emails come to owner; refunds will Cc Jim). Flow still tags every order `em-sent`, so rehearsals only run by hand | ⚠️ Owner: check rehearsal mail arrived, get EM's OK on ship-the-rest, turn Flow off · 🔧 then switch the agent to the supplier |
| 5 | Verify `premierle.com` as a Shopify email sender (CNAME + DMARC at IONOS) | Not done; order mail goes out via shopifyemail.com and can be filtered silently | ⚠️ Owner (DNS) |
| 6 | Custom domain | **Primary domain is still `velvet-tide-2.myshopify.com`** | ⚠️ Owner buys/connects; decide which domain |
| 7 | Refund, shipping and terms policies published | Drafts in `POLICIES.md`; can't read live policies (no `read_legal_policies`) | ⚠️ Owner pastes, or grants scope |
| 8 | Remove store password / open the storefront | Check Online Store → Preferences | ⚠️ Owner |
| 9 | Place one real order end to end (real card, refund after) | — | ⚠️ Owner |

## Should have

| # | Item | State | Who |
|---|---|---|---|
| 10 | Klaviyo company ID | `KLAVIYO_COMPANY_ID_PLACEHOLDER` in `config/settings_data.json` (script is skipped while it's a placeholder) | ⚠️ Owner provides ID, 🔧 set it |
| 11 | Google Analytics 4 ID | `G-XXXXXXXXXX` placeholder | ⚠️ Owner creates property, 🔧 set it |
| 12 | UpPromote merchant ID | Placeholder — but the UpPromote app embed is installed, which may make the theme setting unnecessary. Confirm referral links track on a test order | 🔧 verify |
| 13 | Brand Ambassadors page | ✅ Live at /pages/brand-ambassadors, linked in the footer | ⚠️ Gmail address in the theme editor |
| 14 | Valentine's collection and home page | ✅ /collections/valentines live; home page row added | ⚠️ post per `research/VALENTINES-SOCIAL.md` |
| 15 | 10 draft hosiery products | ✅ 2026-12-10: photos attached from the hosiery image set, published, added to /hosiery — 0 drafts left | — |
| 16 | `sale` collection is empty but linked from the nav | 0 products | ⚠️ decide: hide link or add items |
| 17 | Re-pull supplier inventory before launch | ✅ 2026-12-17: feed auto-fetched hourly in AWS; store synced (`sync_stock.py`), 40 new products live, 20 repriced, 70 sold out. Re-run `sync_stock.py` before launch | 🔧 |
| 18 | Compare-at prices (show a "was" price)? | Open question from repricing | ⚠️ decide |

## Done

- ✅ Theme v1.0 (6 phases); 713 Elegant Moments products with photos (40 added 2026-12-17)
- ✅ Free shipping copy and 6× pricing ($29.95 floor) live — 2026-12-09
- ✅ Affiliate signup embedded on /pages/affiliates
- ✅ Flow outbound order email with duplicate guard (`em-sent`)
