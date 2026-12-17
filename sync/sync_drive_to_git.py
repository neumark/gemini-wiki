#!/usr/bin/env python3
"""
Mirror a Google Drive folder tree into a local Git repo's `knowledge/` directory
using Open Knowledge Format (OKF) v0.3 conventions, then commit and push changes.
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

FOLDER_MIME = "application/vnd.google-apps.folder"
GDOC_MIME = "application/vnd.google-apps.document"
TEXT_MIMES = {"text/markdown", "text/plain", "text/x-markdown"}
SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]

MANIFEST_FILE = ".sync-state.json"
OKF_VERSION = "0.3"


def load_env(env_path: Path) -> None:
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def slugify_segment(name: str, is_file: bool = False) -> str:
    stem, ext = os.path.splitext(name) if is_file else (name, "")
    clean = re.sub(r"[^a-zA-Z0-9\s\-_]", "", stem).strip().lower()
    clean = re.sub(r"[\s_]+", "-", clean)
    clean = re.sub(r"-+", "-", clean) or "untitled"
    if is_file:
        return f"{clean}.md" if ext.lower() in ("", ".md", ".txt", ".gdoc") else f"{clean}{ext.lower()}"
    return clean


def get_drive_service(creds_path: str):
    creds = service_account.Credentials.from_service_account_file(creds_path, scopes=SCOPES)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def list_children(service, folder_id: str) -> List[dict]:
    items: List[dict] = []
    page_token: Optional[str] = None
    query = f"'{folder_id}' in parents and trashed = false"
    while True:
        resp = (
            service.files()
            .list(
                q=query,
                fields="nextPageToken, files(id, name, mimeType, modifiedTime)",
                pageToken=page_token,
                pageSize=100,
            )
            .execute()
        )
        items.extend(resp.get("files", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return items


def download_file_bytes(service, file_meta: dict) -> Tuple[bytes, str]:
    file_id = file_meta["id"]
    mime = file_meta["mimeType"]
    buf = io.BytesIO()
    if mime == GDOC_MIME:
        request = service.files().export_media(fileId=file_id, mimeType="text/plain")
        name = slugify_segment(file_meta["name"], is_file=True)
    else:
        request = service.files().get_media(fileId=file_id)
        name = slugify_segment(file_meta["name"], is_file=True)
    downloader = MediaIoBaseDownload(buf, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return buf.getvalue(), name


def parse_frontmatter(text: str) -> Tuple[Optional[dict], str]:
    if not text.startswith("---"):
        return None, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return None, text
    try:
        meta = yaml.safe_load(parts[1])
        if isinstance(meta, dict):
            return meta, parts[2].lstrip("\r\n")
    except yaml.YAMLError:
        pass
    return None, text


def walk_drive(
    service,
    folder_id: str,
    prefix: Path,
    results: Dict[str, dict],
) -> None:
    seen_names: Dict[str, int] = {}
    children = sorted(list_children(service, folder_id), key=lambda x: (x["mimeType"] != FOLDER_MIME, x["name"].lower()))
    for item in children:
        mime = item["mimeType"]
        if mime == FOLDER_MIME:
            seg = slugify_segment(item["name"], is_file=False)
            walk_drive(service, item["id"], prefix / seg, results)
        elif mime == GDOC_MIME or mime in TEXT_MIMES or item["name"].lower().endswith(".md"):
            fname = slugify_segment(item["name"], is_file=True)
            if fname in seen_names:
                seen_names[fname] += 1
                stem, ext = os.path.splitext(fname)
                fname = f"{stem}-{seen_names[fname]}{ext}"
            else:
                seen_names[fname] = 1
            rel_path = (prefix / fname).as_posix()
            results[item["id"]] = {
                "meta": item,
                "rel_path": rel_path,
            }


def regenerate_index(knowledge_dir: Path) -> None:
    entries: List[Tuple[str, str, str]] = []
    for path in sorted(knowledge_dir.rglob("*.md")):
        if path.name == "index.md":
            continue
        rel = path.relative_to(knowledge_dir).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        meta, _ = parse_frontmatter(text)
        if not meta or not meta.get("type"):
            continue
        title = str(meta.get("title") or path.stem.replace("-", " ").title())
        ctype = str(meta.get("type"))
        entries.append((rel, title, ctype))

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [
        "---",
        f'okf_version: "{OKF_VERSION}"',
        "title: Knowledge Wiki",
        f"updated: {now_iso}",
        "---",
        "",
        "# Knowledge Wiki",
        "",
        "_Automatically synced from Google Drive every 30 minutes._",
        "",
    ]

    if not entries:
        lines.append("No entries yet. Start a conversation in Gemini and say **"save this to our wiki"**.")
    else:
        grouped: Dict[str, List[Tuple[str, str, str]]] = {}
        for rel, title, ctype in entries:
            folder = os.path.dirname(rel) or "general"
            grouped.setdefault(folder, []).append((rel, title, ctype))
        for folder in sorted(grouped.keys()):
            heading = folder.replace("/", " / ").replace("-", " ").title()
            lines.append(f"## {heading}")
            lines.append("")
            for rel, title, ctype in grouped[folder]:
                lines.append(f"- [{title}](./{rel}) _({ctype})_")
            lines.append("")

    (knowledge_dir / "index.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def prune_empty_dirs(root: Path) -> None:
    for dirpath, _, _ in os.walk(root, topdown=False):
        p = Path(dirpath)
        if p == root:
            continue
        try:
            if not any(p.iterdir()):
                p.rmdir()
        except OSError:
            pass


def run_git(repo_dir: Path, args: List[str]) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def main() -> int:
    script_dir = Path(__file__).resolve().parent
    repo_dir = Path(os.environ.get("REPO_DIR", script_dir.parent)).resolve()
    load_env(repo_dir / ".env")

    folder_id = os.environ.get("DRIVE_ROOT_FOLDER_ID", "").strip()
    creds_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if not folder_id or not creds_path:
        print("ERROR: DRIVE_ROOT_FOLDER_ID and GOOGLE_APPLICATION_CREDENTIALS must be set.", file=sys.stderr)
        return 1

    knowledge_dir = repo_dir / "knowledge"
    knowledge_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = repo_dir / MANIFEST_FILE
    old_manifest: Dict[str, dict] = {}
    if manifest_path.exists():
        old_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    service = get_drive_service(creds_path)
    current_tree: Dict[str, dict] = {}
    walk_drive(service, folder_id, Path("."), current_tree)

    new_manifest: Dict[str, dict] = {}
    active_paths = set()

    for file_id, info in current_tree.items():
        rel_path = info["rel_path"].lstrip("./")
        mod_time = info["meta"].get("modifiedTime", "")
        active_paths.add(rel_path)
        target = knowledge_dir / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)

        old = old_manifest.get(file_id)
        if old and old.get("rel_path") == rel_path and old.get("modifiedTime") == mod_time and target.exists():
            new_manifest[file_id] = old
            continue

        # Handle rename/move cleanly
        if old and old.get("rel_path") != rel_path:
            old_target = knowledge_dir / old["rel_path"]
            if old_target.exists() and old["rel_path"] not in active_paths:
                old_target.unlink()

        raw_bytes, _ = download_file_bytes(service, info["meta"])
        content = raw_bytes.decode("utf-8", errors="replace").lstrip("\ufeff")
        target.write_text(content, encoding="utf-8")

        new_manifest[file_id] = {
            "rel_path": rel_path,
            "modifiedTime": mod_time,
        }

    # Remove deleted files that were previously managed by sync
    for file_id, old in old_manifest.items():
        if file_id not in current_tree:
            old_target = knowledge_dir / old["rel_path"]
            if old_target.exists():
                old_target.unlink()

    prune_empty_dirs(knowledge_dir)
    regenerate_index(knowledge_dir)
    manifest_path.write_text(json.dumps(new_manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # Commit & push if anything changed
    status = run_git(repo_dir, ["status", "--porcelain"])
    if not status:
        print("No changes detected.")
        return 0

    run_git(repo_dir, ["add", "-A"])
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    run_git(repo_dir, ["commit", "-m", f"wiki sync: {timestamp}"])
    run_git(repo_dir, ["push"])
    print(f"Synced and pushed changes at {timestamp}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
