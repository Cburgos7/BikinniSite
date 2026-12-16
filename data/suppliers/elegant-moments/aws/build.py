#!/usr/bin/env python3
"""Build the Lambda zip for the order agent.

    python aws/build.py

Writes out/aws/order-agent-<hash>.zip (gitignored) and prints its name. The
hash is of the contents, so a CloudFormation update only replaces the code when
something changed. Only code goes in: no .env, no inventory, no config, no
customer data. Those live in S3 / Parameter Store.
"""
import hashlib
import io
import sys
import zipfile
from pathlib import Path

AWS = Path(__file__).resolve().parent
SUP = AWS.parent
FILES = {
    "lambda_handler.py": AWS / "lambda_handler.py",
    "agent/order_agent.py": SUP / "order_agent.py",
    "agent/push_products.py": SUP / "push_products.py",
    "agent/flow/render_order.py": SUP / "flow" / "render_order.py",
    "agent/flow/render_test.py": SUP / "flow" / "render_test.py",
    "agent/flow/supplier-order-email.liquid": SUP / "flow" / "supplier-order-email.liquid",
}


def build():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for arc, src in sorted(FILES.items()):
            info = zipfile.ZipInfo(arc, date_time=(2020, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, src.read_bytes())
    data = buf.getvalue()
    out = SUP / "out" / "aws"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"order-agent-{hashlib.sha256(data).hexdigest()[:12]}.zip"
    path.write_bytes(data)
    return path


if __name__ == "__main__":
    p = build()
    print(p.name)
    print(p, file=sys.stderr)
