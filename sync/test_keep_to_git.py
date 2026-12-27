import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from sync import keep_to_git as sync


class WikiExportTest(unittest.TestCase):
    def test_keep_credentials(self):
        with tempfile.TemporaryDirectory() as repo:
            env = Path(repo) / ".env"
            args = ["--repo-dir", repo]
            with patch.object(sync, "ENV_FILE", env), patch.dict(os.environ, clear=True), \
                    patch.object(sync, "load_notes_from_gkeepapi", return_value=[]) as load:
                sync.main(args + ["--email", "cli@example.com", "--master-token", "cli"])
                load.assert_called_with("cli@example.com", "cli")
                env.write_text("GKEEP_EMAIL=file@example.com\nGKEEP_MASTER_TOKEN='file'\n")
                sync.main(args)
                load.assert_called_with("file@example.com", "file")
                os.environ.update(GKEEP_EMAIL="shell@example.com", GKEEP_MASTER_TOKEN="shell")
                sync.main(args)
                load.assert_called_with("shell@example.com", "shell")
                sync.main(args + ["--email", "cli@example.com", "--master-token", "cli"])
                load.assert_called_with("cli@example.com", "cli")

    def test_repeat_sync_preserves_bundle_and_note_metadata(self):
        note = sync.KeepNote(
            "1", "Fallback", """---
type: guide title: A: B & C status: active path: okf/test.md timestamp: 2026-12-17T10:56:00Z tags:
- design
---
Body""", ["okf-wiki"],
        )
        with tempfile.TemporaryDirectory() as repo:
            root = Path(repo) / "wiki"
            root.mkdir()
            source = Path(__file__).resolve().parents[1] / "wiki"
            for name in ("immediately.run.json", "home.mdx"):
                (root / name).write_bytes((source / name).read_bytes())
            before = {p: p.read_bytes() for p in root.iterdir()}
            self.assertEqual(json.loads((root / "immediately.run.json").read_text())["kind"], "wiki")
            with patch.object(sync, "load_notes_from_gkeepapi", return_value=[note]):
                for _ in range(2):
                    self.assertEqual(sync.main(["--email", "test@example.com", "--repo-dir", repo]), 0)
            self.assertEqual(list(root.rglob("*.md")), [root / "okf/test.md"])
            for p, data in before.items():
                self.assertEqual(p.read_bytes(), data)
            _, header, body = (root / "okf/test.md").read_text().split("---", 2)
            fields = yaml.safe_load(header)
            self.assertEqual(fields["title"], "A: B & C")
            self.assertEqual(fields["tags"], ["design"])
            self.assertEqual(fields["type"], "guide")
            self.assertEqual(body.strip(), "Body")

    def test_path_cannot_escape_bundle(self):
        note = sync.KeepNote("1", "Example", "", [])
        with self.assertRaises(ValueError):
            sync.resolve_target_path(note, {"path": "../README.md"}, Path("wiki"), set())
