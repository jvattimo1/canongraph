// The six layers and five stories of the explorer at the top of the home page. Every line states what the
// app does today; the files that do it are named beside each layer. Change the words when the code changes.
export const layers = [
  { id: "files", name: "Your files and calls", // desktop/src-tauri/src/watch.rs, recorder/, canongraph/import_queue.py, calls/importer.py
    line: "Everything a project runs on, in one place: what's written down, what's said, and what sits in other tools.",
    facts: ["Files: PDFs, Word, Excel, PowerPoint, e-mail, scans and more, one at a time or by the folder", "Calls: record any call on your Mac with no bot in the meeting, or add a recording", "Other tools: your AI app can bring in pages and calls from the tools it's connected to", "Watched folders: new and changed files arrive by themselves"],
    nerd: "Imports run in a queue in their own process, so the app stays quick. If you quit halfway, they carry on next time. Your originals are never changed.",
    more: ["#files", "Everything you can bring in"] },
  { id: "reading", name: "Unpacking", // extract/registry.py, extract/ocr.py, chunk.py, tabular/, locators.py, calls/transcribe.py
    line: "Each file and call is taken apart carefully, and nothing loses its place.",
    facts: ["Documents become short passages that remember their page or slide", "Spreadsheets stay real tables, down to the cell", "Calls become transcripts, with a label for each speaker and the minute it was said", "Scans are read with text recognition"],
    nerd: "Each format has its own reader. Speech and scans are turned into text on your Mac. E-mail attachments and the files in a zip become documents of their own.",
    more: ["#calls", "What you get from a call"] },
  { id: "memory", name: "Memory", // backends/sqlite_log_store.py, rag/sqlite_vec_index.py, tabular/project.py, docdates/, families/
    line: "This is the lasting part. It's still there when a chat ends.",
    facts: ["Indexed by word and by meaning, so you don't need the exact phrase", "Tables you can add up, with every number tied to its cell", "New versions sit beside old ones, so you can see what moved", "Notes and decisions are kept with the files they came from"],
    nerd: "Each project is its own folder on your Mac, built on SQLite. Changes go into a running history, and the indexes can be rebuilt from it.",
    more: ["#privacy", "Where your data stays"] },
  { id: "graph", name: "Graph", // spotter.py (GLiNER2), linker.py, identity.py, autonomy/, spine.py (which types become points)
    line: "The people and things inside your files and calls become a map.",
    facts: ["People, companies, products, projects and contracts become points on the map", "Each one leads back to the passages that mention it, in a file or in a call", "Different spellings of a name are brought together", "New facts stay marked as tentative until they earn more trust"],
    nerd: "A small model on your Mac (GLiNER2) finds the names. A fact is kept with the quote it came from, and a second independent source raises its trust.",
    more: ["#graph", "See a graph"] },
  { id: "recall", name: "Recall", // server.search, graph_arm.py, onnx_rerank.py, codemode/, changes.py
    line: "Finds the few passages that matter, so your AI app doesn't have to read everything.",
    facts: ["Searches by word, by meaning and along the links in the graph", "A second look puts the strongest passages first", "Totals and comparisons are worked out by code, not guessed", "Knows what changed, and which version is newer"],
    nerd: "The three result lists are merged by rank, then a small re-ranking model on your Mac scores the finalists against your question.",
    more: ["#results", "What that saves"] },
  { id: "apps", name: "Your AI apps", // slim.py (seven tools), clients_rest.py, session_log.py, templates/, panels.py
    line: "Work in the AI you already use. All of them share the same project.",
    facts: ["Ask, compare and calculate, with answers that can point to the page, cell or minute", "Turn a deck, memo or workbook you like into a new one from your project", "Keep a table, chart or checklist on your project page", "Save a decision in Claude and pick it up in Codex"],
    nerd: "Apps connect through MCP, a standard way to give an AI tools. CanonGraph offers seven, such as search, read, map and remember.",
    more: ["#connect", "Connect your app"] },
] as const;

export type LayerId = (typeof layers)[number]["id"];
// bridge: this step travels down the outside of the stack, carried by the AI app
type Step = { at: LayerId; h: string; p: string; bridge?: boolean };
export const journeys: { id: string; name: string; steps: Step[] }[] = [
  { id: "context", name: "Build your context", steps: [
    { at: "files", h: "Bring in the whole project", p: "Drop in a folder with everything in it: contracts, models, decks, e-mail, scans. Add the calls. It has handled a project of about 1,500 documents." },
    { at: "reading", h: "Every format is opened up", p: "Pages become passages, spreadsheets become tables you can calculate with, and calls become transcripts. Each piece remembers where it came from." },
    { at: "memory", h: "It's searchable early on", p: "Files can be searched as they finish, while the rest are still coming in. Drafts and finals of the same document are grouped." },
    { at: "graph", h: "The connections appear", p: "The same supplier in a contract, a budget line and a call becomes one point on the map, linked to all three." },
    { at: "apps", h: "Every AI app starts informed", p: "Claude, Codex, Cursor and Warp all begin from the same context. You don't upload or explain it again." },
  ] },
  { id: "call", name: "Capture a call", steps: [
    { at: "files", h: "Press record on any call", p: "CanonGraph records your side and theirs straight from your Mac, so no bot joins the meeting." },
    { at: "reading", h: "It's written up on your Mac", p: "The words appear while you talk. Afterwards each speaker gets a label, and people you've named are recognised next time." },
    { at: "memory", h: "You get the notes", p: "A summary with decisions, actions, figures and open questions. Each line links to the minute it was said." },
    { at: "graph", h: "What was said joins what was written", p: "The people, companies and contracts mentioned on the call are linked to the documents about them." },
    { at: "recall", h: "Ask across both", p: "“What did they say about renewal, and does the contract agree?”" },
    { at: "apps", h: "Walk into the next one ready", p: "Get a one-page brief on the people you're meeting, and see what became of the last call's actions." },
  ] },
  { id: "tools", name: "Bring in other tools", steps: [
    { at: "apps", h: "Your AI app is the bridge", p: "It may already be connected to Notion, Teams, Otter or your drive. There's no second connection to set up in CanonGraph." },
    { at: "apps", h: "Just ask for it", p: "“Bring in last week's calls from Notion, and the project brief.”" },
    { at: "files", bridge: true, h: "It carries them across", p: "Your AI app reads the page or call with its own connection and hands it to CanonGraph. Your logins for those tools never reach CanonGraph." },
    { at: "reading", h: "It's treated like everything else", p: "Text is split into passages, and a call keeps its speakers and times. If a call is already there, it isn't added twice." },
    { at: "graph", h: "One context, whatever the source", p: "What came from Notion now connects to your spreadsheets and your recordings." },
  ] },
  { id: "work", name: "Get work done", steps: [
    { at: "apps", h: "Ask for something hard", p: "“Which contracts renew this year, what do they add up to, and what did we promise on the calls?”" },
    { at: "recall", h: "Three kinds of search set off", p: "One looks for the words, one for the meaning, and one follows the links from each supplier." },
    { at: "memory", h: "The maths is done as code", p: "The total is calculated from the real cells, so you can check every number behind it." },
    { at: "recall", h: "Only the best comes back", p: "The strongest passages rise to the top. Your AI app reads those, not every file." },
    { at: "apps", h: "Turn it into finished work", p: "Get an answer with its sources, a deck in the style of your last one, or a table that stays on your project page and updates." },
    { at: "memory", h: "What you decide is remembered", p: "Save the conclusion, and the next session starts from it, in any of your AI apps." },
  ] },
  { id: "idle", name: "While you're away", steps: [
    { at: "files", h: "It keeps watch", p: "A new draft lands in a folder you're watching. Only that file is read, and it's linked to the version before it." },
    { at: "memory", h: "It catches up", p: "When the app is quiet it writes call summaries that are waiting and brings your project page up to date, using the AI you chose." },
    { at: "graph", h: "Then it dreams", p: "It goes back over what's new together with what it already knows, and links files and calls that belong together. Each link needs a quote from both sides." },
    { at: "graph", h: "It rethinks the project", p: "It revises its short understanding of the project and notes the questions still open. It never changes your files or figures, and you can undo anything it did." },
    { at: "recall", h: "It tests itself", p: "It picks facts from your own tables and headings, and checks that search can find them." },
    { at: "apps", h: "You come back to a smarter project", p: "“What changed since Monday, and what's still open?”" },
  ] },
];
export const idleNote = "Dreaming is part of Reading, which you switch on for each project.";
