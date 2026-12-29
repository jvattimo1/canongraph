---
layout: ../../layouts/Doc.astro
title: Privacy and your data
description: Where CanonGraph keeps your project, what can leave your Mac, and how deleting works.
---

# Privacy and your data

Your files and everything made from them are kept on your Mac. Text leaves it only through an AI app you connect or a feature you agree to.

## What stays on your Mac

- a copy of each file you add, with its text and tables
- the search index
- call recordings and transcripts
- your notes, corrections and settings

Each project has its own folder in `~/.canongraph`, which only your macOS user account can read. CanonGraph doesn't encrypt these files, so keep **FileVault** turned on.

## What can leave your Mac

| What | When | Who receives it |
|---|---|---|
| Passages your AI app asks for | When you use a connected AI app | That app, which may send them to its provider |
| Document or call text | When you agree to a feature such as Reading or written call summaries | The AI you choose, named before you agree |
| An anonymous "app opened" count | At most once a day | The counting service; no content is sent |
| Update checks and downloads | When the app looks for a new version, or you download a model | The site that hosts them |

You can switch the count off in **Settings, then Advanced**, under **Privacy**. If you choose a model that runs on your Mac, text for that feature stays there.

The full statement is on the [privacy page](../../privacy/).

## Deleting

Deleting your original file does not delete CanonGraph's copy. Remove the document in the app: a preview shows what goes with it.

Removing a document deletes its text and stored file, and any facts that came only from it. Backups, such as Time Machine, may still hold older copies.
