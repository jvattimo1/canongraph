// Settings → About: version/build, the licence (MIT), the privacy statement and the third-party notices.
//
// The legal texts live in legal/ at the repo root (the single source; scripts/licenses/notices.py
// generates THIRD_PARTY_NOTICES.txt, which desktop/build.sh also copies into
// Contents/Resources/). They are imported `?raw` LAZILY, so ~2 MB of licence text becomes its own
// chunk that loads only when someone opens Acknowledgements. The Vite DEV server refuses files
// outside desktop/app (server.fs.allow), so in `npm run dev` the loaders reject and the panel says
// so — the production build (and the app) embed them.

import pkg from "../../package.json";

/** Credit NVIDIA's licence (CC BY 4.0) asks for, plus the other call-transcription components.
 *  The same text is installed beside the models (canongraph/calls/sttmodels.py ATTRIBUTION). */
export const CALL_TRANSCRIPTION_CREDIT =
  "Call transcription (when you turn it on) uses NVIDIA Parakeet TDT 0.6B v3 (CC-BY-4.0, huggingface.co/nvidia/parakeet-tdt-0.6b-v3), run through the sherpa-onnx runtime (Apache-2.0). Speaker separation uses pyannote segmentation-3.0 (MIT, \u00a9 CNRS), the 3D-Speaker ERes2Net voice model (Apache-2.0) and Silero VAD (MIT).";

export type AboutDoc = "license" | "privacy" | "notices";

export const APP_VERSION: string = pkg.version;

/** The build id stamped by the release build (VITE_CG_BUILD, e.g. a git sha); "dev" otherwise. */
export const APP_BUILD: string = (import.meta.env?.VITE_CG_BUILD as string | undefined) || "dev";

const LOADERS: Record<AboutDoc, () => Promise<{ default: string }>> = {
  license: () => import("../../../../LICENSE?raw"),
  privacy: () => import("../../../../legal/PRIVACY.md?raw"),
  notices: () => import("../../../../legal/THIRD_PARTY_NOTICES.txt?raw"),
};

export async function loadDoc(doc: AboutDoc): Promise<string> {
  return (await LOADERS[doc]()).default;
}

export interface NoticesSummary {
  fingerprint: string | null;
  bundled: number | null;
  downloaded: number | null;
}

/** PURE. Reads the counts and the inventory fingerprint from the generated notices header. */
export function summarizeNotices(text: string): NoticesSummary {
  const fp = /Inventory fingerprint: sha256:([0-9a-f]{64})/.exec(text);
  const b = /Components included in the app \((\d+)\)/.exec(text);
  const d = /Components the app downloads only when you ask \((\d+)\)/.exec(text);
  return {
    fingerprint: fp ? fp[1] : null,
    bundled: b ? Number(b[1]) : null,
    downloaded: d ? Number(d[1]) : null,
  };
}

/** PURE. Case-insensitive search over the notices: the line numbers of the first `limit` matches. */
export function findLines(text: string, query: string, limit = 200): number[] {
  const q = query.trim().toLowerCase();
  if (!q) return [];
  const out: number[] = [];
  const lines = text.split("\n");
  for (let i = 0; i < lines.length && out.length < limit; i++) {
    if (lines[i].toLowerCase().includes(q)) out.push(i);
  }
  return out;
}

/** The updater hook. The updater engineer replaces this (or passes `checkForUpdates` to the panel);
 *  until then the button explains that this build has no updater. Resolves to a sentence to show. */
export type UpdateCheck = () => Promise<string>;
export const noUpdater: UpdateCheck = async () =>
  "Automatic updates are not available in this build. Download the latest version from github.com/jvattimo1/canongraph/releases.";

/** The sentence About shows for an updater answer (pure; unit-tested). */
export function updateSentence(st: { current: string; available: boolean; version: string | null }): string {
  return st.available && st.version
    ? `CanonGraph ${st.version} is available (you have ${st.current}).`
    : `You're up to date — CanonGraph ${st.current} is the latest version.`;
}
