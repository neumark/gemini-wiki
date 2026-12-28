import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import yaml

from tools import wiki_links


class WikiLinksTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def article(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def audit(self):
        with redirect_stdout(io.StringIO()) as output:
            errors = wiki_links.audit(self.root, graph=True)
        self.report = output.getvalue()
        return errors

    def test_move_requires_metadata_and_incoming_and_outgoing_links(self):
        self.article("index.md", "[Bread](recipes/bread.md)")
        self.article("starter.md", "# Starter")
        bread = self.article("recipes/bread.md", """---
path: recipes/bread.md
---
[Starter](../starter.md#starter)
""")
        self.assertEqual(self.audit(), [])
        bread.rename(self.root / "bread.md")
        errors = self.audit()
        self.assertEqual(len(errors), 3)
        self.assertIn("update frontmatter path", errors[0])
        self.assertIn("inside the wiki", errors[1])
        self.assertIn("missing article recipes/bread.md", errors[2])
        self.article("index.md", "[Bread](bread.md)")
        self.article("bread.md", "---\npath: bread.md\n---\n[Starter](starter.md#starter)")
        self.assertEqual(self.audit(), [])

    def test_graph_ignores_code_images_and_external_links(self):
        self.article("nested/a.md", """
[Reference][ref] and [Self](a.md) and [Web](https://example.org/out.md)

[ref]: ../topic%20one.md#heading

`[Example](missing.md)` ![Image](image.png)

```
[Example](missing.md)
```
""")
        self.article("topic one.md", "# Heading")
        self.assertEqual(self.audit(), [])
        self.assertIn("No incoming links: nested/a.md", self.report)
        self.assertNotIn("No incoming links: topic one.md", self.report)

    def test_duplicate_titles_are_advisory(self):
        self.article("plan.md", "---\ntitle: Plan\n---\n[Other](past/plan.md)")
        self.article("past/plan.md", "---\ntitle: plan\n---\n[Current](../plan.md)")
        self.assertEqual(self.audit(), [])
        self.assertIn("Duplicate title", self.report)
        self.assertNotIn("No incoming links", self.report)

    def test_invalid_headers_and_paths(self):
        self.article("a.md", "---\ntitle: one\ntitle: two\n---")
        self.article("b.md", "---\npath: a.md")
        self.article("c.md", "[Outside](%2e%2e/out.md)")
        self.assertEqual(len(self.audit()), 3)

    def test_skill_example_is_a_valid_article(self):
        skills = Path(__file__).resolve().parents[1] / ".agents/skills"
        for name in ("okf-wiki-github", "okf-wiki-organizer"):
            skill = (skills / name / "SKILL.md").read_text(encoding="utf-8")
            metadata = yaml.safe_load(skill.split("---", 2)[1])
            self.assertEqual(metadata["name"], name)
            self.assertTrue(metadata["description"])
        source = (skills / "okf-wiki-github/SKILL.md").read_text(encoding="utf-8")
        article = source.split("```markdown\n", 1)[1].split("```", 1)[0]
        fields, _ = wiki_links.split_article(article.encode())
        self.assertTrue({"path", "title", "type", "timestamp", "tags"} <= fields.keys())
        self.article("home/appliances/dishwasher-drainage.md", article)
        self.article("home/plumbing/kitchen.md", "# Kitchen plumbing")
        self.assertEqual(self.audit(), [])
