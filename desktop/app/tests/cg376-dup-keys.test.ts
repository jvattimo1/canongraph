// cg376: a loop key taken from document data (a document id, a label, a name) can repeat, and a repeated
// key blanks the whole screen. Overview components key such loops with the row position added.
import { describe, expect, it } from "vitest";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { render } from "svelte/server";
import DataTable from "../src/components/overview/DataTable.svelte";

const dir = new URL("../src/components/overview", import.meta.url).pathname;

describe("cg376 loop keys", () => {
  it("no Overview component keys a loop on a bare data field", () => {
    const bad: string[] = [];
    for (const f of readdirSync(dir).filter((n) => n.endsWith(".svelte"))) {
      const text = readFileSync(join(dir, f), "utf8");
      for (const m of text.matchAll(/\{#each [^}]*? as ([a-z]+) *\(\1\.(doc_id|label|name|value|title|text|document|country|sheet|column|where)\)\}/g)) bad.push(`${f}: ${m[0]}`);
    }
    expect(bad).toEqual([]);
  });

  it("a person who appears twice under the same label still draws", () => {
    const src = { document: "Larch plan.docx", doc_id: "d1", where: null, quote: "" };
    const model = {
      label: "Key people",
      columns: [{ key: "name", label: "Name", align: "left" }, { key: "appears", label: "Where they appear", align: "left" }],
      rows: [{ id: "p1", cells: { name: { kind: "text", text: "Rowan Alder" }, appears: { kind: "sources", items: [{ label: "Larch plan.docx", source: src }, { label: "Larch plan.docx", source: src }, { label: "Call", source: null }, { label: "Call", source: null }] } } }],
    };
    // drawn without a browser here: this checks all four are drawn; the key rule above is what stops the blank screen
    const { body } = render(DataTable, { props: { model, building: false } as never });
    expect(body).toContain("Rowan Alder");
    expect(body.split("Said on a call").length - 1).toBe(2);
  });
});

// ---------------------------------------------------------------------------------------------
// s2: the same rule for EVERY .svelte file under src/. Svelte raises `each_key_duplicate` only in
// the browser (the server render these tests use never does), so this is a static scan.
// A keyed each-block is allowed when its key is
//   - the loop position (or a string that contains it),
//   - an identifier the engine guarantees unique (`.id` `.key` `.sid` `.pid` `.uuid` `.rid` `.ri`
//     and the *_id of an event/change/proposal/import),
//   - an inline literal list (`[0, 1, 2]`), or
//   - listed in ALLOW below with the reason it is unique.
// Everything else (a label, name, title, text, value, doc_id, path, ...) must carry the position.
// ---------------------------------------------------------------------------------------------
const SRC = new URL("../src", import.meta.url).pathname;

function svelteFiles(d: string, out: string[] = []): string[] {
  for (const n of readdirSync(d)) {
    const p = join(d, n);
    if (statSync(p).isDirectory()) svelteFiles(p, out);
    else if (n.endsWith(".svelte")) out.push(p);
  }
  return out;
}

interface Each { file: string; line: number; list: string; pattern: string; key: string }

function keyedEaches(): Each[] {
  const found: Each[] = [];
  for (const f of svelteFiles(SRC)) {
    const t = readFileSync(f, "utf8");
    let i = 0;
    while ((i = t.indexOf("{#each ", i)) >= 0) {
      let depth = 0;
      let j = i;
      for (; j < t.length; j++) {
        if (t[j] === "{") depth++;
        else if (t[j] === "}" && --depth === 0) break;
      }
      const head = t.slice(i + 7, j).replace(/\s+/g, " ");
      const m = head.match(/^(.*?) as (.*)$/);
      const k = m && m[2].match(/^(.*?)\s*\((.*)\)\s*$/);
      if (m && k) found.push({ file: f.slice(SRC.length + 1), line: t.slice(0, i).split("\n").length, list: m[1].trim(), pattern: k[1].trim(), key: k[2].trim() });
      i = j;
    }
  }
  return found;
}

const UNIQUE_ID = /^[A-Za-z_$][\w$]*(\.[\w$]+)*\.(id|key|sid|pid|uuid|rid|ri|(?!doc_)[a-z]+_id)$/;

/** Verified-unique keys. `list` is matched as a prefix of the loop's list expression. */
const ALLOW: { file: string; list: string; why: string }[] = [
  { file: "components/CallSummary.svelte", list: "FIGURE_COLUMNS", why: "constant list in the same file" },
  { file: "components/ContextPack.svelte", list: "BUDGETS", why: "constant list in the same file" },
  { file: "components/GraphHud.svelte", list: "WORLD_ORDER", why: "constant list of world ids" },
  { file: "components/WorldPicker.svelte", list: "WORLD_ORDER", why: "constant list of world ids" },
  { file: "components/SchemaSheet.svelte", list: "IMPACT", why: "constant list in the same file" },
  { file: "components/Shortcuts.svelte", list: "GROUPS", why: "constant list of shortcut groups" },
  { file: "components/Shortcuts.svelte", list: "keys", why: "the key caps of one constant shortcut" },
  { file: "components/tutorial/Tutorial.svelte", list: "STEPS", why: "constant list; `n` is the step number" },
  { file: "components/overview/TextEditor.svelte", list: "KINDS", why: "constant list in the same file" },
  { file: "components/overview/ChangePage.svelte", list: "CHANGE_EXAMPLES", why: "constant list in the same file" },
  { file: "components/overview/PersonDetail.svelte", list: "SENTIMENTS", why: "constant list in the same file" },
  { file: "screens/Schema.svelte", list: "PROP_TYPES", why: "constant list in the same file" },
  { file: "components/TableViewer.svelte", list: "showCols", why: "`i` is the column position" },
  { file: "screens/Briefing.svelte", list: "s.lines", why: "keyOf is the engine's line id" },
  { file: "components/SourceAuthorityPanel.svelte", list: "order", why: "a permutation of the source-kind names, one each" },
  { file: "components/Dossier.svelte", list: "propList", why: "entries of an object: keys unique" },
  { file: "components/Dossier.svelte", list: "extraList", why: "entries of an object: keys unique" },
  { file: "components/Dossier.svelte", list: "Object.entries(", why: "entries of an object: keys unique" },
  { file: "components/Dossier.svelte", list: "groups", why: "grp.rel + grp.dir is the group key the dossier builds the groups by" },
  { file: "screens/Settings.svelte", list: "Object.entries(", why: "entries of an object: keys unique" },
  { file: "screens/Conflicts.svelte", list: "L.companies", why: "one row per entity id (conflicts/issues.py setdefault)" },
  { file: "screens/Conflicts.svelte", list: "iss.values", why: "the engine groups the values by value (conflicts/questions.py)" },
  { file: "screens/Projects.svelte", list: "sel.links", why: "sorted sets of project names (projectmap.py)" },
  { file: "screens/Projects.svelte", list: "sel.reads", why: "sorted sets of project names (projectmap.py)" },
  { file: "screens/Projects.svelte", list: "sel.read_by", why: "sorted sets of project names (projectmap.py)" },
  { file: "screens/Library.svelte", list: "g.tables", why: "a table's sql_name is unique in a project" },
  { file: "screens/Library.svelte", list: "tablesStore.forDoc", why: "a table's sql_name is unique in a project" },
  { file: "screens/Library.svelte", list: "rows", why: "doc_id is the register key; load and loadMoreDocs de-duplicate by it, so a row keeps its identity" },
  { file: "components/PlaceTabs.svelte", list: "place.tabs", why: "a place lists each screen once (constant config)" },
  { file: "components/ContextPack.svelte", list: "pack.sources", why: "the engine numbers the sources 1..n, one each" },
  { file: "screens/Findings.svelte", list: "groups", why: "groupItems makes one group per finding kind" },
  { file: "components/overview/AnalysisBlock.svelte", list: "groups", why: "a constant list of kinds built in the file" },
  { file: "screens/Calls.svelte", list: "shown", why: "transcript turns: `first` is the unique first line number" },
  { file: "screens/Calls.svelte", list: "t.lines", why: "transcript lines: `n` is the unique line number" },
  { file: "screens/Graph.svelte", list: "graph.typeCounts", why: "one count per entity type" },
  // Project names: one folder per project, so a name is unique across the project list.
  { file: "components/TopBar.svelte", list: "memory.memories", why: "project names are unique (one folder each)" },
  { file: "components/RecordPanel.svelte", list: "memory.memories", why: "project names are unique (one folder each)" },
  { file: "screens/Settings.svelte", list: "memory.memories", why: "project names are unique (one folder each)" },
  { file: "components/SystemPanels.svelte", list: "others", why: "project names are unique (one folder each)" },
  { file: "components/NewProjectForm.svelte", list: "others", why: "project names are unique (one folder each)" },
  { file: "components/ProjectPanel.svelte", list: "pc.others", why: "project names are unique (one folder each)" },
  { file: "components/ProjectPicker.svelte", list: "offered", why: "project names, de-duplicated by the picker" },
  { file: "screens/Calls.svelte", list: "projects", why: "project names are unique (one folder each)" },
  { file: "screens/Projects.svelte", list: "shown", why: "project names are unique (one folder each)" },
  { file: "screens/Projects.svelte", list: "all.filter", why: "project names are unique (one folder each)" },
  { file: "screens/Projects.svelte", list: "linkable(", why: "project names are unique (one folder each)" },
  { file: "screens/Projects.svelte", list: "kindOptions(", why: "kinds are a de-duplicated list (kindOptions)" },
  { file: "screens/Projects.svelte", list: "inUse", why: "kinds in use: a set" },
  { file: "screens/Projects.svelte", list: "mine", why: "kinds the person added: a set" },
];

function allowed(e: Each): boolean {
  const idx = e.pattern.match(/,\s*([\w$]+)$/)?.[1]; // the loop position, when the block names it
  if (idx && new RegExp(`(^|[^\\w$.])${idx.replace("$", "\\$")}($|[^\\w$])`).test(e.key)) return true;
  if (UNIQUE_ID.test(e.key)) return true;
  if (e.list.startsWith("[") && !e.list.includes("(") && !e.list.includes("...")) return true; // inline literal list
  return ALLOW.some((a) => a.file === e.file && e.list.startsWith(a.list));
}

describe("s2 loop keys, whole app", () => {
  it("no keyed each-block in any .svelte file keys on a bare data field", () => {
    const bad = keyedEaches().filter((e) => !allowed(e)).map((e) => `${e.file}:${e.line}  {#each ${e.list} as ${e.pattern} (${e.key})}`);
    expect(bad).toEqual([]);
  });

  it("the scan sees the blocks it is meant to (guards against the regex going blind)", () => {
    const all = keyedEaches();
    expect(all.length).toBeGreaterThan(300);
    expect(all.some((e) => e.file === "screens/Ask.svelte")).toBe(true);
    expect(all.some((e) => e.file === "components/overview/FactPop.svelte")).toBe(true);
  });

  it("every ALLOW entry still matches a block (no dead entries)", () => {
    const all = keyedEaches();
    const dead = ALLOW.filter((a) => !all.some((e) => e.file === a.file && e.list.startsWith(a.list)));
    expect(dead.map((a) => `${a.file} ${a.list}`)).toEqual([]);
  });
});

describe("s2 round 2: rows with a unique id keep their identity", () => {
  const find = (file: string, list: string) => keyedEaches().filter((e) => e.file === file && e.list.startsWith(list));

  it("the Documents list key is the document id alone", () => {
    const rows = find("screens/Library.svelte", "rows");
    expect(rows.length).toBe(1);
    expect(rows[0].key).toBe("d.doc_id");
  });

  it("the Overview new-since strip keys a line by its engine id alone", () => {
    const rows = find("components/overview/NewSince.svelte", "[...arrived");
    expect(rows.map((e) => e.key)).toEqual(["l.line.id"]);
  });

  it("the unique-id pattern takes nested ids and _id fields, but not a bare doc_id", () => {
    expect(UNIQUE_ID.test("l.line.id")).toBe(true);
    expect(UNIQUE_ID.test("g.entity_id")).toBe(true);
    expect(UNIQUE_ID.test("d.s.id")).toBe(true);
    expect(UNIQUE_ID.test("d.doc_id")).toBe(false);
    expect(UNIQUE_ID.test("l.label")).toBe(false);
  });
});
