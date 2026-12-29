# CanonGraph Privacy

CanonGraph is a desktop app for macOS. It reads your documents into a store on your own Mac and
lets the AI apps you connect search and read them. It is open source under the MIT licence, and
the code is the source of truth for everything below. The list of network connections the app
makes is [NETWORK_INVENTORY.md](NETWORK_INVENTORY.md).

**In short**

* Your documents, their text, the search index and everything made from them stay on your Mac
  (by default under `~/.canongraph`). The CanonGraph project never receives them.
* No account is needed to use the app.
* The app can send an anonymous "app opened" count. It holds no content, and you can switch it
  off in Settings.
* Text is sent to a model only through an AI app you connect yourself, or through a feature you
  switch on.

## What stays on your Mac

Your documents or copies of them, their extracted text, tables and quotes, the entities and links
found in them, your questions and answers, your decisions, templates and settings. The search
index and the bundled models run on your Mac. Delete the app and that folder, and it is gone.

## What the app sends

* **An anonymous "app opened" count**, at most once a day, and only in builds that carry a counting
  key. It holds the app version, your operating system name and major version, your CPU type and a
  random number made on first run: no account or user id, and never document text, file names,
  paths, names found in documents, questions or answers. Like any web request it reaches the
  counting service with your IP address, which is not used for location. Settings → Advanced → Privacy has a
  switch to turn it off. The exact fields are in
  `desktop/src-tauri/src/usage/schema.json`, and a test fails if the app sends anything not on that
  list.
* **Update checks.** The app asks the release server whether a newer version exists. That request
  carries your IP address, the app version and your Mac's platform. Updates are signed and verified
  before they are installed.
* **Downloads you start.** A local language model or the call-transcription models are fetched
  directly from their publishers (Hugging Face, GitHub) only when you click to download them.

## AI apps and model features

An AI app you connect (Claude Desktop, Claude Code, Codex, Cursor) can read from your project and
may send what it reads to its own provider, under that provider's terms. CanonGraph does not make
that connection.

Some CanonGraph features read documents with a model: reading, the Overview's questions and
written call summaries. Each is chosen in Settings, which says who receives the text before you
agree. The choices are your own Claude Code, your own Codex, the model on your Mac (nothing leaves
your Mac), or a command you configure. CanonGraph keeps a record of your agreement and of how much
was sent, never the text itself.

## Keeping and deleting data

Project folders are readable only by your macOS user. The files are not encrypted by CanonGraph,
so keep FileVault turned on. Removing a document or retracting a fact deletes it from the store
and scrubs the database; see [SECURITY.md](../SECURITY.md) for exactly what that does and does not
guarantee.

## Questions

Write to canongraphai@gmail.com, or open an issue in the repository. "Send feedback" in the app opens a page of
the website in your browser, with the app's version in the address and nothing else; an e-mail goes only when you
send it. To report a security problem privately, see
[SECURITY.md](../SECURITY.md).
