# Gemini OKF Wiki

Store Open Knowledge Format (OKF) v0.3 Markdown articles under `wiki/` and
read them with immediately.run. Choose one workflow for your private wiki.

- [Antigravity Web and GitHub](#use-antigravity-web-with-github) saves and
  retrieves articles directly in the repository.
- [Gemini and Google Keep](#set-up-gemini-and-google-keep) uses labeled
  Keep notes and a Python exporter.

## Use Antigravity Web with GitHub

1. Use a **private** GitHub copy of this repository. For an existing private
   wiki, copy the [GitHub curator skill](.agents/skills/okf-wiki-github/SKILL.md)
   to `.agents/skills/okf-wiki-github/SKILL.md` and commit it on the branch
   you use for the wiki.
2. In [Antigravity Web](https://antigravity.google.com/), start a remote
   conversation and select that repository and branch. Antigravity
   [loads repository skills automatically](https://antigravity.google/docs/skills/).
3. Type `/okf-wiki-github` to invoke the skill directly or ask a wiki
   question. Try the following prompts in order.

   - “Save to our wiki that we chose cork flooring for the study because it reduces noise.”
   - “Update the study flooring decision with the installation date of 12 March 2027.”
   - “What flooring did we choose for the study, and why? Cite the article.”

4. Check the reported branch and commit. If the changes are local, commit
   and push them from **Review**. To test recall, start a new conversation
   on a branch containing the saved article and ask the last question again.

This workflow needs no Google Keep account, Python setup or scheduled job.
Skip the Keep sections and go to [Read the wiki](#read-the-wiki). If switching
an existing wiki, pause its [scheduled exports](#scheduled-exports) first.
Existing articles remain readable. New GitHub articles have no `keep_id`,
so a running Keep exporter may treat them as unmatched legacy articles
and defer new imports. GitHub edits do not automatically reach Gemini Web.

## Set up Gemini and Google Keep

1. Connect Google Keep to Gemini using the account that will own the wiki.
2. In Gemini Web, open **Customize → Skills** and add
   [the wiki curator skill](skills/okf-wiki-curator/SKILL.md) as `okf-wiki-curator`.
3. Ask Gemini to “save this to our wiki” and check that the new note has the
   `okf-wiki` label in Keep.

## Install the exporter

Create a private copy of this repository before exporting personal notes.
Use Python 3.10 or later. From the repository root, create
the virtual environment and install the dependencies. If you already have both
Keep credentials in `.env`, skip ahead to [scheduled exports](#scheduled-exports).

```bash
./setup.sh --venv-only
source venv/bin/activate
```

## Set up the Google Keep master token

**Treat both tokens like passwords.** The [gkeepapi authentication guide](https://gkeepapi.readthedocs.io/en/latest/#authenticating)
warns that a master token grants full account access. The `okf-wiki` label
only filters which notes the exporter writes. Never commit tokens, paste them
into chat, or include them in a shell command.

### 1. Get the OAuth token

1. Open [Google Embedded Setup](https://accounts.google.com/EmbeddedSetup)
   in a Chrome incognito window and sign in with your Keep account.
2. Click **I agree**. You can continue even if the page keeps loading.
3. Open Chrome DevTools (⌘⌥I on macOS) and go to
   **Application → Storage → Cookies → https://accounts.google.com**.
4. Copy the **Value** of the `oauth_token` cookie.

### 2. Exchange it for a master token

Replace `you@example.com` with the same account you used in Chrome. Run the
following block in the activated environment. Paste the cookie value at the
hidden prompt and press Return. The shell captures the master token without
displaying it.

```bash
export GKEEP_EMAIL='you@example.com'
GKEEP_MASTER_TOKEN=$(python3 -c '
import getpass
import os
import gpsoauth

response = gpsoauth.exchange_token(
    os.environ["GKEEP_EMAIL"],
    getpass.getpass("OAuth token: "),
    "0123456789abcdef",
)
if not response.get("Token"):
    raise SystemExit(response.get("Error", "Token exchange failed"))
print(response["Token"])
') && export GKEEP_MASTER_TOKEN
```

This uses [gpsoauth](https://github.com/simon-weber/gpsoauth), installed with
`gkeepapi`. You can reuse the master token across exports. The variables above
last only for this shell session. For future sessions, store the master token
in a password manager such as macOS Keychain and load it into
`GKEEP_MASTER_TOKEN` before running the exporter.

Alternatively, the exporter automatically reads `.env` beside this README.
This optional file is ignored by Git but stores credentials in plain text.
Restrict access with `chmod 600 .env`. Replace the placeholders locally.

```dotenv
GKEEP_EMAIL=you@example.com
GKEEP_MASTER_TOKEN=your-master-token
```

Command-line options take precedence over shell variables, which take
precedence over `.env`. If you only store the token, pass `--email` when
running the exporter.

## Scheduled exports

Set both `GKEEP_EMAIL` and `GKEEP_MASTER_TOKEN` in the repository's `.env`
so cron can authenticate without your interactive shell. Run as your own user.

```bash
./setup.sh
```

Setup creates or reuses `venv/`, installs dependencies, and adds a job to
your user crontab at minutes 0 and 30 of each hour. Rerunning setup updates
the entry for this checkout and preserves other jobs. The job writes to
`wiki/` locally and logs to `venv/keep-sync.log`. Review changes before
committing and pushing. To stop scheduled exports, use `crontab -e` and
remove the line ending in `# gemini-wiki-keep` followed by this checkout's path.

## Export and review notes

With both values set in the shell or `.env`, run the exporter from the
repository root and review the changed and new files.

```bash
venv/bin/python sync/keep_to_git.py
git status --short -- wiki/
git diff -- wiki/
```

Commit `wiki/.okf-sync.json` together with the Markdown in your **private**
repository. The manifest contains Keep IDs, paths and hashes. Each `.md`
article carries its Keep ID in the `keep_id` frontmatter field. Keep that
field intact when moving or editing an article. The exporter only reads Keep.

Use `--dry-run` to preview a run without writing files or committing. The
optional `--commit` and `--push` flags stage all changes in the checkout,
including unrelated files. Check your remote and working tree before using
them. When you're finished, run `unset GKEEP_MASTER_TOKEN` to clear the token
from the current shell.

### Upgrade an existing wiki

1. Save your current work in Git and pause scheduled exports during review.
   Run `venv/bin/python sync/keep_to_git.py --dry-run` with the same account,
   label and target directory used for earlier exports.
2. Review the proposed migrations. A unique byte-for-byte match to the old
   exporter output gets a `keep_id` in place, even if the file has moved.
   The exporter checks both the original filename and the old collision suffix.
3. For an edited or ambiguous article, compare it with Keep. Add the matching
   ID from the conflict report as the first field after the opening `---`,
   for example `keep_id: '18f3a2b4567.abcdef1234567890'`. Use each ID once.
   The exporter indexes the file without rewriting it. Differences from the
   current Keep rendering remain protected as local changes.
4. While unmatched legacy articles remain, the exporter defers creating
   unknown notes to avoid duplicates. If a note really is new, pass
   `--allow-new ID` for that note only (repeatable). This cannot overwrite
   an existing file. Legacy detection looks for Markdown frontmatter with
   `path` or all three of `type`, `title` and `timestamp`. Manually identify
   any moved articles whose headers were removed before running the export.
5. Repeat the preview, then run the same command without `--dry-run`.
   Inspect the diff and new files, commit the articles and manifest together,
   and resume scheduled exports. A repeat run should write zero articles.

### How incremental export works

Every run fetches the selected notes and scans Markdown under the target
directory. The exporter compares Keep data, Markdown bytes and actual file
locations against the last successful export for each ID.

| Change | Result |
| --- | --- |
| New note | Use its `path` relative to `wiki/`, or a title slug under `notes/` or `archive/`. |
| No change | Leave the file untouched. |
| Keep only | Update the article, moving it if the source path changed. |
| Git only | Preserve the edit or move, even after a Git commit. |
| Both sides | Report a conflict and keep the previous baseline. |
| Tracked file or selected Keep note missing | Report a conflict without recreating or deleting anything. |

Conflicts return exit code 1 and prevent automatic commit and push. Other
safe changes can still be written. Review the reported IDs and paths.
Restore an accidentally removed file or Keep label and rerun. For edits
on both sides, save the local version, restore the last exported Markdown
and path from Git, rerun the exporter, then merge your local edits back.
For an intentional removal, back up the article and remove its manifest
entry only after it has left the Keep selection. Avoid running two exports
at once. There is no automatic write-back to Keep.

## Organize the wiki

Update the environment with `./setup.sh --venv-only` and finish the
[existing wiki migration](#upgrade-an-existing-wiki) first. Use the
[organizer skill](skills/okf-wiki-organizer/SKILL.md) with a coding agent
that has access to the private checkout. Refresh the
[curator skill](skills/okf-wiki-curator/SKILL.md) in Gemini Web so it can
follow related articles by searching labeled notes for their titles.

For example, ask the organizer to connect the home maintenance articles,
repair references to moved pages and propose a topic overview. Run the
local checker before and after editing. It works without Keep credentials.

```bash
venv/bin/python sync/wiki_links.py --graph
```

The graph lists outgoing links, duplicate titles and pages without incoming
links. The last two are suggestions for review. Missing relative Markdown
targets, links outside the wiki, duplicate IDs and stale frontmatter paths
fail validation. Use relative `.md` paths and exact article titles. The
checker handles CommonMark inline and reference links and ignores code
examples. It checks files, not heading fragments, external URLs or images.

## Publish reviewed changes to Keep

The scheduled exporter still runs only from Keep to Git. Write-back is
manual and operates on **working tree files**, including uncommitted edits.
Use a private terminal because the preview includes note text. Avoid editing
Keep or running the scheduled exporter during write-back.

1. Run the exporter and resolve any conflicts before organizing. Keep the
   same account, label and target directory in both directions.
2. Review your edits, including new files. When moving a page, update its
   `path` and all affected links. Keep the original `keep_id`.
3. Check status and preview the full batch. Both commands read live Keep.
   Only explicitly listed new files can become new notes. Repeat `--create`
   for each new overview, or omit it when updating existing articles.
   If a published article links to a new page, include that page in the
   batch so the link will also resolve in Keep.

```bash
venv/bin/python sync/status.py
venv/bin/python sync/git_to_keep.py --dry-run --create home/overview.md
```

4. Review the title and body diffs. Copy the printed plan ID and use the
   same options when applying. `--expect-plan` rejects a different batch.
   Without `--apply`, the command only previews.

```bash
venv/bin/python sync/git_to_keep.py --apply --expect-plan PLAN_ID --create home/overview.md
venv/bin/python sync/status.py
git status --short -- wiki/
git diff -- wiki/
```

5. Commit the updated articles, newly assigned IDs and `wiki/.okf-sync.json`
   together. An unchanged round trip should leave no pending updates.

The command updates text notes by ID under the selected label. It copies
the OKF title to the Keep title and sends the frontmatter and body without
`keep_id`. Use lowercase metadata keys, string values, a quoted ISO timestamp
and lists of strings for tags. Native labels, archive state and pins are
independent of OKF metadata. An overview needs a unique title, an actual
wiki-relative `path`, `type`, `timestamp` and `tags`. Omit its ID.

Missing notes, unexported Keep changes, local checklist edits and validation
errors stop the batch before upload. The command never deletes notes. Review
merges and splits individually. Keep a superseded article with a link to
its replacement when readers might still search for the old title.

Keep has no transaction covering all notes and Git. The command downloads
the notes again after upload and verifies their titles and text before
saving IDs and hashes. If an upload or verification fails, inspect Keep
before retrying. Run `venv/bin/python sync/keep_to_git.py --dry-run` to
identify new IDs and conflicts. If a new note reached Keep, match it using
the migration procedure instead of creating it again. For an existing
article, save a copy of local work and reconcile both versions as described
under incremental export.

## Read the wiki

After pushing to your private repository, replace `OWNER`, `REPOSITORY`, and
`BRANCH` in the following URL and open it with a GitHub account that has
access to the repository.

```text
https://immediately.run/present/github/OWNER/REPOSITORY/BRANCH/bundle/wiki
```

The standalone immediately.run bundle in `wiki/` lists notes alphabetically
on [the homepage](wiki/home.mdx).
