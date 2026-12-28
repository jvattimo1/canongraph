// s1c: the line above "Who is who" says how far the voices were told apart.
import { describe, expect, it } from "vitest";
import { render } from "svelte/server";
import SpeakerNote from "../src/components/SpeakerNote.svelte";

const html = (props: { diarized?: boolean; untilS?: number | null }) => render(SpeakerNote, { props }).body;

describe("speaker note", () => {
  it("says the first N minutes when separation stopped part-way", () => {
    expect(html({ diarized: false, untilS: 2400 })).toContain(
      "Speakers were told apart for the first 40 minutes only; the rest is shown as one speaker.");
  });
  it("keeps today's text when separation failed before any window", () => {
    expect(html({ diarized: false, untilS: null })).toContain("The voices could not be told apart, so everyone is one speaker.");
  });
  it("keeps today's text when separation worked", () => {
    expect(html({ diarized: true })).toContain("The voices are separated by sound");
  });
});
