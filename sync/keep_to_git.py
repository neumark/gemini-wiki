#!/usr/bin/env python3
"""Mirror partitioned Google Keep notes (labeled `okf-wiki`) into a local Git repository in OKF v0.3 format."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import yaml
from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


@dataclasses.dataclass
class KeepNote:
    note_id: str
    title: str
    text: str
    labels: list[str]
    archived: bool = False
    pinned: bool = False
    updated_at: str | None = None


def slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    return cleaned or "untitled-note"


def extract_frontmatter_and_body(raw_text: str) -> tuple[dict[str, Any], str]:
    """Parse YAML-like frontmatter if present (resilient to Keep normalization), returning (meta, body)."""
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    # Handle Keep's occasional escaped frontmatter `\---`
    if text.startswith("\\---"):
        text = "---" + text[4:]

    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, text

    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() in ("---", "\\---"):
            end_idx = idx
            break

    if end_idx is None:
        return {}, text

    fm_lines = lines[1:end_idx]
    # Keep can flatten the curator's header into a single line.
    if fm_lines and re.match(r"^type:\s*\S+\s+title:.*\s+status:", fm_lines[0]):
        fm_lines[:1] = re.split(r"\s+(?=(?:title|status|path|timestamp|tags):(?:\s|$))", fm_lines[0])
    body = "\n".join(lines[end_idx + 1 :]).strip()

    meta: dict[str, Any] = {}
    current_list_key: str | None = None

    for line in fm_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        list_match = re.match(r"^(?:[-•*])\s+(.+)$", stripped)
        if list_match and current_list_key:
            val = list_match.group(1).strip().strip('"').strip("'")
            meta.setdefault(current_list_key, []).append(val)
            continue

        kv_match = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", stripped)
        if kv_match:
            key = kv_match.group(1).strip().lower()
            raw_val = kv_match.group(2).strip()
            if not raw_val:
                meta[key] = []
                current_list_key = key
            else:
                current_list_key = None
                if raw_val.startswith("[") and raw_val.endswith("]"):
                    items = [
                        item.strip().strip('"').strip("'")
                        for item in raw_val[1:-1].split(",")
                        if item.strip()
                    ]
                    meta[key] = items
                else:
                    meta[key] = raw_val.strip('"').strip("'")

    return meta, body


def render_okf_markdown(note: KeepNote, meta: dict[str, Any], body: str, rel_path: str) -> str:
    title = str(meta.get("title") or note.title or "Untitled Note").strip()
    note_type = str(meta.get("type") or "note").strip()
    status = str(meta.get("status") or ("archived" if note.archived else "active")).strip()
    timestamp = str(
        meta.get("timestamp")
        or note.updated_at
        or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ).strip()

    raw_tags = meta.get("tags")
    if isinstance(raw_tags, list):
        tags = [slugify(str(t)) for t in raw_tags if str(t).strip()]
    elif isinstance(raw_tags, str) and raw_tags.strip():
        tags = [slugify(t) for t in raw_tags.split(",") if t.strip()]
    else:
        tags = []

    for lbl in note.labels:
        lbl_slug = slugify(lbl)
        if lbl_slug not in ("okf-wiki", "wiki") and lbl_slug not in tags:
            tags.append(lbl_slug)

    fields = {
        "type": note_type,
        "title": title,
        "status": status,
        "path": rel_path,
        "timestamp": timestamp,
        "tags": tags,
    }
    fields.update({key: value for key, value in meta.items() if key not in fields})
    header = yaml.safe_dump(fields, allow_unicode=True, sort_keys=False, width=float("inf"))
    markdown = f"---\n{header}---\n"
    return markdown + (f"\n{body.strip()}\n" if body.strip() else "")


def resolve_target_path(
    note: KeepNote,
    meta: dict[str, Any],
    base_dir: Path,
    used_paths: set[str],
) -> tuple[Path, str]:
    explicit_path = meta.get("path")
    if isinstance(explicit_path, str) and explicit_path.strip():
        rel = explicit_path.strip().lstrip("/")
        if not rel.endswith(".md"):
            rel = f"{rel}.md"
    else:
        slug = slugify(str(meta.get("title") or note.title or note.note_id))
        prefix = "archive" if note.archived else "notes"
        rel = f"{prefix}/{slug}.md"

    norm_rel = Path(rel).as_posix()
    if not (base_dir / norm_rel).resolve().is_relative_to(base_dir.resolve()):
        raise ValueError(f"Note path outside wiki: {norm_rel}")
    if norm_rel in used_paths:
        short_hash = hashlib.sha256(note.note_id.encode("utf-8")).hexdigest()[:6]
        p = Path(norm_rel)
        norm_rel = p.with_name(f"{p.stem}-{short_hash}{p.suffix}").as_posix()

    used_paths.add(norm_rel)
    return base_dir / norm_rel, norm_rel


def load_notes_from_gkeepapi(email: str, master_token: str | None) -> list[KeepNote]:
    """Read notes directly from Google Keep."""
    try:
        import gkeepapi  # type: ignore
    except ImportError as exc:
        raise RuntimeError("Install gkeepapi with python3 -m pip install gkeepapi.") from exc

    keep = gkeepapi.Keep()
    if not master_token:
        raise RuntimeError("Provide --master-token or set GKEEP_MASTER_TOKEN.")
    keep.authenticate(email, master_token)
    keep.sync()

    notes: list[KeepNote] = []
    for n in keep.all():
        labels = [lbl.name for lbl in n.labels.all()]
        body = n.text or ""
        if hasattr(n, "items") and n.items:
            list_lines = [f"- [{'x' if it.checked else ' '}] {it.text}" for it in n.items]
            body = (body + "\n\n" + "\n".join(list_lines)).strip()
        notes.append(
            KeepNote(
                note_id=str(n.id),
                title=str(n.title or ""),
                text=body,
                labels=labels,
                archived=bool(n.archived),
                pinned=bool(n.pinned),
                updated_at=n.timestamps.updated.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                if getattr(n, "timestamps", None) and getattr(n.timestamps, "updated", None)
                else None,
            )
        )
    return notes


def git_commit_and_push(repo_dir: Path, message: str, push: bool) -> None:
    subprocess.run(["git", "-C", str(repo_dir), "add", "-A"], check=True)
    status = subprocess.run(
        ["git", "-C", str(repo_dir), "status", "--porcelain"],
        check=True,
        capture_output=True,
        text=True,
    )
    if not status.stdout.strip():
        print("No changes detected in Git repository; skipping commit.")
        return

    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", message], check=True)
    print(f"Committed changes: {message}")
    if push:
        subprocess.run(["git", "-C", str(repo_dir), "push"], check=True)
        print("Pushed commit to remote.")


def main(argv: Iterable[str] | None = None) -> int:
    settings = {**dotenv_values(ENV_FILE), **os.environ}
    parser = argparse.ArgumentParser(
        description="Export partitioned Google Keep notes (by label) to OKF v0.3 Markdown in a Git repo."
    )
    parser.add_argument("--email", default=settings.get("GKEEP_EMAIL"),
                        help="Google Keep account email (or set GKEEP_EMAIL).")
    parser.add_argument("--master-token", default=settings.get("GKEEP_MASTER_TOKEN"),
                        help="Google Keep master token (or set GKEEP_MASTER_TOKEN).")
    parser.add_argument(
        "--label",
        default="okf-wiki",
        help="Boundary label identifying knowledge-base notes (default: okf-wiki).",
    )
    parser.add_argument(
        "--repo-dir",
        type=Path,
        default=Path("."),
        help="Target Git repository root directory (default: current directory).",
    )
    parser.add_argument(
        "--target-subdir",
        default="wiki",
        help="Subdirectory inside --repo-dir where mirrored notes are written (default: wiki).",
    )
    parser.add_argument(
        "--commit",
        action="store_true",
        help="Stage and commit mirrored changes in --repo-dir.",
    )
    parser.add_argument(
        "--push",
        action="store_true",
        help="Push committed changes to the Git remote (implies --commit).",
    )
    parser.add_argument(
        "--commit-message",
        default=None,
        help="Custom Git commit message.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    if not args.email:
        parser.error("Provide --email or set GKEEP_EMAIL.")

    try:
        all_notes = load_notes_from_gkeepapi(args.email, args.master_token)
    except Exception as exc:
        print(f"Error loading Keep notes: {exc}", file=sys.stderr)
        return 1

    partition_label = args.label.strip().lower()
    filtered_notes = [
        n for n in all_notes if any(lbl.strip().lower() == partition_label for lbl in n.labels)
    ]

    output_root = (args.repo_dir / args.target_subdir).resolve()
    output_root.mkdir(parents=True, exist_ok=True)

    used_paths: set[str] = set()
    written_files: list[str] = []

    for note in filtered_notes:
        meta, body = extract_frontmatter_and_body(note.text)
        target_file, rel_path = resolve_target_path(note, meta, output_root, used_paths)
        target_file.parent.mkdir(parents=True, exist_ok=True)
        rendered = render_okf_markdown(note, meta, body, rel_path)
        target_file.write_text(rendered, encoding="utf-8")
        written_files.append(str(Path(args.target_subdir) / rel_path))

    print(
        f"Filtered {len(filtered_notes)} of {len(all_notes)} notes with label '{args.label}' -> "
        f"wrote {len(written_files)} OKF v0.3 file(s) under '{args.target_subdir}/'."
    )

    if args.commit or args.push:
        msg = args.commit_message or f"Mirror {len(written_files)} Keep note(s) [{args.label}]"
        git_commit_and_push(args.repo_dir.resolve(), msg, push=args.push)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
