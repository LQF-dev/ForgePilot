import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import release


class TestRelease(unittest.TestCase):
    def test_template(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for bad in [
                "FORGEPILOT_PASSWORD=short",
                "FORGEPILOT_OTHER_KEY=secret",
                "UNKNOWN=1",
            ]:
                (root / ".env.example").write_text(bad)
                with self.assertRaises(ValueError):
                    release.read(root, ".env.example")

    def test_credential(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "app.py").write_text("value='sk-" + "a" * 28 + "'")
            with self.assertRaises(ValueError):
                release.read(root, "app.py")

    def test_bundle(self):
        with TemporaryDirectory() as tmp:
            path, manifest = release.build(Path(tmp))
            with ZipFile(path) as archive:
                self.assertEqual(
                    archive.read("README.md"), (release.ROOT / "README.md").read_bytes()
                )
                for entry in archive.infolist():
                    name = entry.filename
                    self.assertEqual(entry.create_system, 3, name)
                    self.assertEqual(entry.external_attr >> 16, 0o100644, name)
                    self.assertFalse(name.startswith(("docs/", "change/")))
                    self.assertFalse(
                        set(Path(name).parts)
                        & {".env", ".local", ".git", "node_modules", "recovery.key"}
                    )
                self.assertIn("backend/app/main.py", manifest["files"])
                self.assertIn("web/package-lock.json", manifest["files"])
                for asset in (
                    "logo.svg",
                    "factory.svg",
                    "robot.svg",
                    "icons.svg",
                    "lucide-LICENSE.txt",
                ):
                    name = "web/src/" + asset
                    with self.subTest(asset=asset):
                        self.assertIn(name, manifest["files"])
                        self.assertEqual(archive.read(name), (release.ROOT / name).read_bytes())
            expected = release.digest(path.read_bytes())
            with ZipFile(path, "a") as archive:
                archive.writestr("../bad", "x")
            for sha in [expected, release.digest(path.read_bytes())]:
                with self.assertRaises(ValueError):
                    release.verify(path, sha)

    def test_rejects_owner_only_config(self):
        with TemporaryDirectory() as tmp:
            path, _ = release.build(Path(tmp))
            broken = Path(tmp) / "private.zip"
            with ZipFile(path) as source, ZipFile(broken, "w") as target:
                for entry in source.infolist():
                    data = source.read(entry)
                    if entry.filename == "backend/pyproject.toml":
                        entry.external_attr = 0o100600 << 16
                    target.writestr(entry, data)
            with self.assertRaisesRegex(ValueError, "backend/pyproject.toml"):
                release.verify(broken, release.digest(broken.read_bytes()))


if __name__ == "__main__":
    unittest.main()
