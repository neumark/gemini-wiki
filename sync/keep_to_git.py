#!/usr/bin/env python3
"""Mirror partitioned Google Keep notes (labeled `okf-wiki`) into a local Git repository in OKF v0.3 format."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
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

    # The write-back command emits YAML with quoted scalars. Parse those
    # losslessly, including escaped apostrophes, before the Keep fallback.
    try:
        parsed = yaml.safe_load("\n".join(fm_lines))
    except yaml.YAMLError:
        parsed = None
    if isinstance(parsed, dict) and all(
        isinstance(key, str) and (isinstance(value, str) or
        isinstance(value, list) and all(isinstance(item, str) for item in value))
        for key, value in parsed.items()
    ):
        return {key.lower(): value for key, value in parsed.items()}, body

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


def render_okf_markdown(
    note: KeepNote, meta: dict[str, Any], body: str, rel_path: str, *, include_id: bool = True,
) -> str:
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
        "keep_id": note.note_id,
        "type": note_type,
        "title": title,
        "status": status,
        "path": rel_path,
        "timestamp": timestamp,
        "tags": tags,
    }
    fields.update({key: value for key, value in meta.items() if key not in fields})
    if not include_id:
        del fields["keep_id"]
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
    if ".." in Path(rel).parts or (base_dir / norm_rel).resolve() != base_dir.resolve() / norm_rel:
        raise ValueError(f"Note path outside wiki: {norm_rel}")
    if norm_rel in used_paths:
        norm_rel = collision_path(norm_rel, note.note_id)
        if norm_rel in used_paths:
            raise ValueError(f"Path already in use: {norm_rel}")

    used_paths.add(norm_rel)
    return base_dir / norm_rel, norm_rel


def connect_keep(email: str, master_token: str | None) -> Any:
    """Authenticate and download a fresh snapshot without uploading local edits."""
    try:
        import gkeepapi  # type: ignore
    except ImportError as exc:
        raise RuntimeError("Install gkeepapi with python3 -m pip install gkeepapi.") from exc

    keep = gkeepapi.Keep()
    if not master_token:
        raise RuntimeError("Provide --master-token or set GKEEP_MASTER_TOKEN.")
    keep.authenticate(email, master_token)
    return keep


def read_note(n: Any) -> KeepNote:
    labels = [lbl.name for lbl in n.labels.all()]
    body = n.text or ""
    if hasattr(n, "items") and n.items:
        list_lines = [f"- [{'x' if it.checked else ' '}] {it.text}" for it in n.items]
        body = (body + "\n\n" + "\n".join(list_lines)).strip()
    return KeepNote(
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


def load_notes_from_gkeepapi(email: str, master_token: str | None) -> list[KeepNote]:
    keep = connect_keep(email, master_token)
    return [read_note(n) for n in keep.all() if not n.trashed]


def keep_digest(note: KeepNote) -> str:
    source = dataclasses.replace(note, labels=sorted(note.labels))
    return digest(json.dumps(dataclasses.asdict(source), sort_keys=True).encode())


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def collision_path(path: str, note_id: str) -> str:
    p = Path(path)
    return p.with_name(f"{p.stem}-{digest(note_id.encode())[:6]}{p.suffix}").as_posix()


@dataclasses.dataclass
class Snapshot:
    path: str
    source_path: str
    keep_hash: str
    git_hash: str


def load_manifest(path: Path) -> dict[str, Snapshot]:
    if path.is_symlink():
        raise ValueError(f"Refusing symlinked manifest: {path}")
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    try:
        if data["version"] != 1:
            raise ValueError(f"Unsupported manifest version in {path}")
        state = {key: Snapshot(**value) for key, value in data["notes"].items()}
        for entry in state.values():
            if not all(isinstance(v, str) and v for v in dataclasses.astuple(entry)):
                raise ValueError(f"Invalid manifest entry in {path}")
        return state
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Invalid manifest: {path}") from exc


def save_manifest(manifest: Path, state: dict[str, Snapshot]) -> None:
    data = {"version": 1, "notes": {k: dataclasses.asdict(v) for k, v in state.items()}}
    content = (json.dumps(data, sort_keys=True, indent=2) + "\n").encode()
    if not manifest.exists() or manifest.read_bytes() != content:
        atomic_write(manifest, content)


def atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(content)
        Path(tmp.name).replace(path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


@dataclasses.dataclass
class Article:
    path: str
    content: bytes


def index_articles(root: Path) -> tuple[dict[str, Article], dict[bytes, list[Article]]]:
    """Index by actual location. An article's path field may be stale after a move."""
    articles: dict[str, Article] = {}
    legacy: dict[bytes, list[Article]] = defaultdict(list)
    for path in root.rglob("*.md"):
        if path.is_symlink() or not path.is_file():
            continue
        article = Article(path.relative_to(root).as_posix(), path.read_bytes())
        match = re.match(rb"\A---\r?\n(.*?)^---\r?$", article.content, re.M | re.S)
        if not match:
            continue
        fields = yaml.safe_load(match[1])
        if not isinstance(fields, dict):
            continue
        if "keep_id" in fields:
            note_id = str(fields["keep_id"])
            if not fields["keep_id"] or note_id in articles:
                raise ValueError(f"Empty or duplicate keep_id {note_id!r} in {article.path}")
            articles[note_id] = article
        elif "path" in fields or {"title", "type", "timestamp"} <= fields.keys():
            legacy[article.content].append(article)
    return articles, legacy


def match_legacy(
    notes: list[KeepNote], root: Path, legacy: dict[bytes, list[Article]],
) -> dict[str, tuple[Article, str]]:
    """Only migrate exact, one-to-one matches of the previous exporter's output."""
    candidates: dict[str, list[tuple[Article, str]]] = defaultdict(list)
    owners: dict[str, set[str]] = defaultdict(set)
    for note in notes:
        meta, body = extract_frontmatter_and_body(note.text)
        _, preferred = resolve_target_path(note, meta, root, set())
        # The old exporter assigned collision suffixes in Keep iteration order.
        for rel in (preferred, collision_path(preferred, note.note_id)):
            old = render_okf_markdown(note, meta, body, rel, include_id=False).encode()
            for article in legacy.get(old, []):
                candidates[note.note_id].append((article, rel))
                owners[article.path].add(note.note_id)
    return {
        key: matches[0] for key, matches in candidates.items()
        if len(matches) == 1 and len(owners[matches[0][0].path]) == 1
    }


def write_article(root: Path, article: Article | None, target: Path, rendered: bytes) -> None:
    if not article or root / article.path != target:
        if target.exists() or target.is_symlink():
            raise ValueError(f"Destination appeared during export: {target}")
    if article:
        old = root / article.path
        if old.is_symlink() or old.read_bytes() != article.content:
            raise ValueError(f"Article changed during export: {article.path}")
        if old != target:
            target.parent.mkdir(parents=True, exist_ok=True)
            old.rename(target)
    atomic_write(target, rendered)


def export_notes(
    root: Path, notes: list[KeepNote], dry_run: bool, allow_new: set[str],
) -> tuple[int, int]:
    manifest = root / ".okf-sync.json"
    state = load_manifest(manifest)
    articles, legacy = index_articles(root)
    incoming = {n.note_id: n for n in notes}
    if len(incoming) != len(notes):
        raise ValueError("Duplicate Keep IDs in export")
    unknown = [n for n in notes if n.note_id not in articles and n.note_id not in state]
    matches = match_legacy(unknown, root, legacy) if legacy else {}
    unmatched = {a.path for group in legacy.values() for a in group} - {a.path for a, _ in matches.values()}
    for path in sorted(unmatched):
        print(f"Unmatched legacy article: {path}", file=sys.stderr)

    conflicts = 0
    writes: list[tuple[Article | None, Path, bytes]] = []

    def conflict(note_id: str, reason: str) -> None:
        nonlocal conflicts
        conflicts += 1
        print(f"Conflict {note_id}: {reason}", file=sys.stderr)

    for key in sorted(state.keys() - incoming.keys()):
        conflict(key, f"missing from Keep selection, retained {state[key].path}")

    # Reserve both current and last-synced paths, including missing/moved articles.
    used = {a.path for a in articles.values()} | {s.path for s in state.values()}
    for article, original in matches.values():
        used.update((article.path, original))

    for key, note in sorted(incoming.items()):
        previous = state.get(key)
        article = articles.get(key)
        keep_hash = keep_digest(note)
        if previous:
            if not article:
                conflict(key, f"missing Markdown article (last seen at {previous.path})")
                continue
            if article.path != previous.path or digest(article.content) != previous.git_hash:
                if keep_hash != previous.keep_hash:
                    conflict(key, f"both Keep and Git changed: {article.path}")
                else:
                    print(f"Preserved Git changes: {article.path} ({key})")
                continue
            if keep_hash == previous.keep_hash:
                continue

        meta, body = extract_frontmatter_and_body(note.text)
        _, preferred = resolve_target_path(note, meta, root, set())
        if article and not previous:
            # Manually adding an ID establishes identity only. Use Keep's
            # rendering as the baseline so local differences stay protected.
            baseline = render_okf_markdown(note, meta, body, preferred).encode()
            state[key] = Snapshot(preferred, preferred, keep_hash, digest(baseline))
            print(f"Index {key}: {article.path}")
            continue

        if key in matches:
            article, rel = matches[key]
            destination = article.path
            action = "Migrate"
        else:
            if not article and unmatched and key not in allow_new:
                conflict(key, f"review unmatched legacy articles before creating {preferred}")
                continue
            if previous and preferred == previous.source_path:
                rel = previous.path
            else:
                _, rel = resolve_target_path(note, meta, root, used)
            destination = rel
            action = "Update" if previous else "Create"

        rendered = render_okf_markdown(note, meta, body, rel).encode()
        target = root / destination
        if not article or destination != article.path:
            if target.exists() or target.is_symlink():
                conflict(key, f"destination exists: {destination}")
                continue
        if not article or article.content != rendered or article.path != destination:
            print(f"{action} {key}: {destination}")
            writes.append((article, target, rendered))
        state[key] = Snapshot(rel, preferred, keep_hash, digest(rendered))

    if not dry_run and state:
        for article, target, rendered in writes:
            write_article(root, article, target, rendered)
        save_manifest(manifest, state)
    return len(writes), conflicts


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
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without writing or committing.")
    parser.add_argument(
        "--allow-new", action="append", default=[], metavar="ID",
        help="Export this new Keep ID despite unmatched legacy articles (repeatable).",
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
    try:
        written, conflicts = export_notes(output_root, filtered_notes, args.dry_run, set(args.allow_new))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"Export failed: {exc}", file=sys.stderr)
        return 1

    print(f"{len(filtered_notes)} notes with label '{args.label}', "
          f"{written} file(s) {'planned' if args.dry_run else 'written'}, {conflicts} conflict(s).")
    if conflicts:
        return 1
    if not args.dry_run and (args.commit or args.push):
        msg = args.commit_message or f"Mirror {written} Keep note(s) [{args.label}]"
        git_commit_and_push(args.repo_dir.resolve(), msg, push=args.push)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
