// cg380 — the keys of a menu: where the focus goes. PURE.

export interface MenuItem {
  label: string;
  run: () => void;
}

/** the item to focus after a key (null: the key is not the menu's); `i` is -1 when no item has the focus */
export function menuStep(key: string, i: number, n: number): number | null {
  if (n < 1) return null;
  if (key === "Home") return 0;
  if (key === "End") return n - 1;
  if (key === "ArrowDown") return (i + 1) % n;
  if (key === "ArrowUp") return i <= 0 ? n - 1 : i - 1;
  return null;
}
