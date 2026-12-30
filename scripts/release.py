"""Build and rehearse a local source candidate. Never publish or read the live .env."""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / ".local/releases"
# Use Unix regular-file metadata even when the release is built on Windows.
ZIP_UNIX = 3
SOURCE_MODE = stat.S_IFREG | 0o644
FIXED = [
    ".env.example",
    ".gitignore",
    ".gitattributes",
    "compose.yaml",
    "pyproject.toml",
    ".github/workflows/foundation.yml",
    "backend/.dockerignore",
    "backend/Dockerfile",
    "backend/pyproject.toml",
    "backend/uv.lock",
    "backend/alembic.ini",
    "backend/migrations/env.py",
    "backend/migrations/script.py.mako",
    "web/.dockerignore",
    "web/Dockerfile",
    "web/index.html",
    "web/nginx.conf",
    "web/package-lock.json",
    "web/package.json",
    "web/src/lucide-LICENSE.txt",
    "web/tsconfig.json",
    "web/vite.config.ts",
    "scripts/dev.py",
    "scripts/init_env.py",
    "scripts/install_pg.py",
    "scripts/postgres.ps1",
    "scripts/smoke.py",
    "scripts/release.py",
    "scripts/rehearse.py",
    "scripts/test_release.py",
    "README.md",
]
TREES = {
    "backend/app": {".py"},
    "backend/tests": {".py"},
    "backend/migrations/versions": {".py"},
    "web/src": {".ts", ".vue", ".css", ".svg"},
}
BLOCK = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|sk-[a-zA-Z0-9_-]{20,}|gh[pousr]_[a-zA-Z0-9]{30,}"
    r"|(?i:FORGEPILOT_\w*(?:PASSWORD|KEY|TOKEN)[ \t]*=[ \t]*[a-z0-9_+/.-]{12,})"
    r"|(?i:https?://[^/\s]+:[^/\s]+@|[a-z]:[\\/]project_company[\\/]|ca[-]mfd[-]plc-|ly[_]orion_center_api)"
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(root, name):
    path = root / name
    if path.resolve() != path or not path.is_file():
        raise ValueError("Missing or linked source: " + name)
    data = path.read_bytes()
    body = data.decode("utf-8")
    if BLOCK.search(body) or "\0" in body:
        raise ValueError("Review source: " + name)
    if name == ".env.example":
        for line in body.splitlines():
            if line.strip() and not re.fullmatch(
                r"FORGEPILOT_(?:MODE=demo|WEB_PORT=18080|[A-Z_]+=)", line
            ):
                raise ValueError("Nonempty environment template")
    return data


def sources(root):
    names = set(FIXED)
    for tree, extensions in TREES.items():
        for path in (root / tree).rglob("*"):
            if path.suffix in extensions and "__pycache__" not in path.parts:
                names.add(path.relative_to(root).as_posix())
    return {name: read(root, name) for name in sorted(names)}


def inventory(files):
    import importlib.metadata as md

    packages = []
    for item in tomllib.loads(files["backend/uv.lock"].decode())["package"]:
        if "registry" not in item["source"]:
            continue
        license_id = None
        try:
            dist = md.distribution(item["name"])
            if dist.version == item["version"]:
                meta = dist.metadata
                license_id = meta.get("License-Expression") or meta.get("License")
                if license_id and len(license_id) > 160:
                    license_id = None
                if not license_id:
                    license_id = " OR ".join(
                        c.split(" :: ")[-1]
                        for c in meta.get_all("Classifier", [])
                        if c.startswith("License ::")
                    )
        except md.PackageNotFoundError:
            pass
        packages.append(["python", item["name"], item["version"], license_id or "REVIEW"])
    for key, item in json.loads(files["web/package-lock.json"])["packages"].items():
        if key:
            packages.append(
                [
                    "npm",
                    key.split("node_modules/")[-1],
                    item["version"],
                    item.get("license") or "REVIEW",
                ]
            )
    return sorted(packages)


def build(out):
    files = sources(ROOT)
    packages = inventory(files)
    files["DEPENDENCIES.json"] = json.dumps(packages, indent=2).encode()
    manifest = {
        "project": "ForgePilot",
        "status": "internal-candidate",
        "revision": "0014",
        "files": {k: digest(v) for k, v in files.items()},
        "dependencies": len(packages),
        "unknown_license": sum(x[-1] == "REVIEW" for x in packages),
    }
    files["MANIFEST.json"] = json.dumps(manifest, sort_keys=True, indent=2).encode()
    path = out / "ForgePilot.zip"
    with ZipFile(path, "x") as z:
        for name, data in sorted(files.items()):
            entry = ZipInfo(name)
            entry.create_system = ZIP_UNIX
            entry.external_attr = SOURCE_MODE << 16
            z.writestr(entry, data, compress_type=ZIP_DEFLATED)
    sha = digest(path.read_bytes())
    (out / "SHA256.txt").write_text(sha + "  ForgePilot.zip\n", encoding="ascii")
    verify(path, sha)
    return path, manifest


def verify(path, expected):
    if digest(path.read_bytes()) != expected:
        raise ValueError("Archive checksum mismatch")
    with ZipFile(path) as z:
        for entry in z.infolist():
            if entry.create_system != ZIP_UNIX or entry.external_attr >> 16 != SOURCE_MODE:
                raise ValueError("Invalid archive permissions: " + entry.filename)
        hashes = json.loads(z.read("MANIFEST.json"))["files"]
        if sorted(z.namelist()) != sorted([*hashes, "MANIFEST.json"]):
            raise ValueError("Unexpected archive entries")
        for name, value in hashes.items():
            if (
                not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", name)
                or ".." in name.split("/")
                or digest(z.read(name)) != value
            ):
                raise ValueError("Invalid archive member")


@contextmanager
def rehearsal_root():
    # initdb relaunches without elevated privileges. Inherit the project ACL.
    base = OUT.resolve()
    if base != ROOT / ".local/releases":
        raise ValueError("Unexpected release directory")
    trial = base / ("trial-" + uuid4().hex[:12])
    trial.mkdir()
    try:
        yield trial
    finally:
        if (
            trial.resolve() == trial
            and not (trial / ".local/pgdata/postmaster.pid").exists()
            and not any((trial / ".local/recovery").glob("*/data/postmaster.pid"))
        ):
            shutil.rmtree(trial)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["build", "rehearse", "verify"])
    parser.add_argument("archive", type=Path, nargs="?")
    args = parser.parse_args()
    if args.action == "verify":
        if not args.archive:
            parser.error("Specify ForgePilot.zip")
        verify(args.archive, args.archive.with_name("SHA256.txt").read_text().split()[0])
        print("Archive verified")
        return
    OUT.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix=datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-"), dir=OUT))
    path, manifest = build(out)
    print(path, flush=True)
    report = {
        "archive_sha256": digest(path.read_bytes()),
        "files": len(manifest["files"]),
        "dependencies": manifest["dependencies"],
        "unknown_license": manifest["unknown_license"],
        "docker": "not_run",
        "public_release": "manual_review_required",
        "rehearsal": "not_run",
    }
    try:
        if args.action == "rehearse":
            report["rehearsal"] = "failed"
            if os.name != "nt":
                raise RuntimeError("Native rehearsal requires Windows")
            with rehearsal_root() as trial:
                with ZipFile(path) as z:
                    z.extractall(trial)
                (trial / ".local").mkdir()
                cache = ROOT / ".local/pg.tgz"
                if cache.is_file():
                    shutil.copyfile(cache, trial / ".local/pg.tgz")
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if not k.upper().startswith(
                        (
                            "FORGEPILOT_",
                            "VITE_",
                            "PG",
                            "PYTHONPATH",
                            "VIRTUAL_ENV",
                            "UV_PROJECT_ENVIRONMENT",
                            "UV_ENV_FILE",
                        )
                    )
                }
                subprocess.run(
                    [sys.executable, "scripts/rehearse.py", str(out)],
                    cwd=trial,
                    env=env,
                    check=True,
                )
            report["rehearsal"] = "passed"
    finally:
        print(json.dumps(report, indent=2))
        (out / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
