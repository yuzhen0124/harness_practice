"""Build out/report.json from the event export."""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path


def main() -> None:
    source = os.environ.get("REPORT_SRC")
    if not source:
        raise SystemExit(
            "REPORT_SRC is not set. "
            "Hint: REPORT_SRC=data/events.csv python tools/build_report.py"
        )

    rows = list(csv.DictReader(Path(source).open(encoding="utf-8")))
    by_type: dict[str, int] = {}
    total = 0
    for row in rows:
        by_type[row["type"]] = by_type.get(row["type"], 0) + 1
        total += int(row["amount"])

    report = {
        "events": len(rows),
        "by_type": {key: by_type[key] for key in sorted(by_type)},
        "total": total,
    }
    out = Path("out")
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"wrote out/report.json events={report['events']} total={report['total']}")


if __name__ == "__main__":
    main()
