"""Check the same path the browser uses. Retry while containers start."""

import json
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

base = "http://127.0.0.1:" + (sys.argv[1] if len(sys.argv) > 1 else "18080")
for _ in range(45):
    try:
        with urlopen(base, timeout=4) as page:
            assert b"ForgePilot" in page.read()
        with urlopen(base + "/api/health/ready", timeout=4) as response:
            data = json.load(response)
        if data["worker"] and data["revision"] == "0014" and len(data["roles"]) == 3:
            print("ForgePilot demo OK", base)
            break
    except (URLError, TimeoutError):
        pass
    time.sleep(2)
else:
    raise SystemExit("Demo not ready. Check API, migration, seed and worker logs.")
