import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

/** Parse `--name: #hex;` declarations from one CSS block. */
function tokens(css: string, selector: string): Record<string, string> {
  const start = css.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`no block ${selector}`);
  const body = css.slice(start, css.indexOf("\n}", start));
  const out: Record<string, string> = {};
  for (const m of body.matchAll(/(--[\w-]+):\s*(#[0-9a-fA-F]{6})\b/g)) out[m[1]] = m[2];
  return out;
}

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const read = (p: string) => readFileSync(fileURLToPath(new URL(p, import.meta.url)), "utf8");
const terminal = tokens(read("./tokens.css"), ":root");
const THEMES = {
  terminal,
  "studio-dusk": { ...terminal, ...tokens(read("./themes/studio-dusk.css"), '[data-theme="studio-dusk"]') },
};

// Every token used for readable text, on every surface it is drawn over.
const TEXT = [
  "--fg-bright", "--fg", "--fg-prose", "--fg-dim", "--fg-mute",
  "--verdict-pass", "--verdict-fail", "--verdict-limit", "--verdict-error",
  "--verdict-budget", "--verdict-system", "--accent",
];
const SURFACES = ["--bg", "--panel", "--panel-2", "--surface-raised", "--hover", "--input-bg"];

describe.each(Object.entries(THEMES))("the %s theme", (_name, t) => {
  it.each(TEXT.flatMap((fg) => SURFACES.map((bg) => [fg, bg])))("%s on %s is at least 4.5:1", (fg, bg) => {
    expect(t[fg], fg).toBeDefined();
    expect(t[bg], bg).toBeDefined();
    expect(contrast(t[fg], t[bg])).toBeGreaterThanOrEqual(4.5);
  });
});

describe("Studio Dusk", () => {
  it("keeps primary-button text readable on both ends of its gradient", () => {
    for (const end of ["#ffb26b", "#ff7ab8", "#ffc48a", "#ff94c6"]) {
      expect(contrast("#1d0f24", end)).toBeGreaterThanOrEqual(4.5);
    }
  });
});
