# Your first 15 minutes with CanonGraph

For anyone opening the app for the first time. You need an Apple Silicon Mac (16 GB of memory or
more is best) and a folder of project documents you are allowed to use. Everything stays on your
Mac unless you switch on one of the features in step 4.

## 1. Install (2 minutes)

Click **Download for Mac** on the [download page](https://canongraph.net/download/), open the download, drag **CanonGraph** to Applications and open it. No account is needed.
(Developers can build it from a checkout instead: [TECHNICAL.md](TECHNICAL.md#install).)

## 2. Make a project and add documents (3 minutes, then it keeps reading)

1. Click the project name at the top left and choose **New project**. One project per client,
   engagement or piece of research. Or click **Try the sample project** to look around first: it is a made-up company's
   data room with a full, cited Overview, and nothing is read by a model or sent anywhere.
2. Click **Import** (top right) or drag a folder, files or a zip of a whole data room onto the
   window. More than 30 file types are read, including PDFs, scans, Word,
   PowerPoint, Excel, e-mail and transcripts. To have new files added on their own, watch a folder
   under **Settings, then Project**.
3. Watch the import tray: files are searchable as soon as they are read. A large data
   room takes a while; you can keep working, or close the app and it carries on when reopened.

## 3. Look around (5 minutes)

- **Documents**: what was read. Open one to see its text and tables.
- **Ask**: type a question. Answers are passages and figures, each with its source; click a
  source to see it in the document.
- **Overview**: before step 4 it shows the key documents; after it, the whole page.

## 4. Switch on Reading for the project (optional, uses your AI plan)

The Overview's facts (headline numbers, systems, people, vendors) are read with the AI you choose:
**Claude Code**, **Codex** or a model on your Mac. Open **Settings, then AI**, and turn **Reading** on for the project. The app tells you
what will be sent and records that you agreed. The first build makes roughly 10 to 45 calls,
depending on the project; you can stop it at any time.

Then open **Overview**:
- Click any number to see the sentence or cell it came from.
- **Correct** a value that is wrong, hide a row that does not belong, pin a key document.
- **Timeline**: add the dates that matter to you; dates found in the documents are offered as
  suggestions.
- Under Key documents, look at what was **set aside** (another company's documents, older
  versions). If something there should count, use the way back offered on that line.

## 5. Connect your AI tool (2 minutes)

**Settings, then AI**, under **AI apps that can use this project**, then **Connect** next to Claude Code (or Codex, Claude Desktop,
Cursor). If you work in Warp or another terminal, connect Claude Code or Codex and start it there. In Claude Code run `/canongraph:setup`, then ask about the project in plain words. Your
AI reads from the same memory and cites the same sources.

## 6. Record a call (optional)

**Calls**, then **Record**. macOS asks for the microphone and for system audio the first time. A
small bar floats on top with pause, stop and "mute my side". When you stop, the call appears in
the list with a summary; file it into a project when convenient.

## What to tell us

The most useful reports say what you did, what you expected and what you saw, with a screenshot.
In particular:

- a number, name or date on the Overview that is **wrong**, or one that is **missing** although a
  document states it (tell us which document);
- a document that was **set aside** and should not have been, or the other way round;
- anything that felt **slow** or looked stuck (note the time; **Settings, then Advanced** has
  the engine's status);
- anything about the **recorder** bar.

## Good to know

- Your data is in `~/.canongraph/`, one folder per project.
- A project of about 1,500 documents uses around 6 GB of memory while open today.
- Call recording is the newest and roughest part.
- The longer list of limits: [LIMITATIONS.md](../LIMITATIONS.md).
