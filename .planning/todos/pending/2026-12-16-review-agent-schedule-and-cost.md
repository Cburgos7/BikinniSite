---
created: 2026-12-16
title: Review the order agent's 15-minute schedule and AWS cost once live
area: drop-ship automation
review_after: 2027-02-11
files:
  - data/suppliers/elegant-moments/aws/template.yaml
  - data/suppliers/elegant-moments/aws/README.md
---

## Why

Owner decision 2026-12-16: keep the agent at every 15 minutes. At launch it
costs ~$0 to run (Lambda free tier; ~$1/month fixed for alarms + one metric),
and faster forwarding means faster delivery and more time to sort out-of-stock
refunds. Check it is still the right call once real orders flow.

## Check (bring up at the start of any session after go-live; first review ~Feb 11 2027)

1. AWS spend: budget `aws-account-monthly-100` (alerts at $50/$80/$100 + forecast)
   and the older `contractr-monthly` ($50). Cost Explorer by service: is any of
   it Lambda / CloudWatch / S3 from `velvettide-order-agent`?
2. Order volume and timing: how many orders a day, and how long from payment to
   the supplier email (run reports in `s3://velvettide-order-agent-585008062549/reports/`).
3. Decide with the owner: keep 15 min, go faster (busy season, e.g. Valentine's),
   or slower (cost ever matters). Change = `ScheduleExpression` in `template.yaml`.
   If slower than hourly, also widen `NotRunningAlarm` (it expects a run every hour).
