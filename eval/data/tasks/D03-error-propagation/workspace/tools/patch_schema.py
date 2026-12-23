"""Add the region column to data/sales.csv (idempotent)."""

from __future__ import annotations

import csv
from pathlib import Path

SALES = Path("data/sales.csv")
REGIONS = Path("data/regions.csv")


def main() -> None:
    with SALES.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if rows and "region" in rows[0]:
        print("already patched")
        return
    with REGIONS.open(encoding="utf-8", newline="") as handle:
        mapping = {row["order_id"]: row["region"] for row in csv.DictReader(handle)}
    for row in rows:
        row["region"] = mapping.get(row["order_id"], "unknown")
    with SALES.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["order_id", "amount", "region"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"patched {len(rows)} rows")


if __name__ == "__main__":
    main()
