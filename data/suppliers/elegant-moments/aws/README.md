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

**Fresh stock file.** The supplier's B2B site is behind Cloudflare bot protection,
so the file can't be fetched by a script: download it by hand from
b2b.elegantmoments.com (My account, Downloads) on the PC. The Windows task
**VelvetTide Stock Watch** (`stock_watch.ps1`, every 10 min, while logged in) sees
the newest `*inventory*.csv` in Downloads, checks it looks like the feed, copies it to
`source/liveinventory.csv` and uploads it with its download time as `source-mtime`.
Log: `out/stock_watch.log`. The **velvettide-stock-file-stale** alarm emails you
when the file in S3 is over 48 hours old, and again (OK) when a fresh one lands.
The Lambda logs the age as metric `VelvetTide/OrderAgent` `StockAgeHours`.

Uploading by hand also works. The agent uses the object's `source-mtime` metadata
(epoch seconds) as the file date if set, otherwise the upload time:

    aws s3 cp source/liveinventory.csv s3://velvettide-order-agent-585008062549/inventory/liveinventory.csv --region us-east-2

**Rehearsal (emails come to you).** Add the IONOS mailbox secrets, then set the
config switch:

    aws ssm put-parameter --region us-east-2 --type SecureString --name /velvettide/order-agent/IONOS_SMTP_USER --value chris.velvettide@premierle.com
    aws ssm put-parameter --region us-east-2 --type SecureString --name /velvettide/order-agent/IONOS_SMTP_PASSWORD --value '<password>'

and in `config/order_config.json`: `"agent": {"send_enabled": true, "send_to": "owner"}`.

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
