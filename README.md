# Gemini OKF Wiki

Antigravity reads and writes Open Knowledge Format (OKF) v0.3 Markdown
articles in `wiki/` on GitHub. A new session can use any changes pushed to
its selected branch. Both skills work without Python or a scheduled job.

## Get started in Antigravity Web

1. Use a **private** GitHub copy of this repository for personal articles.
   For an existing wiki, copy the two folders under [`.agents/skills/`](.agents/skills/)
   into the same location in your repository and commit them.
2. In [Antigravity Web](https://antigravity.google.com/), start a remote
   conversation and select the repository and branch.
   [Repository skills load automatically](https://antigravity.google/docs/skills/).
3. Ask a question or invoke a skill directly.

| Skill | Example |
| --- | --- |
| [`/okf-wiki-github`](.agents/skills/okf-wiki-github/SKILL.md) | Save to our wiki that we chose cork flooring for the study because it reduces noise. |
| `/okf-wiki-github` | Update the study flooring decision with the installation date of 12 March 2027. |
| `/okf-wiki-github` | What flooring did we choose for the study, and why? Cite the article. |
| [`/okf-wiki-organizer`](.agents/skills/okf-wiki-organizer/SKILL.md) | Group the renovation articles by room, create a project overview and fix links to moved pages. |

Check the reported branch and commit. If edits are local, commit and push
from **Review**. An open pull request is visible on its source branch until
merged. To test recall, start a new conversation on a branch containing
the saved article and ask the flooring question again.

## Upgrading an existing wiki

Already exported articles work as they are. Preserve their metadata.
Before retiring an old Google Keep installation, check that any articles
you want to retain are in Git. Remove the scheduled entry for this checkout
marked `# gemini-wiki-keep` using `crontab -e` on the machine that runs it.
Updating the repository leaves local jobs, credentials and remote notes
untouched. The skills only use the Markdown files.

## Optional link audit

The organizer can inspect links with repository search. For a repeatable
audit, run these commands from the repository root with Python 3.10 or later.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python tools/wiki_links.py --graph
.venv/bin/python -m unittest discover -s tools
```

The graph lists outgoing article links. Duplicate titles and articles
without incoming links are suggestions for review. Broken relative article
links, links outside the wiki, invalid YAML and stale `path` fields return
a nonzero exit code. Use relative `.md` links and set `path` relative to
`wiki/`. The checker skips external URLs, image destinations, code examples
and heading fragment validation.

## Read the wiki

After pushing to your private repository, replace `OWNER`, `REPOSITORY`, and
`BRANCH` in the following URL and open it with a GitHub account that has
access to the repository.

```text
https://immediately.run/present/github/OWNER/REPOSITORY/BRANCH/bundle/wiki
```

The standalone immediately.run bundle in `wiki/` lists notes alphabetically
on [the homepage](wiki/home.mdx).
