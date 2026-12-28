// The door out of the webview. Two implementations behind one interface:
//
//   * tauri — `window.__TAURI__.core.invoke`. The webview never sees the auth token: it names a
//     path and the Rust `cg_call` command attaches the credential and validates the NORMALIZED URL.
//   * mock  — JSON fixtures (src/mocks/), selected automatically when `window.__TAURI__` is absent,
//     so every screen runs and screenshots in a plain browser via `npm run dev`.

export interface Transport {
  readonly kind: "tauri" | "mock";
  invoke<T = unknown>(command: string, args?: Record<string, unknown>): Promise<T>;
  /** Subscribe to a Rust-emitted event (engine-status). */
  listen(event: string, cb: (payload: unknown) => void): void;
  /** OS drag-and-drop: Tauri hands the webview real filesystem PATHS, never file bytes. */
  onDragDrop(cb: (payload: unknown) => void): void;
}

interface TauriGlobal {
  core: { invoke: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> };
  event?: { listen: (ev: string, cb: (e: { payload: unknown }) => void) => Promise<unknown> };
  webview?: {
    getCurrentWebview: () => { onDragDropEvent: (cb: (e: { payload: unknown }) => void) => Promise<unknown> };
  };
}

declare global {
  interface Window {
    __TAURI__?: TauriGlobal;
  }
}

export function hasTauri(): boolean {
  return typeof window !== "undefined" && !!window.__TAURI__?.core?.invoke;
}

export function tauriTransport(T: TauriGlobal): Transport {
  return {
    kind: "tauri",
    invoke: <T2>(command: string, args?: Record<string, unknown>) =>
      T.core.invoke(command, args) as Promise<T2>,
    listen(event, cb) {
      if (!T.event?.listen) return;
      void T.event.listen(event, (e) => cb(e?.payload));
    },
    onDragDrop(cb) {
      try {
        const wv = T.webview?.getCurrentWebview?.();
        if (wv && typeof wv.onDragDropEvent === "function") {
          // Wired ONCE for the life of the window (the capability grants `listen` and nothing
          // else — see src-tauri/capabilities/main.toml — so the unlisten closure is discarded).
          void wv.onDragDropEvent((e) => cb(e?.payload)).catch((err) =>
            console.error("drag-drop subscription refused", err),
          );
        }
      } catch (err) {
        console.error("drag-drop unavailable", err);
      }
    },
  };
}

let current: Transport | null = null;
let pending: Promise<Transport> | null = null;

export async function initTransport(): Promise<Transport> {
  if (current) return current;
  // Memoized: the shell and App both call this at mount, and two
  // concurrent first calls must not build two mock transports with separate listeners.
  if (!pending) {
    pending = (async () => {
      if (hasTauri()) {
        current = tauriTransport(window.__TAURI__!);
      } else {
        const { mockTransport } = await import("../mocks/transport");
        current = mockTransport();
      }
      return current;
    })();
  }
  await pending;
  return current!;
}

export function setTransport(t: Transport): void {
  current = t;
}

export function transport(): Transport {
  if (!current) throw new Error("transport used before initTransport()");
  return current;
}
