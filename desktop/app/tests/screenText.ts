// cg153 — the words a person reads on screen, pulled out of a .svelte file's markup: text nodes,
// string literals inside `{…}` in text, and the `title`, `aria-label` and `placeholder`
// attributes. Script and style blocks, comments and control blocks (`{#if …}`) are skipped.
// Not a full Svelte parser: a small scanner that tracks quotes and braces, good enough to keep
// code (`onclick={() => …}`) out of the text and the text in.

export interface ScreenString {
  line: number;
  text: string;
  where: "text" | "title" | "aria-label" | "placeholder";
}

const SCREEN_ATTRS = new Set(["title", "aria-label", "placeholder"]);

/** Read a JS expression starting just after `{`; return the index after the matching `}`. */
function readExpr(src: string, i: number): { end: number; body: string } {
  let depth = 1;
  const start = i;
  while (i < src.length && depth > 0) {
    const c = src[i];
    if (c === '"' || c === "'" || c === "`") {
      i = skipString(src, i);
      continue;
    }
    if (c === "{") depth++;
    else if (c === "}") depth--;
    i++;
  }
  return { end: i, body: src.slice(start, i - 1) };
}

/** Index after the closing quote of the string literal starting at `i`. */
function skipString(src: string, i: number): number {
  const q = src[i];
  i++;
  while (i < src.length && src[i] !== q) {
    if (src[i] === "\\") i++;
    else if (q === "`" && src[i] === "$" && src[i + 1] === "{") {
      i = readExpr(src, i + 2).end;
      continue;
    }
    i++;
  }
  return i + 1;
}

/** The string literals in an expression (template literals without their `${…}` parts). */
export function literals(expr: string): string[] {
  const out: string[] = [];
  let i = 0;
  while (i < expr.length) {
    const c = expr[i];
    if (c === "/" && expr[i + 1] === "/") {
      while (i < expr.length && expr[i] !== "\n") i++;
      continue;
    }
    if (c === '"' || c === "'" || c === "`") {
      const end = skipString(expr, i);
      let s = expr.slice(i + 1, end - 1);
      if (c === "`") s = s.replace(/\$\{[\s\S]*?\}/g, " ");
      out.push(s);
      i = end;
      continue;
    }
    i++;
  }
  return out;
}

/** A quoted attribute value: the plain parts plus the literals inside its `{…}` parts. */
function attrText(v: string): string {
  let out = "";
  let i = 0;
  while (i < v.length) {
    if (v[i] === "{") {
      const e = readExpr(v, i + 1);
      out += " " + literals(e.body).join(" ") + " ";
      i = e.end;
    } else out += v[i++];
  }
  return out;
}

function lineAt(src: string, i: number): number {
  let n = 1;
  for (let k = 0; k < i && k < src.length; k++) if (src[k] === "\n") n++;
  return n;
}

export function screenText(src: string): ScreenString[] {
  const out: ScreenString[] = [];
  const push = (at: number, text: string, where: ScreenString["where"]) => {
    const t = text.replace(/\s+/g, " ").trim();
    if (t) out.push({ line: lineAt(src, at), text: t, where });
  };
  let i = 0;
  let textStart = 0;
  let text = "";
  const flush = () => {
    push(textStart, text, "text");
    text = "";
  };
  while (i < src.length) {
    const c = src[i];
    if (src.startsWith("<!--", i)) {
      flush();
      const e = src.indexOf("-->", i);
      i = e < 0 ? src.length : e + 3;
      textStart = i;
      continue;
    }
    if (c === "<" && /[A-Za-z/!]/.test(src[i + 1] ?? "")) {
      flush();
      // a tag: name, then attributes until the closing `>` (quotes and braces respected)
      const nameM = /^<\/?([A-Za-z][\w:.-]*)/.exec(src.slice(i));
      const name = nameM ? nameM[1].toLowerCase() : "";
      const closing = src[i + 1] === "/";
      i += nameM ? nameM[0].length : 1;
      while (i < src.length && src[i] !== ">") {
        if (/\s|\//.test(src[i])) {
          i++;
          continue;
        }
        if (src[i] === "{") {
          i = readExpr(src, i + 1).end; // {...spread} or {shorthand}
          continue;
        }
        const am = /^[^\s=>/]+/.exec(src.slice(i));
        if (!am) {
          i++;
          continue;
        }
        const attr = am[0].toLowerCase();
        const at = i;
        i += am[0].length;
        if (src[i] !== "=") continue;
        i++;
        let value = "";
        if (src[i] === '"' || src[i] === "'") {
          const q = src[i];
          let k = i + 1;
          while (k < src.length && src[k] !== q) {
            if (src[k] === "{") k = readExpr(src, k + 1).end;
            else k++;
          }
          value = attrText(src.slice(i + 1, k));
          i = k + 1;
        } else if (src[i] === "{") {
          const e = readExpr(src, i + 1);
          value = literals(e.body).join(" ");
          i = e.end;
        } else {
          const m = /^[^\s>]+/.exec(src.slice(i));
          value = m ? m[0] : "";
          i += value.length;
        }
        if (SCREEN_ATTRS.has(attr)) push(at, value, attr as ScreenString["where"]);
      }
      i++; // past ">"
      if (!closing && (name === "script" || name === "style")) {
        const e = src.indexOf(`</${name}>`, i);
        i = e < 0 ? src.length : e + name.length + 3;
      }
      textStart = i;
      continue;
    }
    if (c === "{") {
      const e = readExpr(src, i + 1);
      const body = e.body.trim();
      // control blocks and tags ({#if}, {:else}, {/each}, {@const}) carry no screen text
      if (!/^[#:/@]/.test(body)) text += " " + literals(body).join(" ") + " ";
      i = e.end;
      continue;
    }
    if (!text) textStart = i;
    text += c;
    i++;
  }
  flush();
  return out;
}
