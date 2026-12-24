"""One CPU process per strategy. No database connection."""

import json
import sys
from dataclasses import asdict

from .engine import schedule
from .inputs import InputError, freeze
from .validation import InvalidPlan


def main() -> int:
    job = json.load(sys.stdin.buffer)
    try:
        data = freeze(job["month"], job["version"], job["snapshot"])
        result = schedule(data, (job["strategy"],))
    except (InputError, InvalidPlan):
        return 42
    if not result.candidates:
        return 42
    print(json.dumps([asdict(r) for r in result.candidates[0].rows], default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
