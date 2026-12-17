"""AWS Lambda entry point for order_agent.py.

order_agent.py runs here UNCHANGED. It expects its files next to it
(source/liveinventory.csv, flow/order_config.json, out/agent/markers/), and
Lambda's code folder is read-only, so each run:

  1. loads secrets from SSM Parameter Store (PARAM_PATH) into the environment,
     where order_agent's load_env_file() lets them win over a missing .env;
  2. copies the agent code to /tmp/agent and downloads, from the data bucket:
       inventory/liveinventory.csv  -> source/liveinventory.csv
       config/order_config.json     -> flow/order_config.json
       markers/**                   -> out/agent/markers/**
  3. runs `order_agent.py --scheduled` (dry run unless the config's
     agent.send_enabled is true, exactly as on the PC);
  4. uploads run reports to reports/ (expired after 30 days by the bucket).

Crash safety: every marker the agent writes ("sending", "sent", "failed",
"held") is copied to S3 BEFORE the agent continues. If that copy fails, the
agent's own step fails, so an email is never sent without its marker being
durable. A run that dies mid-send leaves "sending" in S3, and the next run
tags the order em-error instead of resending.

One run at a time: Lambda's timeout (5 min) is far below the 15 min schedule,
retries are off, and each run takes an S3 lock (conditional PUT) as well.

Event options (manual invocations only):
  {}                    normal scheduled run
  {"self_test": true}   the agent's offline self-test, no network, no S3 writes
  {"refresh_stock": true}
                        fetch the supplier stock feed now, whatever its age
  {"rehearse_order": "1009"}
                        rehearse ONE order whatever its tags: emails go to the
                        owner only. Refused unless the config is in rehearsal
                        (agent.send_enabled true, agent.send_to "owner").
"""
import datetime as dt
import importlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

BUCKET = os.environ["DATA_BUCKET"]
PARAM_PATH = os.environ.get("PARAM_PATH", "/velvettide/order-agent/")
CODE = Path(__file__).resolve().parent / "agent"
WORK = Path("/tmp/agent")
MODULES = ("order_agent", "push_products", "render_order", "render_test")

INVENTORY_KEY = "inventory/liveinventory.csv"
CONFIG_KEY = "config/order_config.json"
MARKER_PREFIX = "markers/"
REPORT_PREFIX = "reports/"
LOCK_KEY = "state/agent.lock"
LOCK_STALE_SECONDS = 10 * 60

s3 = boto3.client("s3")
ssm = boto3.client("ssm")


# ── secrets ──────────────────────────────────────────────────────────────────

def load_secrets():
    names = []
    for page in ssm.get_paginator("get_parameters_by_path").paginate(
            Path=PARAM_PATH, WithDecryption=True, Recursive=False):
        for p in page["Parameters"]:
            key = p["Name"].rsplit("/", 1)[-1]
            os.environ[key] = p["Value"]
            names.append(key)
    print(f"secrets loaded: {', '.join(sorted(names)) or 'none'}")


# ── supplier stock feed ──────────────────────────────────────────────────────

FEED_REFRESH_SECONDS = 55 * 60   # at most about once an hour
FEED_MIN_ROWS = 500


def _fetch_feed(url):
    """GET the feed. The supplier's link carries HTTP basic auth in the URL
    (user:pass@host); urllib needs it as a header. Never log the URL."""
    import base64
    import urllib.request
    from email.utils import parsedate_to_datetime
    from urllib.parse import urlsplit, urlunsplit, unquote

    parts = urlsplit(url)
    host = parts.hostname + (f":{parts.port}" if parts.port else "")
    req = urllib.request.Request(
        urlunsplit((parts.scheme, host, parts.path, parts.query, "")),
        headers={"User-Agent": "VelvetTide-order-agent/1.0"})
    if parts.username:
        token = f"{unquote(parts.username)}:{unquote(parts.password or '')}"
        req.add_header("Authorization",
                       "Basic " + base64.b64encode(token.encode()).decode())
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = resp.read()
        lm = resp.headers.get("Last-Modified")
    source_ts = time.time()
    if lm:
        try:
            source_ts = min(source_ts, parsedate_to_datetime(lm).timestamp())
        except (TypeError, ValueError):
            pass
    return body, source_ts, bool(lm)


def _check_feed(body):
    import csv
    import io
    text = body.decode("utf-8-sig", errors="replace")
    rows = list(csv.reader(io.StringIO(text)))
    header = [h.strip().upper() for h in rows[0]] if rows else []
    if "SKU" not in header or "QTY_AVAILABLE" not in header:
        raise ValueError(f"not the stock feed (header {header[:6]})")
    if len(rows) - 1 < FEED_MIN_ROWS:
        raise ValueError(f"only {len(rows) - 1} rows (expected {FEED_MIN_ROWS}+)")
    return len(rows) - 1


def refresh_inventory(force=False):
    """Keep s3://.../inventory/liveinventory.csv fresh from the supplier feed
    (STOCK_FEED_URL in Parameter Store). Any failure keeps the previous file:
    orders still run, and the stale-stock alarm reports it after 48 hours."""
    url = os.environ.get("STOCK_FEED_URL")
    if not url:
        print("stock feed: STOCK_FEED_URL not set; using the uploaded file")
        return
    try:
        head = s3.head_object(Bucket=BUCKET, Key=INVENTORY_KEY)
        fetched = float(head.get("Metadata", {}).get("fetched-at", 0))
    except ClientError:
        fetched = 0
    if not force and time.time() - fetched < FEED_REFRESH_SECONDS:
        return
    try:
        body, source_ts, has_lm = _fetch_feed(url)
        n = _check_feed(body)
    except Exception as exc:  # never let the feed stop order handling
        msg = str(exc).replace(url, "<feed url>")
        print(f"stock feed: FETCH FAILED, keeping the previous file: "
              f"{type(exc).__name__}: {msg[:200]}")
        return
    s3.put_object(Bucket=BUCKET, Key=INVENTORY_KEY, Body=body,
                  ContentType="text/csv",
                  Metadata={"source-mtime": str(int(source_ts)),
                            "fetched-at": str(int(time.time())),
                            "source": "supplier-feed"})
    age_h = (time.time() - source_ts) / 3600
    print(f"stock feed: refreshed, {n} rows, file dated "
          f"{dt.datetime.utcfromtimestamp(source_ts).isoformat(timespec='minutes')}Z "
          f"({age_h:.1f} h old{'' if has_lm else ', no Last-Modified: using fetch time'})")


# ── lock ─────────────────────────────────────────────────────────────────────

def take_lock(run_id):
    body = json.dumps({"run": run_id, "at": time.time()}).encode()
    for _ in range(2):
        try:
            s3.put_object(Bucket=BUCKET, Key=LOCK_KEY, Body=body, IfNoneMatch="*")
            return
        except ClientError as exc:
            if exc.response["Error"]["Code"] not in ("PreconditionFailed", "412"):
                raise
        held = s3.head_object(Bucket=BUCKET, Key=LOCK_KEY)
        age = time.time() - held["LastModified"].timestamp()
        if age < LOCK_STALE_SECONDS:
            raise RuntimeError(f"another run holds s3://{BUCKET}/{LOCK_KEY} "
                               f"({age:.0f}s old); skipping this run")
        print(f"removing stale lock ({age:.0f}s old)")
        s3.delete_object(Bucket=BUCKET, Key=LOCK_KEY)
    raise RuntimeError("could not take the run lock")


def release_lock():
    try:
        s3.delete_object(Bucket=BUCKET, Key=LOCK_KEY)
    except ClientError as exc:
        print(f"!! could not release lock: {exc}", file=sys.stderr)


# ── files ────────────────────────────────────────────────────────────────────

def download(key, dest, keep_source_mtime=False):
    """Fetch one object. Returns False if it does not exist."""
    try:
        obj = s3.get_object(Bucket=BUCKET, Key=key)
    except ClientError as exc:
        if exc.response["Error"]["Code"] in ("NoSuchKey", "404"):
            return False
        raise
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(obj["Body"].read())
    if keep_source_mtime:
        # The agent judges stock freshness by file mtime. Use the time the
        # supplier file was downloaded (set on upload as metadata source-mtime),
        # falling back to the S3 upload time.
        meta = obj.get("Metadata", {})
        ts = float(meta["source-mtime"]) if "source-mtime" in meta \
            else obj["LastModified"].timestamp()
        os.utime(dest, (ts, ts))
    return True


def prepare():
    shutil.rmtree(WORK, ignore_errors=True)
    shutil.copytree(CODE, WORK)
    if not download(INVENTORY_KEY, WORK / "source" / "liveinventory.csv",
                    keep_source_mtime=True):
        raise RuntimeError(f"missing s3://{BUCKET}/{INVENTORY_KEY}")
    if not download(CONFIG_KEY, WORK / "flow" / "order_config.json"):
        print(f"note: no s3://{BUCKET}/{CONFIG_KEY}; agent defaults apply (dry run)")
    n = 0
    for page in s3.get_paginator("list_objects_v2").paginate(
            Bucket=BUCKET, Prefix=MARKER_PREFIX):
        for o in page.get("Contents", []):
            rel = o["Key"][len(MARKER_PREFIX):]
            if rel and not rel.endswith("/"):
                download(o["Key"], WORK / "out" / "agent" / "markers" / rel)
                n += 1
    print(f"markers restored: {n}")


def import_agent(durable=True):
    for m in MODULES:
        sys.modules.pop(m, None)
    for p in (str(WORK), str(WORK / "flow")):
        if p not in sys.path:
            sys.path.insert(0, p)
    agent = importlib.import_module("order_agent")
    if not durable:
        return agent

    original = agent._write_marker
    marker_root = agent.MARKER_DIR

    def durable_write_marker(path, state, **extra):
        original(path, state, **extra)
        key = MARKER_PREFIX + Path(path).relative_to(marker_root).as_posix()
        s3.put_object(Bucket=BUCKET, Key=key, Body=Path(path).read_bytes(),
                      ContentType="application/json")

    agent._write_marker = durable_write_marker
    return agent


def upload_reports(agent):
    for f in sorted(agent.OUT_DIR.glob("run-*.*")):
        s3.upload_file(str(f), BUCKET, REPORT_PREFIX + f.name)
        print(f"report uploaded: s3://{BUCKET}/{REPORT_PREFIX}{f.name}")


# ── entry point ──────────────────────────────────────────────────────────────

def run_main(agent, argv):
    sys.argv = ["order_agent.py"] + argv
    try:
        rc = agent.main()
    except SystemExit as exc:
        rc = exc.code
    if rc not in (0, None):
        raise RuntimeError(f"order_agent exited with {rc!r}")
    return 0


def report_stock_age():
    """Log the stock file's age as a CloudWatch metric (embedded metric
    format: a JSON log line, no extra permission). The StaleStockAlarm emails
    the owner when it passes 48 hours and again when a fresh file arrives."""
    path = WORK / "source" / "liveinventory.csv"
    hours = (time.time() - path.stat().st_mtime) / 3600
    print(json.dumps({
        "_aws": {"Timestamp": int(time.time() * 1000), "CloudWatchMetrics": [{
            "Namespace": "VelvetTide/OrderAgent",
            "Dimensions": [["Function"]],
            "Metrics": [{"Name": "StockAgeHours", "Unit": "None"}]}]},
        "Function": "velvettide-order-agent",
        "StockAgeHours": round(hours, 2),
    }))


def handler(event, context):
    event = event or {}
    if event.get("self_test"):
        shutil.rmtree(WORK, ignore_errors=True)
        shutil.copytree(CODE, WORK)
        agent = import_agent(durable=False)
        return {"self_test": run_main(agent, ["--self-test"])}

    run_id = getattr(context, "aws_request_id", "local")
    print(f"run {run_id} at {dt.datetime.now().isoformat(timespec='seconds')}")
    take_lock(run_id)
    try:
        load_secrets()
        refresh_inventory(force=bool(event.get("refresh_stock")))
        prepare()
        report_stock_age()
        argv = ["--scheduled"]
        if event.get("rehearse_order"):
            cfg_path = WORK / "flow" / "order_config.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
            a = cfg.get("agent") or {}
            if not (a.get("send_enabled") is True and a.get("send_to", "owner") == "owner"):
                raise RuntimeError("rehearse_order needs the config in rehearsal mode "
                                   '(agent.send_enabled true, agent.send_to "owner")')
            argv = ["--send", "--order", str(event["rehearse_order"])]
        agent = import_agent()
        try:
            rc = run_main(agent, argv)
        finally:
            upload_reports(agent)
        return {"ok": rc == 0}
    finally:
        release_lock()
