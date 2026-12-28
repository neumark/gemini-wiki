import json
import os
import tempfile
import unittest
from dataclasses import replace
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


class IncrementalExportTest(unittest.TestCase):
    def setUp(self):
        repo = tempfile.TemporaryDirectory()
        self.addCleanup(repo.cleanup)
        self.root = Path(repo.name) / "wiki"
        self.path = self.root / "notes/example.md"
        self.manifest = self.root / ".okf-sync.json"
        self.note = sync.KeepNote("123", "Example", "Original", ["okf-wiki"],
                                  updated_at="2026-01-01T10:00:00Z")
        self.notes = [self.note]

    def export(self, *args, expected=0):
        with patch.object(sync, "load_notes_from_gkeepapi", return_value=self.notes):
            result = sync.main(["--email", "test@example.com", "--repo-dir", str(self.root.parent), *args])
        self.assertEqual(result, expected)

    def legacy(self, path, body="Original"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"""---
type: note
title: Example
status: active
path: notes/example.md
timestamp: '2026-01-01T10:00:00Z'
tags: []
---

{body}
""")

    def test_repeat_sync_does_not_write_even_without_timestamp(self):
        self.note.updated_at = None
        self.note.labels.append("food")
        self.note.text = "---\nkeep_id: wrong\n---\nOriginal"
        self.export()
        self.assertEqual(yaml.safe_load(self.path.read_text().split("---")[1])["keep_id"], "123")
        self.note.labels.reverse()
        with patch.object(sync, "atomic_write") as write:
            self.export()
            write.assert_not_called()

    def test_keep_only_edit_and_rename(self):
        self.export()
        self.note.text = "Updated"
        self.export()
        self.assertIn("Updated", self.path.read_text())
        self.note.text = "---\npath: new/place.md\n---\nUpdated"
        self.export()
        self.assertFalse(self.path.exists())
        new = self.root / "new/place.md"
        self.assertIn("path: new/place.md", new.read_text())
        self.assertEqual(list(self.root.rglob("*.md")), [new])
        self.export()

    def test_preserve_git_edit_then_report_both_changed(self):
        self.export()
        before = self.manifest.read_bytes()
        local = self.path.read_text() + "\n[Related](related.md)\n"
        self.path.write_text(local)
        self.export()
        self.note.text = "Different"
        self.notes.append(sync.KeepNote("456", "Other", "New", ["okf-wiki"]))
        with patch.object(sync, "git_commit_and_push") as commit:
            self.export("--push", expected=1)
            commit.assert_not_called()
        self.assertEqual(self.path.read_text(), local)
        self.assertTrue((self.root / "notes/other.md").exists())
        self.assertEqual(json.loads(before)["notes"]["123"],
                         json.loads(self.manifest.read_bytes())["notes"]["123"])
        self.export(expected=1)

    def test_move_alone_is_a_local_change(self):
        self.export()
        moved = self.path.rename(self.root / "elsewhere.md")
        before = moved.read_bytes()
        self.export()
        self.note.title = "Renamed"
        self.export(expected=1)
        self.assertEqual(list(self.root.rglob("*.md")), [moved])
        self.assertEqual(moved.read_bytes(), before)

    def test_missing_on_either_side_never_deletes_or_recreates(self):
        self.export()
        before = self.manifest.read_bytes()
        self.note.labels.clear()
        self.export(expected=1)
        self.assertTrue(self.path.exists())
        self.note.labels.append("okf-wiki")
        self.path.unlink()
        self.export(expected=1)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.manifest.read_bytes(), before)

    def test_collisions_stay_stable_across_order_and_edits(self):
        other = sync.KeepNote("456", "Example", "Other", ["okf-wiki"])
        self.notes.append(other)
        self.export()
        self.notes.reverse()
        self.export()
        other.text = "Edited"
        self.export()
        paths = list(self.root.rglob("*.md"))
        self.assertEqual(len(paths), 2)
        paths.remove(self.path)
        self.assertIn("Original", self.path.read_text())
        self.assertIn("Edited", paths[0].read_text())

    def test_dry_run_does_not_write_or_commit(self):
        with patch.object(sync, "git_commit_and_push") as commit:
            self.export("--dry-run", "--commit")
            commit.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_migrate_legacy_then_update(self):
        self.legacy(self.path)
        before = self.path.read_bytes()
        self.export("--dry-run")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(self.manifest.exists())
        self.export()
        self.assertEqual(self.path.read_bytes().replace(b"keep_id: '123'\n", b""), before)
        self.note.text = "Updated"
        self.export()
        self.assertIn("Updated", self.path.read_text())

    def test_migrate_already_moved_article_in_place(self):
        moved = self.root / "elsewhere.md"
        self.legacy(moved)
        self.export()
        self.export()
        self.assertIn("keep_id: '123'", moved.read_text())
        self.assertEqual(list(self.root.rglob("*.md")), [moved])
        self.note.text = "Changed"
        self.export(expected=1)

    def test_edited_legacy_requires_manual_match_and_stays_protected(self):
        moved = self.root / "elsewhere.md"
        self.legacy(moved, "Local")
        before = moved.read_text()
        self.export(expected=1)
        self.assertEqual(moved.read_text(), before)
        self.assertFalse(self.manifest.exists())
        self.assertFalse(self.path.exists())
        moved.write_text(before.replace("---\n", "---\nkeep_id: '123'\n", 1))
        self.export()
        self.note.text = "Changed"
        self.export(expected=1)
        self.assertIn("Local", moved.read_text())
        self.assertFalse(self.path.exists())

    def test_ambiguous_migration_does_not_guess(self):
        self.legacy(self.path)
        self.legacy(self.root / "copy.md")
        self.export(expected=1)
        self.assertFalse(self.manifest.exists())
        self.assertNotIn("keep_id", self.path.read_text())
        (self.root / "copy.md").unlink()
        self.notes.append(replace(self.note, note_id="456"))
        self.export(expected=1)
        self.assertFalse(self.manifest.exists())
        self.assertEqual(list(self.root.rglob("*.md")), [self.path])

    def test_explicit_new_id_does_not_overwrite_unmatched_file(self):
        self.legacy(self.root / "notes/unrelated.md", "Local")
        self.export("--allow-new", "123")
        self.assertTrue(self.path.exists())
        self.assertIn("Local", (self.root / "notes/unrelated.md").read_text())
        self.note.title = "Unrelated"
        self.export(expected=1)
        self.assertTrue(self.path.exists())
        self.assertIn("Local", (self.root / "notes/unrelated.md").read_text())

    def test_unmanaged_destination_is_protected(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("Personal file")
        self.export(expected=1)
        self.assertEqual(self.path.read_text(), "Personal file")
        self.assertFalse(self.manifest.exists())

    def test_duplicate_id_and_corrupt_state_fail_closed(self):
        self.export()
        before = self.path.read_bytes()
        self.note.text = "Edited"
        copy = self.root / "copy.md"
        copy.write_bytes(before)
        self.export(expected=1)
        copy.unlink()
        self.manifest.write_text("{")
        self.export(expected=1)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.manifest.read_text(), "{")

    def test_existing_collision_suffix_survives_migration_and_update(self):
        other = replace(self.note, note_id="456", text="Other")
        self.notes.append(other)
        self.legacy(self.path, "Other")
        suffixed = self.root / "notes/example-a665a4.md"
        self.legacy(suffixed)
        suffixed.write_text(suffixed.read_text().replace("example.md", suffixed.name))
        self.export()
        self.assertIn("keep_id: '456'", self.path.read_text())
        self.assertIn("keep_id: '123'", suffixed.read_text())
        self.note.text = "Updated"
        self.export()
        self.assertIn("Updated", suffixed.read_text())
        self.assertEqual(len(list(self.root.rglob("*.md"))), 2)

    def test_invalid_path_aborts_before_applying_planned_writes(self):
        self.notes.append(replace(self.note, note_id="456", text="---\npath: ../outside.md\n---\n"))
        self.export(expected=1)
        self.assertFalse(self.root.exists())
        self.assertFalse((self.root.parent / "outside.md").exists())
