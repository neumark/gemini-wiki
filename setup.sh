#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")"

if [ "$#" -gt 1 ] || { [ "$#" -eq 1 ] && [ "$1" != "--venv-only" ]; }; then
    echo "Usage: ./setup.sh [--venv-only]" >&2
    exit 2
fi

if [ ! -x venv/bin/python ]; then
    python3 -m venv venv
fi
venv/bin/python -m pip install -r requirements.txt
if [ "${1-}" = "--venv-only" ]; then
    exit 0
fi

venv/bin/python - <<'PY'
import os
import shlex
import shutil
import subprocess
from pathlib import Path

from dotenv import dotenv_values

root = Path.cwd()
config = dotenv_values(root / ".env")
missing = [key for key in ("GKEEP_EMAIL", "GKEEP_MASTER_TOKEN") if not config.get(key)]
if missing:
    raise SystemExit(f"Add {', '.join(missing)} to {root / '.env'} and rerun setup. Crontab unchanged.")

crontab = shutil.which("crontab")
if not crontab:
    raise SystemExit("Install crontab and rerun setup.")
if any(c in str(root) for c in "%\r\n"):
    raise SystemExit("Cron requires a checkout path without percent signs or line breaks.")

# Only an explicitly absent crontab is safe to treat as empty.
current = subprocess.run(
    [crontab, "-l"], capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"}
)
if current.returncode and not (
    current.returncode == 1 and not current.stdout
    and current.stderr.strip().startswith(("crontab: no crontab for ", "no crontab for "))
):
    raise SystemExit(current.stderr.strip() or "Cannot read user crontab.")

marker = f"# gemini-wiki-keep {root}"
job = (
    f"*/30 * * * * umask 077 && cd {shlex.quote(str(root))} && "
    f"venv/bin/python sync/keep_to_git.py >> venv/keep-sync.log 2>&1 {marker}\n"
)
lines = [line for line in current.stdout.splitlines(keepends=True)
         if not line.rstrip("\n").endswith(" " + marker)]
updated = "".join(lines)
if updated and not updated.endswith("\n"):
    updated += "\n"
updated += job
if updated != current.stdout:
    subprocess.run([crontab, "-"], input=updated, text=True, check=True)
print(f"Keep export scheduled every 30 minutes. Log: {root / 'venv/keep-sync.log'}")
PY
