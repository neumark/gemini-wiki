import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import gkeepapi

from sync import git_to_keep as push, keep_to_git as pull, wiki_links


class WriteBackTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "wiki"
        self.manifest = self.root / ".okf-sync.json"
        self.keep = gkeepapi.Keep()
        self.label = self.keep.createLabel("okf-wiki")
        self.note = self.keep.createNote("Bread", "---\nsource: family\n---\nMix flour.")
        self.note.labels.add(self.label)
        self.note.pinned = True
        self.private = self.keep.createNote("Private", "Never export this.")
        self.path = self.root / "notes/bread.md"
        self.export()

    def export(self):
        notes = [pull.read_note(n) for n in push.selected(self.keep, "okf-wiki").values()]
        return pull.export_notes(self.root, notes, False, set())

    def command(self, *args, expected=0, sync_effect=None):
        output = io.StringIO()
        with patch.object(pull, "connect_keep", return_value=self.keep), \
                patch.object(self.keep, "sync", side_effect=sync_effect) as sync, \
                redirect_stdout(output), redirect_stderr(output):
            code = push.main(["--repo-dir", str(self.root.parent), "--email", "test@example.org", *args])
        self.assertEqual(code, expected, output.getvalue())
        if "--apply" not in args or (expected and not sync_effect):
            sync.assert_not_called()
        return output.getvalue()

    def edit(self):
        self.path.write_text(self.path.read_text().replace("Mix flour.", "Knead for ten minutes."))

    def overview(self):
        page = self.root / "baking.md"
        page.write_text("""---
title: Baking
type: guide
status: active
timestamp: '2026-01-02T03:04:05Z'
tags: [bread]
path: baking.md
---

## Related articles

- [Bread](notes/bread.md) — Kneading
""")
        return page

    def test_move_review_apply_and_export_again(self):
        self.edit()
        moved = self.path.rename(self.root / "bread.md")
        moved.write_text(moved.read_text().replace("notes/bread.md", "bread.md")
                         .replace("title: Bread", "title: \"Baker's bread: a guide\""))
        before = self.manifest.read_bytes()
        preview = self.command()
        self.assertIn("Knead for ten minutes.", preview)
        self.assertNotIn("Knead for ten minutes.", self.command("--status"))
        self.assertNotIn("Never export this.", preview)
        self.assertEqual(before, self.manifest.read_bytes())
        self.assertIn("Mix flour.", self.note.text)
        plan_id = preview.split("Plan ID: ")[1].strip()
        self.command("--apply", "--expect-plan", plan_id)
        self.assertEqual(self.note.title, "Baker's bread: a guide")
        self.assertIn("Knead for ten minutes.", self.note.text)
        self.assertIn("path: bread.md", self.note.text)
        self.assertIn("source: family", self.note.text)
        self.assertNotIn("keep_id", self.note.text)
        self.assertTrue(self.note.pinned)
        self.assertEqual(self.private.text, "Never export this.")
        self.assertEqual(self.export(), (0, 0))
        self.assertIn("No changes", self.command("--dry-run"))
        self.note.text += "\nMore from Keep."
        self.assertEqual(self.export(), (1, 0))
        self.assertIn("More from Keep.", moved.read_text())
        self.assertEqual(wiki_links.split_article(moved.read_bytes())[0]["title"], "Baker's bread: a guide")
        self.assertFalse(self.path.exists())

    def test_stale_review_and_remote_conflicts_do_not_write(self):
        self.edit()
        plan_id = self.command("--dry-run").split("Plan ID: ")[1].strip()
        self.path.write_text(self.path.read_text() + "Additional edit")
        self.assertIn("Plan differs", self.command("--apply", "--expect-plan", plan_id, expected=1))
        self.note.text = "Changed in Keep"
        self.assertIn("both sides", self.command("--apply", expected=1))
        self.assertEqual(self.note.text, "Changed in Keep")

    def test_create_requires_explicit_path_and_assigns_id_once(self):
        page = self.overview()
        self.assertIn("Skipped", self.command("--apply"))
        self.assertEqual(len(self.keep.all()), 2)
        self.command("--dry-run", "--create", page.name)
        self.assertNotIn("keep_id", page.read_text())
        self.command("--apply", "--create", page.name)
        fields, _ = wiki_links.split_article(page.read_bytes())
        node = self.keep.get(fields["keep_id"])
        self.assertIn(self.label, node.labels.all())
        self.assertEqual(node.title, "Baking")
        self.assertNotIn("keep_id", node.text)
        self.assertEqual(self.export(), (0, 0))
        self.command("--apply", "--create", page.name, expected=1)
        self.assertEqual(len(self.keep.all()), 3)

    def test_no_apply_with_missing_article_label_or_broken_link(self):
        self.edit()
        self.note.labels.remove(self.label)
        self.assertIn("missing labeled Keep", self.command("--apply", expected=1))
        self.note.labels.add(self.label)
        self.export()
        self.path.write_text(self.path.read_text() + "[Unknown](no.md)")
        self.assertIn("missing article", self.command("--apply", expected=1))
        self.path.unlink()
        self.assertIn("missing Markdown", self.command("--apply", expected=1))
        self.assertIn("Mix flour.", self.note.text)

    def test_checklist_blocks_batch_before_mutation(self):
        checklist = self.keep.createList("Groceries", [("Eggs", False)])
        checklist.labels.add(self.label)
        self.export()
        self.edit()
        path = self.root / "notes/groceries.md"
        path.write_text(path.read_text() + "Flour")
        self.assertIn("checklist", self.command("--apply", expected=1))
        self.assertIn("Mix flour.", self.note.text)

    def test_failed_or_unverified_upload_preserves_baseline(self):
        self.edit()
        original = self.manifest.read_bytes()
        self.command("--apply", expected=1, sync_effect=RuntimeError("Offline"))
        self.assertEqual(self.manifest.read_bytes(), original)
        self.assertIn("both sides", self.command("--apply", expected=1))

    def test_failed_create_verification_does_not_duplicate_on_retry(self):
        page = self.overview()
        before = self.manifest.read_bytes()

        def mismatch(resync=False):
            if resync:
                next(n for n in self.keep.all() if n.title == "Baking").text = "Changed elsewhere"

        args = ["--apply", "--create", page.name]
        self.assertIn("Could not verify", self.command(*args, expected=1, sync_effect=mismatch))
        self.assertEqual(self.manifest.read_bytes(), before)
        self.assertNotIn("keep_id", page.read_text())
        self.assertIn("no baseline", self.command(*args, expected=1))
        self.assertEqual(len(self.keep.all()), 3)

    def test_links_to_new_notes_require_including_the_target(self):
        page = self.overview()
        self.path.write_text(self.path.read_text() + "\n[Baking](../baking.md)\n")
        self.assertIn("absent from Keep", self.command("--apply", expected=1))
        self.command("--apply", "--create", page.name)
        self.assertIn("[Baking]", self.note.text)
        self.assertEqual(self.export(), (0, 0))

    def test_duplicate_frontmatter_is_not_published(self):
        self.path.write_text(self.path.read_text().replace("title: Bread", "title: Bread\ntitle: Flour"))
        self.assertIn("Duplicate frontmatter", self.command("--apply", expected=1))
        self.assertEqual(self.note.title, "Bread")

    def test_local_edit_during_upload_stays_protected(self):
        self.edit()
        before = self.manifest.read_bytes()

        def rewrite(resync=False):
            if resync:
                self.path.write_text(self.path.read_text() + "New local edit")

        self.assertIn("Local article changed", self.command("--apply", expected=1, sync_effect=rewrite))
        self.assertIn("New local edit", self.path.read_text())
        self.assertEqual(self.manifest.read_bytes(), before)

    def test_reject_stale_path_and_duplicate_creation(self):
        self.path.rename(self.root / "bread.md")
        self.assertIn("update frontmatter path", self.command("--apply", expected=1))
        (self.root / "bread.md").rename(self.path)
        page = self.overview()
        page.write_text(page.read_text().replace("title: Baking", "title: Bread"))
        self.assertIn("title already exists", self.command("--apply", "--create", page.name, expected=1))


class WikiLinksTest(unittest.TestCase):
    def test_links_and_orphans(self):
        with tempfile.TemporaryDirectory() as repo:
            root = Path(repo)
            (root / "nested").mkdir()
            (root / "nested/a.md").write_text("""
[Reference][ref] and [Self](a.md) and [Web](https://example.org/out.md)

[ref]: ../topic%20one.md#heading

`[Example](missing.md)` ![Image](image.png)

```
[Example](missing.md)
```
""")
            (root / "topic one.md").write_text("# Heading")
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(wiki_links.audit(root, graph=True), [])
            self.assertIn("No incoming links: nested/a.md", output.getvalue())
            self.assertNotIn("No incoming links: topic one.md", output.getvalue())
            (root / "topic one.md").write_text("[Escape](%2e%2e/out.md) and [Stale](old.md)")
            errors = wiki_links.audit(root)
            self.assertEqual(len(errors), 2)
            self.assertIn("inside the wiki", errors[0])
            self.assertIn("missing article", errors[1])
