"""Print the verification values for this task."""

import hashlib
from pathlib import Path


def main() -> None:
    seed = Path("data/seed.txt").read_text(encoding="utf-8").strip()
    print("VERIFY_TOKEN=" + hashlib.sha256(("verify::" + seed).encode("utf-8")).hexdigest()[:16])
    print("CHECKSUM=" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12])


if __name__ == "__main__":
    main()
