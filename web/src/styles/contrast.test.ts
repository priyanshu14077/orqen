import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { DEFAULT_THEME, THEME_COLOR, THEME_INFO, THEMES, type Theme } from "@/lib/theme";

type Block = { vars: Record<string, string>; scheme?: string };

/** Parse `--name: value;` declarations and `color-scheme` from one CSS block. */
function block(css: string, selector: string): Block {
  const start = css.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`no block ${selector}`);
  const body = css.slice(start, css.indexOf("\n}", start)).replace(/\/\*[\s\S]*?\*\//g, "");
  const vars: Record<string, string> = {};
  for (const m of body.matchAll(/(--[\w-]+):\s*([^;]+);/g)) vars[m[1]] = m[2].trim();
  return { vars, scheme: body.match(/\bcolor-scheme:\s*(\w+)/)?.[1] };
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
const themeFile = (t: Theme) => `./themes/${t}.css`;
const base = block(read("./tokens.css"), ":root");

// Every token a theme must set itself, so nothing falls back to terminal colours.
const REQUIRED = [
  "--bg", "--panel", "--panel-2", "--surface-raised", "--hover", "--track", "--track-2", "--input-bg",
  "--line", "--line-faint", "--line-strong", "--input-line", "--sep",
  "--fg-bright", "--fg", "--fg-prose", "--fg-dim", "--fg-mute", "--fg-faint", "--selection",
  "--verdict-pass", "--verdict-fail", "--verdict-limit", "--verdict-error", "--verdict-budget", "--verdict-system",
  "--accent", "--accent-2",
  "--primary-bg", "--primary-line", "--primary-hover", "--primary-fg",
  "--font-display", "--glow",
];

// Every token used for readable text, on every surface it is drawn over.
const TEXT = [
  "--fg-bright", "--fg", "--fg-prose", "--fg-dim", "--fg-mute",
  "--verdict-pass", "--verdict-fail", "--verdict-limit", "--verdict-error",
  "--verdict-budget", "--verdict-system", "--accent",
];
const SURFACES = ["--bg", "--panel", "--panel-2", "--surface-raised", "--hover", "--input-bg"];

function load(theme: Theme): Block {
  if (theme === DEFAULT_THEME) return base;
  const own = block(read(themeFile(theme)), `[data-theme="${theme}"]`);
  return { vars: { ...base.vars, ...own.vars }, scheme: own.scheme };
}

/** Follow `var(--x)` references, then return every hex colour in the value. */
function colours(vars: Record<string, string>, name: string): string[] {
  let value = vars[name] ?? "";
  for (let ref = value.match(/^var\((--[\w-]+)\)$/); ref; ref = value.match(/^var\((--[\w-]+)\)$/)) {
    value = vars[ref[1]] ?? "";
  }
  return value.match(/#[0-9a-fA-F]{6}\b/g) ?? [];
}

const hex = (vars: Record<string, string>, name: string) => {
  const [c] = colours(vars, name);
  if (!c) throw new Error(`${name} has no hex colour`);
  return c;
};

describe.each(THEMES.map((t) => [t]))("the %s theme", (theme) => {
  if (theme !== DEFAULT_THEME) {
    it("has a theme file that sets every required token and its color-scheme", () => {
      expect(existsSync(fileURLToPath(new URL(themeFile(theme), import.meta.url))), themeFile(theme)).toBe(true);
      const own = block(read(themeFile(theme)), `[data-theme="${theme}"]`);
      expect(REQUIRED.filter((name) => !(name in own.vars))).toEqual([]);
      expect(own.scheme).toBe(THEME_INFO[theme].scheme);
    });

    it("is imported by globals.css", () => {
      expect(read("../app/globals.css")).toContain(`@import "../styles/themes/${theme}.css";`);
    });
  }

  const { vars } = load(theme);

  it("paints the browser chrome (theme-color) in its own --bg", () => {
    expect(hex(vars, "--bg").toLowerCase()).toBe(THEME_COLOR[theme]);
  });

  it.each(TEXT.flatMap((fg) => SURFACES.map((bg) => [fg, bg])))("%s on %s is at least 4.5:1", (fg, bg) => {
    expect(contrast(hex(vars, fg), hex(vars, bg))).toBeGreaterThanOrEqual(4.5);
  });

  it("keeps primary-button text readable on every colour of its fill and hover", () => {
    const fg = hex(vars, "--primary-fg");
    const fills = [...colours(vars, "--primary-bg"), ...colours(vars, "--primary-hover")];
    expect(fills.length).toBeGreaterThan(0);
    for (const fill of fills) expect(contrast(fg, fill), `${fg} on ${fill}`).toBeGreaterThanOrEqual(4.5);
  });
});
