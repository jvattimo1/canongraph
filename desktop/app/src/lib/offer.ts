// The call offer window's two actions, kept apart from the component so they can be tested.
//
// The offer is its own page (main.ts mounts MeetingOffer, not App), so nothing else sets up its
// connection to the app: every call waits for `ready` (initTransport). And every call runs inside a
// promise chain, so an error thrown at once — no connection, a missing command — reaches `onError`
// and is shown in the window instead of being lost in a click handler.
import type { Meeting } from "./recorder";

export interface OfferApi {
  offer: () => Promise<Meeting | null>;
  offerAnswer: (record: boolean) => Promise<void>;
}

export function offerActions(
  ready: Promise<unknown>,
  api: OfferApi,
  onMeeting: (m: Meeting | null) => void,
  onError: (e: unknown) => void,
) {
  return {
    load: (): Promise<void> => ready.then(() => api.offer()).then(onMeeting).catch(onError),
    answer: (record: boolean): Promise<void> => ready.then(() => api.offerAnswer(record)).catch(onError),
  };
}
