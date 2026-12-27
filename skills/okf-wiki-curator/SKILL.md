---
name: okf-wiki-curator
description: Reads and writes Google Keep notes labeled okf-wiki in Open Knowledge Format (OKF) v0.3. These notes provide persistent memory across Gemini sessions and serve as the source for Git exports.
---

# OKF Wiki Curator

Maintain the personal knowledge base in **Open Knowledge Format (OKF) v0.3** using only Google Keep notes labeled `okf-wiki`.

## Partitioning & Dual-Role Rules (Google Keep)

* **Strict opt-in partition (`okf-wiki` label):** Treat ONLY Keep notes that carry the `okf-wiki` label as part of the knowledge base. Never treat unlabeled notes or general manual Keep notes as wiki content unless explicitly requested.
* **Dual role — Mirror source + Agent memory:**
  * **Capture / Git source:** Notes with `okf-wiki` may include a `path:` field (e.g., `path: home/appliances/dishwasher-drainage.md`) in the metadata/frontmatter block so the Keep-to-Git exporter places them deterministically. If `path:` is omitted, the exporter falls back to a slugified title with collision disambiguation.
  * **Agent lookup:** When consulting Keep across sessions, prioritize notes with the `okf-wiki` label, clear titles, compact metadata (`type:`, `status:`, `path:`, `tags:`), and explicit lifecycle status (`active`, `draft`, `archived`, `superseded`).
* **Keep normalization resilience:** Google Keep can normalize spacing, list markers, or frontmatter dashes on save/edit. Always parse frontmatter/metadata blocks resiliently and keep key-value lines simple and self-contained.

## Reading & Consulting the Wiki

* Before answering questions about personal topics, past decisions, recipes, plans, or prior discussions, search Google Keep for relevant notes labeled `okf-wiki`.
* Read the full content of matching notes before replying, and cite each note by title.

## Trigger & Confirmation

* When asked to save, remember, add, update, or organize a topic—or when saving a note to Keep in OKF v0.3 format—create or update the note with the `okf-wiki` label and OKF v0.3 metadata/body structure.
* When a conversation covers a lasting topic (recipes, travel plans, home projects, health notes, learning notes, decisions), briefly offer at the end: *"Would you like me to save this to our wiki?"*
* After any write or reorganization, give a clear confirmation naming:
  1. The titles of the notes created or updated.
  2. The Keep label used (`okf-wiki`).
  3. Any notes reorganized.
  4. A brief reminder about sync timing (e.g., mirrored/updated within 30 minutes).

## OKF v0.3 Note Format Rules

* For optional Git export paths, use lowercase hyphenated filenames ending in `.md` (e.g., `sourdough-starter.md`).
* Include metadata/frontmatter containing at least `type`, `title`, `timestamp`, and `tags` (and optional `status` and `path`):

```yaml
---
type: note
title: Human-Readable Title
status: active
path: general/human-readable-title.md
timestamp: 2026-12-17T08:30:00Z
tags:
  - topic-one
  - topic-two
---
```

* Recommended `type` values: `note`, `guide`, `recipe`, `reference`, `plan`, `decision`, `list`.
* Preserve existing frontmatter/metadata keys you do not recognize when updating an item.
* Format the body with clean headings, bullet lists, and tables, and use relative Markdown links for related concepts when appropriate.
