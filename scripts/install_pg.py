"""Fetch pinned, project-local PostgreSQL binaries on Windows x64."""

import base64
import hashlib
import subprocess
import tarfile
from pathlib import Path

local = Path(__file__).resolve().parents[1] / ".local"
local.mkdir(exist_ok=True)
archive = local / "pg.tgz"
url = "https://registry.npmjs.org/@embedded-postgres/windows-x64/-/windows-x64-16.16.0-beta.19.tgz"
digest = "gZaGX69jDQLBTVfw0NjgmsJvMVSkdaS24z/jXRgfpQX4oiQ2KGIGsxEpAleCGGYC7ZxWEZcAo7yGHhE0IXGQhg=="


def verified() -> bool:
    return archive.exists() and hashlib.sha512(archive.read_bytes()).digest() == base64.b64decode(
        digest
    )


if not verified():
    subprocess.run(
        ["curl.exe", "-fSL", "--retry", "3", "-C", "-", url, "-o", str(archive)], check=True
    )
if not verified():
    raise SystemExit("Invalid archive. Check .local/pg.tgz before retrying.")
if not (local / "package/native/bin/pg_ctl.exe").exists():
    with tarfile.open(archive) as source:
        source.extractall(local, filter="data")
print("PostgreSQL archive verified.")
