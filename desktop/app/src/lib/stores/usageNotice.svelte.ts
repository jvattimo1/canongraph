// The first-launch notice for the anonymous "app opened" count. One source of truth: the shell
// (desktop/src-tauri/src/usage.rs) holds the switch and the "notice closed" flag; this store only
// mirrors them. Shown once: only in a build with a real key, only until "Got it".
import { errorMessage } from "../errors";
import { usage } from "../usageCount";

class UsageNotice {
  loaded = $state(false);
  enabled = $state(true);
  configured = $state(false);
  seen = $state(true);
  /** the shell did not answer: whether this build has a key is not known */
  unknown = $state(false);
  busy = $state(false);
  failure = $state<string | null>(null);

  get visible(): boolean {
    return this.loaded && this.configured && !this.seen;
  }

  async load(): Promise<void> {
    try {
      const s = await usage.status();
      this.enabled = s.enabled;
      this.configured = s.configured;
      this.seen = s.notice_seen;
      this.unknown = false;
    } catch {
      this.configured = false; // cannot ask the shell (browser, old shell): no notice
      this.unknown = true; // and no claim about what this build sends
    }
    this.loaded = true;
  }

  async setEnabled(on: boolean): Promise<void> {
    this.busy = true;
    this.failure = null;
    try {
      this.enabled = (await usage.set(on)).enabled;
    } catch (e) {
      this.failure = errorMessage(e);
    } finally {
      this.busy = false;
    }
  }

  async dismiss(): Promise<void> {
    this.busy = true;
    this.failure = null;
    try {
      const s = await usage.noticeDone();
      this.enabled = s.enabled;
      this.seen = true;
    } catch (e) {
      // stays open with the shell's plain sentence: nothing is sent until it is closed for real
      this.failure = errorMessage(e);
    } finally {
      this.busy = false;
    }
  }
}

export const usageNotice = new UsageNotice();
export { UsageNotice };
