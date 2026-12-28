// cg375 — what the account page remembers while it is open: the person chosen in the tree, the organisations
// and managers folded away, the name filter and the bar of the sentiment chart chosen as a filter. One state for
// the screen; the blocks read it, so the chart can filter the tree and a stakeholder in the companies table can
// open a person in the People tab. Nothing here is saved or sent anywhere.

import { SENTIMENTS, type SentimentValue } from "../account";

export class AccountUi {
  /** the person whose detail is open (a row id of the tree), or null */
  selected = $state<string | null>(null);
  /** organisation ids and person ids folded away */
  collapsed = $state<string[]>([]);
  nameFilter = $state("");
  sentiment = $state<SentimentValue | null>(null);
  /** the companies table: words to find */
  companyFilter = $state("");
  /** the companies table: "working with" sort */
  workingSort = $state<"none" | "working" | "working-desc">("none");
  /** rows (opportunities, notes) opened past their clamp */
  opened = $state<string[]>([]);

  select(id: string | null) {
    this.selected = id;
  }
  /** Escape: the detail closes (the tree stays) */
  close() {
    this.selected = null;
  }
  toggleFold(id: string) {
    this.collapsed = this.collapsed.includes(id) ? this.collapsed.filter((x) => x !== id) : [...this.collapsed, id];
  }
  isFolded(id: string): boolean {
    return this.collapsed.includes(id);
  }
  /** a bar of the chart: choose it as the filter, and choose it again to clear it */
  toggleSentiment(v: string) {
    const s = (SENTIMENTS as readonly string[]).includes(v) ? (v as SentimentValue) : null;
    this.sentiment = s && this.sentiment !== s ? s : null;
  }
  toggleOpen(id: string) {
    this.opened = this.opened.includes(id) ? this.opened.filter((x) => x !== id) : [...this.opened, id];
  }
  /** the next sort of "working with": yes first, then the other way, then the engine's order */
  nextWorkingSort() {
    this.workingSort = this.workingSort === "none" ? "working" : this.workingSort === "working" ? "working-desc" : "none";
  }
  reset() {
    this.selected = null;
    this.collapsed = [];
    this.nameFilter = "";
    this.sentiment = null;
    this.workingSort = "none";
    this.companyFilter = "";
    this.opened = [];
  }
}

export const accountUi = new AccountUi();
