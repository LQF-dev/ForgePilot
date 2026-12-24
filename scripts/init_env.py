"""Create this checkout's dedicated, untracked credentials once."""

import secrets
from pathlib import Path

root = Path(__file__).resolve().parents[1]
with (root / ".env").open("x", encoding="utf-8") as f:
    f.write(
        (root / ".env.example")
        .read_text()
        .replace("FORGEPILOT_PASSWORD=", "FORGEPILOT_PASSWORD=" + secrets.token_hex(24))
    )
