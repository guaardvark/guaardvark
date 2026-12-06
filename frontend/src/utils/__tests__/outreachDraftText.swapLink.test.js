import { describe, expect, it } from "vitest";
import { linkedItem, swapLink } from "../outreachDraftText";

describe("swapLink", () => {
  const repo = "https://github.com/example/app";
  const video = "https://www.youtube.com/watch?v=abcdefghijk";

  it("replaces the link however it was written", () => {
    expect(swapLink("Try it.\n\ngithub.com/example/app", repo, video)).toBe("Try it.\n\nyoutube.com/watch?v=abcdefghijk");
    expect(swapLink("See https://github.com/example/app?utm_source=reddit for more.", repo, video)).toBe(
      "See youtube.com/watch?v=abcdefghijk for more.",
    );
  });

  it("adds the link when the text has none", () => {
    expect(swapLink("Plain words.", null, repo)).toBe("Plain words.\n\ngithub.com/example/app");
    expect(swapLink("Plain words.", video, repo)).toBe("Plain words.\n\ngithub.com/example/app");
  });

  it("does not add a link the text already has", () => {
    expect(swapLink("Try it.\n\ngithub.com/example/app", null, repo)).toBe("Try it.\n\ngithub.com/example/app");
  });

  it("finds the bin item whose link is written last", () => {
    const items = [{ id: "site", url: "https://example.com" }, { id: "repo", url: repo }];
    expect(linkedItem("See example.com\ngithub.com/example/app", items).id).toBe("repo");
    expect(linkedItem("No links here.", items)).toBe(null);
  });

  it("takes the link out when there is no new one", () => {
    expect(swapLink("Try it.\n\ngithub.com/example/app", repo, null)).toBe("Try it.");
    expect(swapLink("Plain words.", repo, null)).toBe("Plain words.");
  });
});
