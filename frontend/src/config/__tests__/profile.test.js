import { describe, it, expect } from "vitest";
import { DEFAULT_PROFILE, chatHasTools, chatSurfacesFor, commandOffered, filterNavGroups, homeCardsLeftOut, landingRouteFor, pageOffered } from "../profile";
import { getBuiltInCommands } from "../../utils/slashCommandRegistry";
import { FLOATING_CHAT_HIDDEN_ROUTES } from "../floatingChat";

const groups = [
  { label: "Main", items: [{ text: "Dashboard", path: "/" }, { text: "Chat", path: "/chat" }] },
  { label: "Management", items: [{ text: "Outreach", path: "/outreach" }] },
];

describe("profile", () => {
  it("workstation lists everything and lands on the dashboard", () => {
    expect(filterNavGroups(groups, DEFAULT_PROFILE.hidden_routes)).toBe(groups);
    expect(landingRouteFor(DEFAULT_PROFILE)).toBeNull();
    expect(chatSurfacesFor(DEFAULT_PROFILE)).toBe(FLOATING_CHAT_HIDDEN_ROUTES);
  });

  it("hides listed routes and drops groups left empty", () => {
    const out = filterNavGroups(groups, ["/outreach", "/chat"]);
    expect(out).toEqual([{ label: "Main", items: [{ text: "Dashboard", path: "/" }] }]);
  });

  it("does not mutate the brand's groups", () => {
    filterNavGroups(groups, ["/chat"]);
    expect(groups[0].items).toHaveLength(2);
  });

  it("a landing route of / means no redirect", () => {
    expect(landingRouteFor({ landing_route: "/" })).toBeNull();
    expect(landingRouteFor({ landing_route: "/images" })).toBe("/images");
    expect(landingRouteFor(undefined)).toBeNull();
  });

  it("a profile may name its own chat surfaces", () => {
    expect(chatSurfacesFor({ chat_surfaces: ["/chat", "/brain*"] })).toEqual(["/chat", "/brain*"]);
    expect(chatSurfacesFor({ chat_surfaces: null })).toBe(FLOATING_CHAT_HIDDEN_ROUTES);
  });
});

describe("a profile with its own tool list", () => {
  const chat = { chat_tools: ["web_search", "save_memory"], studio: false };
  const offered = (profile) => getBuiltInCommands().filter((c) => commandOffered(profile, c)).map((c) => c.name);

  it("offers only the commands its tools can run", () => {
    expect(offered(chat)).toEqual(expect.arrayContaining(["/websearch", "/model", "/plan", "/clear", "/help"]));
    for (const name of ["/imagine", "/video", "/voice", "/vision", "/agent"]) expect(offered(chat)).not.toContain(name);
  });

  it("leaves every command to a profile without one", () => {
    expect(offered(DEFAULT_PROFILE)).toHaveLength(getBuiltInCommands().length);
    expect(offered(undefined)).toHaveLength(getBuiltInCommands().length);
    expect(chatHasTools(undefined, ["generate_image"])).toBe(true);
  });
});

describe("Home cards", () => {
  const hidden_routes = ["/video", "/batch-images", "/self-improvement"];

  it("an install without the studio leaves out the cards of the pages it hides", () => {
    expect(homeCardsLeftOut({ studio: false, hidden_routes })).toEqual({ imggen: true, videogen: true, family: true, gpu: true });
  });

  it("a full install keeps every card, whatever its menu hides", () => {
    expect(homeCardsLeftOut({ studio: true, hidden_routes })).toEqual({});
    expect(homeCardsLeftOut(undefined)).toEqual({});
  });
});

describe("pageOffered", () => {
  it("leaves out hidden pages only without the studio", () => {
    const hidden = { hidden_routes: ["/image-edit"] };
    expect(pageOffered({ ...hidden, studio: false }, "/image-edit?image=a.png")).toBe(false);
    expect(pageOffered({ ...hidden, studio: false }, "/documents")).toBe(true);
    expect(pageOffered(hidden, "/image-edit")).toBe(true);
  });
});
