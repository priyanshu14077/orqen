/**
 * Site themes. The choice lives in a cookie so the server renders `<html data-theme>`
 * on the first byte: no flash of the wrong theme, and no script before paint.
 */
export const THEMES = ["terminal", "studio-dusk", "paper-lantern", "deep-sea", "neon-grid", "moss-shrine", "arctic", "ember-forge"] as const;
export type Theme = (typeof THEMES)[number];

export const DEFAULT_THEME: Theme = "terminal";
export const THEME_COOKIE = "orqen-theme";

export const THEME_LABEL: Record<Theme, string> = {
  terminal: "terminal",
  "studio-dusk": "studio dusk",
  "paper-lantern": "paper lantern",
  "deep-sea": "deep sea",
  "neon-grid": "neon grid",
  "moss-shrine": "moss shrine",
  arctic: "arctic",
  "ember-forge": "ember forge",
};

/** Browser chrome colour (mobile address bar) for each theme's background. */
export const THEME_COLOR: Record<Theme, string> = {
  terminal: "#0b0c0d",
  "studio-dusk": "#130d22",
  "paper-lantern": "#f4ecdd",
  "deep-sea": "#040a13",
  "neon-grid": "#07041a",
  "moss-shrine": "#0a120d",
  arctic: "#edf3f8",
  "ember-forge": "#110c0a",
};

export type ThemeInfo = {
  /** One line for the picker. */
  description: string;
  scheme: "light" | "dark";
  /** Extra search words; the scheme is searchable too. */
  tags: readonly string[];
  /** Background, then two accents: the picker's preview. */
  swatch: readonly [string, string, string];
  /** What the theme loads beyond the base page, shown in the picker. */
  assets: readonly string[];
};

export const THEME_INFO: Record<Theme, ThemeInfo> = {
  terminal: {
    description: "Near-black and white, one blue accent. The reference design.",
    scheme: "dark",
    tags: ["mono", "minimal", "default"],
    swatch: ["#0b0c0d", "#eef0f2", "#5b8cff"],
    assets: ["no extra assets"],
  },
  "studio-dusk": {
    description: "Violet dusk sky, amber sun and sakura petals.",
    scheme: "dark",
    tags: ["anime", "sunset", "purple", "pink"],
    swatch: ["#130d22", "#ffa26b", "#ff7ab8"],
    assets: ["M PLUS Rounded 1c display font", "SVG sky backdrop"],
  },
  "paper-lantern": {
    description: "Warm rice paper, sumi ink and vermilion seals.",
    scheme: "light",
    tags: ["paper", "ink", "warm", "serif", "red", "calm"],
    swatch: ["#f4ecdd", "#1a140e", "#a3301a"],
    assets: ["Instrument Serif display font", "SVG lantern backdrop"],
  },
  "deep-sea": {
    description: "Trench-dark blues lit by bioluminescent cyan and teal.",
    scheme: "dark",
    tags: ["ocean", "blue", "cyan", "teal", "glow", "underwater"],
    swatch: ["#040a13", "#3ad7ee", "#2fe3bf"],
    assets: ["Space Grotesk display font", "SVG jellyfish backdrop"],
  },
  "neon-grid": {
    description: "Synthwave night: magenta and cyan over a rolling grid.",
    scheme: "dark",
    tags: ["neon", "synthwave", "retro", "magenta", "cyan", "80s"],
    swatch: ["#07041a", "#ff4fd8", "#34e7ff"],
    assets: ["Orbitron display font", "CSS grid and SVG ridge backdrop"],
  },
  "moss-shrine": {
    description: "Night cedar forest, moss and old gold, drifting fireflies.",
    scheme: "dark",
    tags: ["forest", "green", "gold", "nature", "serif", "calm"],
    swatch: ["#0a120d", "#a7d06b", "#e4c15e"],
    assets: ["Instrument Serif display font (shared)", "SVG forest backdrop"],
  },
  arctic: {
    description: "Icy blue-white surfaces, crisp slate text, glacier blue.",
    scheme: "light",
    tags: ["ice", "snow", "blue", "cool", "clean", "bright"],
    swatch: ["#edf3f8", "#0c1a28", "#155fa3"],
    assets: ["Space Grotesk display font (shared)", "SVG ice-peak backdrop"],
  },
  "ember-forge": {
    description: "Charcoal and soot, molten orange, sparks rising from the anvil.",
    scheme: "dark",
    tags: ["fire", "orange", "red", "warm", "industrial", "sparks"],
    swatch: ["#110c0a", "#ff8a3d", "#ff4f2e"],
    assets: ["Bebas Neue display font", "SVG anvil backdrop"],
  },
};

/** Case-insensitive match on name, description, scheme and tags; every word must hit. */
export function themeMatches(theme: Theme, query: string): boolean {
  const info = THEME_INFO[theme];
  const hay = [theme, THEME_LABEL[theme], info.description, info.scheme, ...info.tags].join(" ").toLowerCase();
  return query
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)
    .every((word) => hay.includes(word));
}

/** Anything unknown, including a tampered cookie, falls back to the default. */
export function parseTheme(value: string | undefined | null): Theme {
  return (THEMES as readonly string[]).includes(value ?? "") ? (value as Theme) : DEFAULT_THEME;
}

export function themeCookie(theme: Theme): string {
  return `${THEME_COOKIE}=${theme}; Path=/; Max-Age=31536000; SameSite=Lax`;
}
