// cg83 — "Possibly the same as …": a calm note on an entity when a document hints that another
// record may be the same thing. Nothing waits on it; the person can Merge or Keep apart.
import { call } from "./api";

export interface PossibleSameNote {
  proposal_id: string;
  entity_id: string;
  other_id: string;
  other: string;
  quote: string | null;
  document: string | null;
  doc_id: string | null;
  entity_type?: string | null;
  why?: string | null;
}

export interface PossibleSameResponse {
  entity_id?: string;
  notes?: PossibleSameNote[];
  count?: number;
  pairs?: PossibleSameNote[];
}

const enc = encodeURIComponent;

export function possibleSamePath(entityId: string): string {
  return `/api/v1/possible_same?entity_id=${enc(entityId)}`;
}

export const possibleSameApi = {
  forEntity: (entityId: string) => call<PossibleSameResponse>(possibleSamePath(entityId)),
};

/** PURE. The notes to show for an entity (the engine's list, defensively). */
export function notesOf(r: PossibleSameResponse | null | undefined): PossibleSameNote[] {
  return Array.isArray(r?.notes) ? r!.notes!.filter((n) => n && n.proposal_id && n.other) : [];
}
