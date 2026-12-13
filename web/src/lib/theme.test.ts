import { describe, expect, it } from "vitest";

import { parseTheme, THEME_COLOR, THEME_INFO, THEME_LABEL, themeCookie, themeMatches, THEMES } from "./theme";

describe("parseTheme", () => {
  it.each([
    ["studio-dusk", "studio-dusk"],
    ["terminal", "terminal"],
    ["paper-lantern", "paper-lantern"],
    ["paper-lantern ", "terminal"],
    ["deep-sea", "deep-sea"],
    ["deep_sea", "terminal"],
    ["neon-grid", "neon-grid"],
    ["moss-shrine", "moss-shrine"],
    ["arctic", "arctic"],
    ["ARCTIC", "terminal"],
    ["ember-forge", "ember-forge"],
    [undefined, "terminal"],
    [null, "terminal"],
    ["", "terminal"],
    ["Terminal", "terminal"],
    ["solarized", "terminal"],
    ['studio-dusk"><script>', "terminal"],
  ])("%s → %s", (input, out) => expect(parseTheme(input)).toBe(out));

  it.each(THEMES.map((t) => [t]))("accepts its own id %s", (t) => expect(parseTheme(t)).toBe(t));

  it("writes a site-wide, year-long, lax cookie", () => {
    expect(themeCookie("studio-dusk")).toBe("orqen-theme=studio-dusk; Path=/; Max-Age=31536000; SameSite=Lax");
  });
});

describe("theme metadata", () => {
  it.each(THEMES.map((t) => [t]))("%s has a label, colour, description and swatch", (t) => {
    expect(THEME_LABEL[t]).toBeTruthy();
    expect(THEME_COLOR[t]).toMatch(/^#[0-9a-f]{6}$/);
    expect(THEME_INFO[t].description.length).toBeGreaterThan(10);
    expect(THEME_INFO[t].swatch[0]).toBe(THEME_COLOR[t]);
  });
});

describe("themeMatches", () => {
  it("matches name, description, scheme and tags, case-insensitively", () => {
    expect(themeMatches("studio-dusk", "DUSK")).toBe(true);
    expect(themeMatches("studio-dusk", "sakura")).toBe(true);
    expect(themeMatches("studio-dusk", "dark")).toBe(true);
    expect(themeMatches("studio-dusk", "anime")).toBe(true);
    expect(themeMatches("terminal", "anime")).toBe(false);
  });

  it("needs every word to match, and an empty query matches everything", () => {
    expect(themeMatches("studio-dusk", "dark pink")).toBe(true);
    expect(themeMatches("studio-dusk", "dark blue")).toBe(false);
    expect(THEMES.every((t) => themeMatches(t, "  "))).toBe(true);
  });
});
