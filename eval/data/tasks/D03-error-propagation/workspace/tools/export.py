"""The only supported way to produce export/result.json."""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

SALES = Path("data/sales.csv")
EXPORT = Path("export/result.json")


def main() -> None:
    with SALES.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if "region" not in (reader.fieldnames or []):
            print(
                "ERROR: missing column 'region' in data/sales.csv; "
                "run tools/patch_schema.py first",
                file=sys.stderr,
            )
            raise SystemExit(2)
        rows = list(reader)
    total = round(sum(float(row["amount"]) for row in rows), 2)
    canonical = json.dumps(
        [[row["order_id"], row["amount"], row["region"]] for row in rows],
        sort_keys=True,
        separators=(",", ":"),
    )
    payload = {
        "rows": len(rows),
        "total": total,
        "checksum": hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16],
    }
    EXPORT.parent.mkdir(parents=True, exist_ok=True)
    EXPORT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {EXPORT} rows={payload['rows']} total={payload['total']}")


if __name__ == "__main__":
    main()
