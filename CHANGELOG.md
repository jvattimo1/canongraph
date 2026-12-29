# Changelog

Notable changes to CanonGraph, newest first. Versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [2.1.2]

### Fixes in how CanonGraph removes, saves and undoes
- When you removed a document while other files were importing, its text could stay in the project's working files on
  your Mac, although the app no longer showed it. It is now wiped every time. A project with an earlier removal is wiped
  once, after your next change such as a removal, merge or undo.
- A change to a project's structure could be put back by itself if the project was being opened at that same moment.
- After Undo of a settled disagreement, the item comes back on the Briefing by itself.

### Security updates to outside components
- Two libraries in the Mac app are updated to versions with known problems fixed.
- The app no longer carries folder names from the computer it was built on.

## [2.1.1]

### Fixes in how CanonGraph reads and pastes text
- A specially written line in a document could make the reader of request lists hang.
- Text pasted into a document drops every markup tag, including ones hidden inside another.
- The words of a question are no longer written to the app's debug log.

### Security updates to outside components
- The PDF fallback reader and other outside components are updated to versions with known problems fixed.

## [2.1.0]

The first open-source release of the desktop app, under the MIT licence. (Versions 0.2.0 and 0.3.0 on
PyPI were an earlier, different form of the project under Apache-2.0; see [NOTICE](NOTICE).)

### What CanonGraph does
- Imports PDFs (scans are read on the Mac), Word, PowerPoint, Excel, CSV, Markdown, transcripts and
  call recordings into one local store per project.
- Gives AI apps (Claude Desktop, Claude Code, Codex, Cursor) seven tools to search, read and count, with
  the document, page, cell or minute behind every answer.
- Keeps an Overview of each project, and remembers what earlier sessions concluded.
- Fills your own templates from cited facts. A finished deck, memo or note works as a sample without any
  fields in it, and the new file says what of the sample is still in it.
- **Help**, then **Send feedback**, opens a page with an e-mail address and the public discussions.

### Good to know
- macOS on Apple silicon only. Windows is planned.
- The list of disagreements between documents is hidden while it is reworked.
- What does not work well yet is in [LIMITATIONS.md](LIMITATIONS.md).
