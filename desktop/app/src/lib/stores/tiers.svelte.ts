// Track C state for Settings → AI: detected hardware, the tier choice, the experimental flag
// and the Colibri runtime. The catalog itself (tiers, recommendation) stays in modelsStore.list.
import { colibri, hardware, preferences, type ColibriStatus, type HardwareInfo } from "../tiers";
import type { TierId } from "../models";
import { errorMessage } from "../errors";
import { modelsStore } from "./models.svelte";

class TiersStore {
  hw = $state<HardwareInfo | null>(null);
  hwError = $state<string | null>(null);
  colibri = $state<ColibriStatus | null>(null);
  experimental = $state(false);
  busy = $state(false);
  error = $state<string | null>(null);

  async load() {
    await Promise.all([this.loadHardware(), this.loadColibri(), this.loadPrefs()]);
  }

  async loadHardware() {
    try {
      this.hw = await hardware.detect();
      this.hwError = null;
    } catch (e) {
      this.hwError = errorMessage(e);
    }
  }

  async loadColibri() {
    try {
      this.colibri = await colibri.status();
    } catch {
      this.colibri = null; // an older shell without the command: the section says so
    }
  }

  private async loadPrefs() {
    try {
      // A no-op write returns the persisted preferences.
      const p = await preferences.set({});
      this.experimental = p.experimental;
    } catch {
      /* older shell */
    }
  }

  /** `null` = follow the recommendation again. */
  async chooseTier(tier: TierId | null) {
    this.busy = true;
    this.error = null;
    try {
      await preferences.set({ tier: tier ?? "auto" });
      await modelsStore.loadList();
    } catch (e) {
      this.error = errorMessage(e);
    } finally {
      this.busy = false;
    }
  }

  async setExperimental(on: boolean) {
    this.error = null;
    try {
      this.experimental = (await preferences.set({ experimental: on })).experimental;
    } catch (e) {
      this.error = errorMessage(e);
    }
  }

  async installColibri() {
    this.busy = true;
    this.error = null;
    try {
      this.colibri = await colibri.install();
    } catch (e) {
      this.error = errorMessage(e);
    } finally {
      this.busy = false;
    }
  }
}

export const tiersStore = new TiersStore();
