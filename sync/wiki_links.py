"""Audit the local wiki's Markdown article links without contacting Keep."""

from __future__ import annotations

import argparse
import posixpath
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml
from markdown_it import MarkdownIt

MARKDOWN = MarkdownIt("commonmark")
HEADER = re.compile(rb"\A---\r?\n(.*?)^---\r?$", re.M | re.S)


class ArticleLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        fields = super().construct_mapping(node, deep)
        if len(fields) != len(node.value):
            raise ValueError("Duplicate frontmatter key")
        return fields


def split_article(content: bytes) -> tuple[dict, str]:
    match = HEADER.match(content)
    if not match:
        return {}, content.decode()
    fields = yaml.load(match[1], Loader=ArticleLoader)
    if not isinstance(fields, dict):
        raise ValueError("Expected a YAML mapping in the article header")
    return fields, content[match.end():].decode().strip()


def links(body: str):
    """CommonMark resolves reference links and skips code and image destinations."""
    for token in MARKDOWN.parse(body):
        if token.type != "inline":
            continue
        for child in token.children or []:
            if child.type == "link_open":
                yield child.attrGet("href")


def audit(root: Path, *, graph: bool = False, published: set[str] | None = None) -> list[str]:
    if not root.is_dir():
        raise ValueError(f"No wiki directory at {root}")
    errors = []
    outgoing = {}
    titles = defaultdict(list)
    ids = {}
    for path in sorted(root.rglob("*.md")):
        name = path.relative_to(root).as_posix()
        if path.is_symlink() or not path.is_file():
            errors.append(f"{name}: expected a regular article")
            continue
        try:
            fields, body = split_article(path.read_bytes())
        except (ValueError, yaml.YAMLError) as exc:
            errors.append(f"{name}: {exc}")
            continue
        if "path" in fields and fields["path"] != name:
            errors.append(f"{name}: update frontmatter path to {name}")
        if "keep_id" in fields:
            key = str(fields["keep_id"])
            if key in ids:
                errors.append(f"{name}: duplicate keep_id with {ids[key]}")
            ids[key] = name
        title = str(fields.get("title", path.stem))
        titles[title.casefold()].append(name)
        targets = set()
        for href in links(body):
            url = urlsplit(href)
            if url.scheme or url.netloc or not url.path:
                continue
            dest = unquote(url.path)
            target = posixpath.normpath(posixpath.join(posixpath.dirname(name), dest))
            if target == ".." or target.startswith(("/", "../")) or "\\" in dest:
                errors.append(f"{name}: use a relative link inside the wiki for {href}")
            elif target.endswith(".md") or not posixpath.splitext(target)[1]:
                targets.add(target)
        outgoing[name] = targets
        if graph:
            print(f"{name} ({title}) -> {', '.join(sorted(targets)) or '(none)'}")

    incoming = set()
    for name, targets in outgoing.items():
        for target in sorted(targets):
            if target not in outgoing:
                errors.append(f"{name}: missing article {target}")
            elif published is not None and name in published and target not in published:
                errors.append(f"{name}: {target} is absent from Keep. Migrate it or include --create {target}")
            elif target != name:
                incoming.add(target)
    for name in sorted(outgoing.keys() - incoming):
        print(f"No incoming links: {name}")
    for names in titles.values():
        if len(names) > 1:
            print(f"Duplicate title: {', '.join(names)}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("wiki"))
    parser.add_argument("--graph", action="store_true", help="List articles and outgoing links")
    args = parser.parse_args()
    try:
        errors = audit(args.root, graph=args.graph)
    except (OSError, ValueError) as exc:
        errors = [str(exc)]
    for error in errors:
        print(error, file=sys.stderr)
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
