# Gemini OKF Wiki

A low-friction personal knowledge base powered by **Gemini Web Skills**, **Google Drive** (as a zero-friction persistence layer), **Git / GitHub** (for real version control), and **Open Knowledge Format (OKF) v0.3**.

Designed so a non-technical user can simply chat with Gemini on the web, while a tiny Python cron job mirrors changes (including folder reorganizations and renames) from Google Drive into a private GitHub repository every 30 minutes.

## How It Works

1. **Chat:** The user has conversations in Gemini Web with the `okf-wiki-curator` Skill installed.
2. **Persist:** When prompted (e.g., *"save this to our wiki"*), Gemini writes or reorganizes OKF v0.3 Markdown files inside a dedicated Google Drive folder.
3. **Mirror:** Every 30 minutes, `sync/sync_drive_to_git.py` pulls the current Drive folder tree into `knowledge/`, regenerates `knowledge/index.md`, validates OKF v0.3 frontmatter, and commits/pushes any changes to GitHub.
4. **Browse:** The user opens the private repository in **immediately.run** (presentation mode) using their GitHub login to read the wiki cleanly.

## Setup Guide

### Step 1: Create Your Private Wiki Repo
Use this repository as a template (or clone and push to a new **private** GitHub repository). All mechanics (`sync/`, `skills/`) live alongside your `knowledge/` directory.

### Step 2: Set Up Google Drive Persistence
1. Create an empty folder in the user's Google Drive named `knowledge-wiki`.
2. Copy the folder ID from the browser URL (`https://drive.google.com/drive/folders/<FOLDER_ID>`).
3. In Google Cloud Console:
   - Create a project and enable the **Google Drive API**.
   - Create a **Service Account** and download its JSON key file (store it safely on your server, **never** commit it to Git).
4. Share the `knowledge-wiki` Drive folder with the Service Account's `client_email` as **Viewer**.

### Step 3: Install the Gemini Web Skill
1. Open Gemini Web → **Customize** → **Skills**.
2. Upload `skills/okf-wiki-curator/SKILL.md` (or paste its contents when creating a new skill named `okf-wiki-curator`).
3. Ensure Google Drive is connected in the user's Gemini settings.

### Step 4: Configure the Server Sync Script
Clone your private repo onto the server with push access (SSH deploy key recommended), then install dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` with your values:
- `DRIVE_ROOT_FOLDER_ID`: The folder ID from Step 2.
- `GOOGLE_APPLICATION_CREDENTIALS`: Path to the Service Account JSON key.
- `REPO_DIR`: Absolute path to the cloned private repo.

Test it manually once:
```bash
source .venv/bin/activate
python sync/sync_drive_to_git.py
```

### Step 5: Schedule with Cron (Every 30 Minutes)
Run `crontab -e` and add:

```cron
*/30 * * * * cd /path/to/your-private-wiki && .venv/bin/python sync/sync_drive_to_git.py >> /var/log/okf-wiki-sync.log 2>&1
```

### Step 6: Bookmark the Wiki for Reading
Open the private repo in `immediately.run` using the user's GitHub credentials in **presentation mode**, and bookmark that URL.

## Notes on OKF v0.3
- Every concept file uses YAML frontmatter with a required `type` field.
- Non-concept Markdown files without `type` (like `README.md` and `SKILL.md`) are automatically skipped by OKF consumers.
- `knowledge/index.md` declares `okf_version: "0.3"` and is automatically refreshed on sync.
