# Order agent on AWS

`order_agent.py` runs unchanged in AWS Lambda every 15 minutes. It replaced the
Windows scheduled task "VelvetTide Order Agent" (disabled 2026-12-16; do not
re-enable it alongside the cloud copy: the two keep separate markers and could
both send the same order).

Account 585008062549, region **us-east-2**, CloudFormation stack
**velvettide-order-agent** (`template.yaml`).

| Piece | Where |
|---|---|
| Function | Lambda `velvettide-order-agent` (python3.12, 5 min timeout, no retries) |
| Timer | EventBridge Scheduler `velvettide-order-agent-every-15-min` |
| Stock file | `s3://velvettide-order-agent-585008062549/inventory/liveinventory.csv` |
| Config (send switches) | `s3://…/config/order_config.json` (same format as `flow/order_config.json`) |
| Crash-safety markers | `s3://…/markers/` (never delete one unless the agent's alert tells you to) |
| Run reports | `s3://…/reports/` (only written when there were orders; deleted after 30 days) |
| Secrets | SSM Parameter Store, SecureString, `/velvettide/order-agent/<NAME>` |
| Logs | CloudWatch `/aws/lambda/velvettide-order-agent` (30 days) |
| Alerts | SNS `velvettide-order-agent-alerts` → email: run failed, no run for an hour, or stock file over 48 h old |

## Common changes

**Fresh stock file (automatic).** Elegant Moments publishes the feed as a direct
link on elegantmomentslingerie.com (b2b site > My account > Downloads > "Live
Inventory Feed CSV"). That host has no bot challenge; the link carries its own HTTP
basic-auth login. Store the whole link, exactly as copied, as SecureString
`/velvettide/order-agent/STOCK_FEED_URL` (never in this public repo). The Lambda then
fetches it at most once an hour, checks it looks like the feed (SKU and QTY_AVAILABLE
columns, 500+ rows), and replaces `inventory/liveinventory.csv`, dated by the feed's
Last-Modified header. A failed fetch keeps the previous file and is logged
("stock feed: FETCH FAILED"); the **velvettide-stock-file-stale** alarm emails you if
the file passes 48 hours. Force a fetch: invoke with `{"refresh_stock": true}`.

Uploading by hand also works. The agent uses the object's `source-mtime` metadata
(epoch seconds) as the file date if set, otherwise the upload time:

    aws s3 cp source/liveinventory.csv s3://velvettide-order-agent-585008062549/inventory/liveinventory.csv --region us-east-2

**Rehearsal (emails come to you).** Add the IONOS mailbox secrets, then set the
config switch:

    aws ssm put-parameter --region us-east-2 --type SecureString --name /velvettide/order-agent/IONOS_SMTP_USER --value chris.velvettide@premierle.com
    aws ssm put-parameter --region us-east-2 --type SecureString --name /velvettide/order-agent/IONOS_SMTP_PASSWORD --value '<password>'

and in `config/order_config.json`: `"agent": {"send_enabled": true, "send_to": "owner"}`.
Done 2026-12-16: secrets stored, rehearsal on, #1009 rehearsed through IONOS.

**Refund notices to the refunds contact.** `"refund_cc": ["<address>"]` under
`agent` in `config/order_config.json` Cc's every notice that involves a customer
refund (a PARTIAL, or a HOLD with money owed). Subject starts `REFUND NEEDED` for
partials. Live mode only; rehearsal notices name them but go to the owner alone.
In Shopify, `tag:em-partial` lists every order shipped short. Set 2026-12-16.

**Rehearse one order** (any order, whatever its tags; only while in rehearsal):

    aws lambda invoke --region us-east-2 --function-name velvettide-order-agent \
        --cli-binary-format raw-in-base64-out --payload '{"rehearse_order": "1009"}' out.json

Shopify Flow tags every paid order `em-sent` within seconds, so scheduled
rehearsal runs find nothing until Flow's tagging is off.

**Go live.** Turn the Shopify Flow forwarding workflow off first, then set
`"send_to": "supplier"`.

**Pause.** Update the stack with `ScheduleState=DISABLED` (or disable the
schedule in the EventBridge Scheduler console). Expect a "not running" alert.

## Redeploying code

    python aws/build.py            # prints out/aws/order-agent-<hash>.zip
    aws s3 cp out/aws/<zip> s3://velvettide-order-agent-585008062549/code/<zip> --region us-east-2
    aws cloudformation deploy --region us-east-2 --stack-name velvettide-order-agent \
        --template-file aws/template.yaml --capabilities CAPABILITY_IAM \
        --parameter-overrides CodeKey=code/<zip>

## Manual runs

    aws lambda invoke --region us-east-2 --function-name velvettide-order-agent --payload '{}' out.json
    aws lambda invoke --region us-east-2 --function-name velvettide-order-agent \
        --cli-binary-format raw-in-base64-out --payload '{"self_test": true}' out.json

See `lambda_handler.py` for how the wrapper maps S3 and SSM onto the agent's files.
