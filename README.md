# Gemini OKF Wiki

Gemini saves wiki entries as Google Keep notes labeled `okf-wiki`. A Python
exporter copies those notes into `wiki/` as Open Knowledge Format (OKF) v0.3
Markdown files. Git tracks the changes, and immediately.run displays the wiki.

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

Each note's `path` field is relative to `wiki/`. Without a path, the exporter
derives a filename from the title under `notes/` or `archive/`. Renaming a
note, changing its path, or removing its label can leave old files behind.
Check for stale files and inspect new files separately before committing.
The default command leaves committing and pushing to you. The optional
`--commit` and `--push` flags stage all changes in the checkout, including
unrelated files. Check your remote and working tree before using them.

When you're finished, run `unset GKEEP_MASTER_TOKEN` to clear the token
from the current shell.

## Read the wiki

After pushing to your private repository, replace `OWNER`, `REPOSITORY`, and
`BRANCH` in the following URL and open it with a GitHub account that has
access to the repository.

```text
https://immediately.run/present/github/OWNER/REPOSITORY/BRANCH/bundle/wiki
```

The standalone immediately.run bundle in `wiki/` lists notes alphabetically
on [the homepage](wiki/home.mdx).
