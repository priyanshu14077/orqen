import { describe, expect, it } from "vitest";

import { parseTheme, themeCookie } from "./theme";

describe("parseTheme", () => {
  it.each([
    ["studio-dusk", "studio-dusk"],
    ["terminal", "terminal"],
    [undefined, "terminal"],
    ["", "terminal"],
    ['studio-dusk"><script>', "terminal"],
  ])("%s → %s", (input, out) => expect(parseTheme(input)).toBe(out));

  it("writes a site-wide, year-long, lax cookie", () => {
    expect(themeCookie("studio-dusk")).toBe("orqen-theme=studio-dusk; Path=/; Max-Age=31536000; SameSite=Lax");
  });
});
