---
created: 2026-12-09
title: Look into an email agent that forwards orders to the wholesaler
area: drop-ship automation
files:
  - data/suppliers/elegant-moments/flow/SETUP.md
---

## Problem

Today Shopify Flow emails each paid order to our IONOS inbox, and we forward
that template to Elegant Moments by hand. Nobody checks stock before the order
goes out, and out-of-stock orders have no defined process.

## Solution

Research an agent that sits in the middle of the email process:
1. Reads the order email when it arrives in the IONOS inbox.
2. Checks Elegant Moments stock for every item.
3. All in stock: approves it and sends the order template to the wholesaler.
4. Anything out of stock: does not send; tells us which items and the refund
   amount owed to the customer.

Questions to answer:
- How to read the IONOS inbox (IMAP) and send (SMTP), or skip email entirely and
  trigger from a Shopify order webhook.
- Where stock comes from: Elegant Moments' B2B site, a feed, or a spreadsheet.
- Where the agent runs and what it costs per order.
- Keep the existing `em-sent` duplicate guard so an order is never sent twice.
