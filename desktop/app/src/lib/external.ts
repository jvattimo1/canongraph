// cg212 — a web address opens in the person's own browser, through the shell's narrow
// `cg_open_external` command (https only, no credentials, at most 2,000 characters; the shell
// refuses anything else with a reason). The page never navigates itself: a click on a link is
// stopped and handed over.
import { errorMessage } from "./errors";
import { transport } from "./transport";

export const openExternalApi = {
  open: (url: string) => transport().invoke<void>("cg_open_external", { url }),
};

/** Open `url`; the answer is null when it opened, or the reason it did not (to show the person). */
export async function openExternal(url: string, api: Pick<typeof openExternalApi, "open"> = openExternalApi): Promise<string | null> {
  try {
    await api.open(url);
    return null;
  } catch (e) {
    return errorMessage(e);
  }
}
