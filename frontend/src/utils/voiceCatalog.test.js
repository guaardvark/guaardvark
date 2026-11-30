import { describe, it, expect } from "vitest";
import { catalogGroups, indexVoices, savedVoices, voiceStatus } from "./voiceCatalog";

const answer = {
  kokoro: {
    default: "af_heart",
    groups: [
      { label: "American Female", voices: [
        { id: "af_heart", label: "Heart (default)", installed: true },
        { id: "af_bella", label: "Bella", installed: false },
      ] },
      { label: "British Male", voices: [{ id: "bm_george", label: "George" }] },
      {
        label: "Japanese Male",
        language: "Japanese",
        language_installed: false,
        install: { id: "kokoro-japanese", name: "Kokoro Japanese" },
        voices: [{ id: "jm_kumo", label: "Kumo", installed: true, language_installed: false }],
      },
    ],
  },
};

describe("voiceCatalog", () => {
  const index = indexVoices(catalogGroups(answer));

  it("reads the groups of a /voices answer", () => {
    expect(catalogGroups(answer)).toHaveLength(3);
    expect(catalogGroups({ kokoro: { groups: [] } })).toBeNull();
    expect(catalogGroups(null)).toBeNull();
    expect(index.get("af_bella")).toMatchObject({ label: "Bella", group: "American Female" });
  });

  it("treats nothing set and the literal default as the automatic voice", () => {
    expect(voiceStatus("", index).state).toBe("default");
    expect(voiceStatus(null, index).state).toBe("default");
    expect(voiceStatus("default", index).state).toBe("default");
  });

  it("says whether a catalog voice is installed", () => {
    expect(voiceStatus("af_heart", index).state).toBe("installed");
    expect(voiceStatus("af_bella", index).state).toBe("not_installed");
    // An older plugin sends no flag; nothing is claimed missing.
    expect(voiceStatus("bm_george", index).state).toBe("installed");
  });

  it("says when a voice's language has to be installed first, and which row installs it", () => {
    const status = voiceStatus("jm_kumo", index);
    expect(status.state).toBe("language_not_installed");
    expect(status.voice).toMatchObject({
      language: "Japanese",
      install: { id: "kokoro-japanese", name: "Kokoro Japanese" },
    });
  });

  it("marks an id the catalog does not list as invalid, exactly as renders do", () => {
    expect(voiceStatus("af_bellla", index)).toEqual({ state: "invalid", id: "af_bellla" });
    expect(voiceStatus("AF_HEART", index).state).toBe("invalid");
    expect(voiceStatus(" af_heart ", index).state).toBe("installed");
  });

  it("reads the saved voices of a /voices answer", () => {
    const saved = [{ id: "clone:anna.wav", label: "Anna", clip: "anna.wav" }];
    expect(savedVoices({ ...answer, saved })).toEqual(saved);
    expect(savedVoices(answer)).toEqual([]);
    expect(savedVoices({ saved: [{ id: "af_heart", label: "not a saved id" }] })).toEqual([]);
  });

  it("knows a saved voice, and says when one is no longer saved", () => {
    const withSaved = indexVoices(catalogGroups(answer), [{ id: "clone:anna.wav", label: "Anna", clip: "anna.wav" }]);
    expect(voiceStatus("clone:anna.wav", withSaved)).toMatchObject({ state: "saved", voice: { label: "Anna", saved: true } });
    expect(voiceStatus("clone:deleted.wav", withSaved)).toEqual({ state: "saved_gone", id: "clone:deleted.wav" });
    expect(voiceStatus("clone:anna.wav", index).state).toBe("saved_gone");
    // The built-in voices are still read the same way beside them.
    expect(voiceStatus("af_heart", withSaved).state).toBe("installed");
    expect(voiceStatus("clone:anna.wav", null).state).toBe("unknown");
  });

  it("claims nothing when the catalog could not be loaded", () => {
    expect(voiceStatus("af_bellla", null)).toEqual({ state: "unknown", id: "af_bellla" });
  });
});
