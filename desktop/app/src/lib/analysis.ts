// G1 carve-out: a document can be marked "our analysis" (the advisor's own work, not management's).
// Its figures are kept beside management's and never overwrite them; where they differ the
// Conflicts screen shows "Our view vs management", side by side. It is a document type the engine
// already carries (`advisor_analysis`), set through the document-type route.
import { call } from "./api";
import type { DocumentRow } from "./types";

export const OUR_ANALYSIS = "advisor_analysis";

const enc = encodeURIComponent;

/** PURE. Is this document marked as our own analysis? */
export function isOurAnalysis(d: Pick<DocumentRow, "doc_type"> | null | undefined): boolean {
  return d?.doc_type?.type === OUR_ANALYSIS;
}

export const analysisApi = {
  /** Mark the document as our analysis, or (`on` false) hand it back to its automatic type. */
  set: (docId: string, on: boolean) =>
    call<{ doc_id: string; doc_type: DocumentRow["doc_type"] }>(
      `/api/v1/documents/${enc(docId)}/type`,
      on ? { type: OUR_ANALYSIS } : { revert: true },
    ),
};

export const OUR_ANALYSIS_HELP =
  "Independent analysis: figures in this document are kept next to management's, never over them. Where they differ you see both, labelled “Independent view vs management”.";
