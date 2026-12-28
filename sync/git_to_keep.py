#!/usr/bin/env python3
"""Preview local wiki changes and explicitly publish reviewed changes to Google Keep."""

from __future__ import annotations

import argparse
import dataclasses
import difflib
import json
import os
import sys
from datetime import date
from pathlib import Path
from typing import Any, Iterable

import gkeepapi
import yaml
from dotenv import dotenv_values

if __package__:
    from . import keep_to_git as mirror, wiki_links
else:
    import keep_to_git as mirror
    import wiki_links


@dataclasses.dataclass
class Change:
    article: mirror.Article
    note_id: str | None
    title: str
    text: str


def prepare(article: mirror.Article, note_id: str | None) -> Change:
    fields, body = wiki_links.split_article(article.content)
    fields.pop("keep_id", None)
    if fields.get("path") != article.path:
        raise ValueError(f"{article.path}: update frontmatter path to the actual wiki-relative filename")
    for key in ("title", "type", "timestamp"):
        if key not in fields or not str(fields[key]).strip():
            raise ValueError(f"{article.path}: missing {key}")
    if not isinstance(fields.get("tags"), list):
        raise ValueError(f"{article.path}: tags must be a YAML list")
    # YAML recognizes unquoted ISO timestamps as datetime objects.
    if isinstance(fields["timestamp"], date):
        fields["timestamp"] = fields["timestamp"].isoformat()
    for key, value in fields.items():
        if not isinstance(key, str) or key != key.lower():
            raise ValueError(f"{article.path}: use lowercase metadata keys")
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            if key not in ("title", "type", "status", "timestamp"):
                continue
        if not isinstance(value, str):
            raise ValueError(f"{article.path}: use strings or lists of strings for {key}")
    header = yaml.safe_dump(fields, sort_keys=False, allow_unicode=True, width=float("inf"))
    text = f"---\n{header}---" + (f"\n\n{body}" if body else "")
    if mirror.extract_frontmatter_and_body(text) != (fields, body):
        raise ValueError(f"{article.path}: metadata cannot round-trip through Keep")
    return Change(article, note_id, fields["title"], text)


def selected(keep: Any, label: str) -> dict[str, Any]:
    return {
        str(n.id): n for n in keep.all() if not n.trashed
        and any(item.name.casefold() == label.casefold() for item in n.labels.all())
    }


def plan(root: Path, state: dict[str, mirror.Snapshot], nodes: dict[str, Any],
         create: list[str]) -> list[Change]:
    articles, legacy = mirror.index_articles(root)
    published = {a.path for a in articles.values()} | set(create)
    errors = wiki_links.audit(root, published=published)
    changes = []
    for key in sorted(articles.keys() | state.keys() | nodes.keys()):
        if key not in state:
            errors.append(f"{key}: no baseline, run the Keep export first")
            continue
        if key not in articles or key not in nodes:
            missing = "Markdown" if key not in articles else "labeled Keep note"
            errors.append(f"{key}: missing {missing}, deletion is never automatic")
            continue
        article, previous, node = articles[key], state[key], nodes[key]
        local = article.path != previous.path or mirror.digest(article.content) != previous.git_hash
        if mirror.keep_digest(mirror.read_note(node)) != previous.keep_hash:
            reason = "both sides changed" if local else "Keep changed, export first"
            errors.append(f"{article.path}: {reason}")
        elif local:
            if not isinstance(node, gkeepapi.node.Note):
                errors.append(f"{article.path}: refusing to replace a Keep checklist")
            else:
                changes.append(prepare(article, key))

    untracked = {a.path: a for group in legacy.values() for a in group}
    titles = {n.title.strip().casefold() for n in nodes.values()}
    titles.update(c.title.strip().casefold() for c in changes)
    for node in nodes.values():
        fields, _ = mirror.extract_frontmatter_and_body(node.text)
        if "title" in fields:
            titles.add(str(fields["title"]).strip().casefold())
    for name in sorted(create):
        if name not in untracked:
            errors.append(f"{name}: --create requires a new OKF article without keep_id")
            continue
        change = prepare(untracked.pop(name), None)
        title = change.title.strip().casefold()
        if title in titles:
            errors.append(f"{name}: title already exists, check for a duplicate or migrate first")
            continue
        titles.add(title)
        changes.append(change)
    for name in sorted(untracked):
        print(f"Skipped article without keep_id: {name}")
    if errors:
        raise ValueError("\n".join(errors))
    return changes


def preview(changes: list[Change], nodes: dict[str, Any], status_only: bool) -> None:
    for change in changes:
        path = change.article.path
        node = nodes.get(change.note_id)
        print(f"Update {change.note_id}: {path}" if node else f"Create: {path}")
        if not status_only:
            before = f"{node.title}\n{node.text}" if node else ""
            after = f"{change.title}\n{change.text}"
            for line in difflib.unified_diff(before.splitlines(), after.splitlines(),
                                             fromfile="Keep", tofile=path, lineterm=""):
                print(line)


def publish(keep: Any, label: str, changes: list[Change], root: Path,
            state: dict[str, mirror.Snapshot]) -> None:
    manifest = root / ".okf-sync.json"

    def check_files():
        if mirror.load_manifest(manifest) != state:
            raise ValueError("Manifest changed during write-back")
        for change in changes:
            path = root / change.article.path
            if path.resolve() != path or path.read_bytes() != change.article.content:
                raise ValueError(f"Local article changed during write-back: {path}")

    check_files()
    remote_label = keep.findLabel(label)
    if not remote_label:
        raise ValueError(f"Missing Keep label {label}")
    expected = {}
    for change in changes:
        if change.note_id:
            node = keep.get(change.note_id)
            node.title = change.title
            node.text = change.text
        else:
            node = keep.createNote(change.title, change.text)
            node.labels.add(remote_label)
        expected[str(node.id)] = mirror.read_note(node)

    # A failed upload may have reached Keep. Never retry a create blindly.
    keep.sync()
    keep.sync(resync=True)
    remote = selected(keep, label)
    for key, note in expected.items():
        node = remote.get(key)
        if not isinstance(node, gkeepapi.node.Note):
            raise ValueError(f"Could not verify {key} in Keep")
        # Only the server timestamp and label order may change on upload.
        actual = mirror.read_note(node)
        note.updated_at = actual.updated_at
        if mirror.keep_digest(actual) != mirror.keep_digest(note):
            raise ValueError(f"Could not verify {key} in Keep")

    check_files()
    for key, change in zip(expected, changes, strict=True):
        path, content = change.article.path, change.article.content
        if change.note_id is None:
            first, rest = content.split(b"\n", 1)
            line = yaml.safe_dump({"keep_id": key}).encode()
            content = first + b"\n" + line + rest
            mirror.atomic_write(root / path, content)
        note = mirror.read_note(remote[key])
        state[key] = mirror.Snapshot(path, path, mirror.keep_digest(note), mirror.digest(content))
    mirror.save_manifest(manifest, state)


def main(argv: Iterable[str] | None = None) -> int:
    settings = {**dotenv_values(mirror.ENV_FILE), **os.environ}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", default=settings.get("GKEEP_EMAIL"))
    parser.add_argument("--repo-dir", type=Path, default=Path("."))
    parser.add_argument("--target-subdir", default="wiki")
    parser.add_argument("--label", default="okf-wiki")
    parser.add_argument("--create", action="append", default=[], metavar="PATH",
                        help="Also create this new wiki-relative Markdown article (repeatable)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Show planned changes (default)")
    mode.add_argument("--status", action="store_true", help="Omit note content from the preview")
    mode.add_argument("--apply", action="store_true", help="Write all planned updates to Keep")
    parser.add_argument("--expect-plan", help="Require the exact plan ID printed during review")
    args = parser.parse_args(argv)
    if not args.email or not args.label.strip():
        parser.error("Provide GKEEP_EMAIL or --email and a nonempty label")
    root = (args.repo_dir / args.target_subdir).resolve()
    publishing = False
    try:
        state = mirror.load_manifest(root / ".okf-sync.json")
        keep = mirror.connect_keep(args.email, settings.get("GKEEP_MASTER_TOKEN"))
        nodes = selected(keep, args.label)
        changes = plan(root, state, nodes, args.create)
        preview(changes, nodes, args.status)
        fingerprint = [args.email, args.label, [
            [c.note_id, state[c.note_id].keep_hash if c.note_id else None,
             c.article.path, mirror.digest(c.article.content), c.title, c.text] for c in changes
        ]]
        plan_id = mirror.digest(json.dumps(fingerprint).encode())
        if args.expect_plan and args.expect_plan != plan_id:
            raise ValueError("Plan differs from the reviewed preview. Review again.")
        if not changes:
            print("No changes to publish.")
        elif not args.apply:
            print(f"Preview only. Plan ID: {plan_id}")
        else:
            publishing = True
            publish(keep, args.label, changes, root, state)
            print(f"Verified {len(changes)} article(s) in Keep. Review and commit wiki changes.")
    except Exception as exc:
        print(f"Write-back stopped: {exc}", file=sys.stderr)
        if publishing:
            print("Keep may have changed. Inspect Keep and Git before retrying.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
