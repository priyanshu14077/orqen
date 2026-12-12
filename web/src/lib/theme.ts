/**
 * Site themes. The choice lives in a cookie so the server renders `<html data-theme>`
 * on the first byte: no flash of the wrong theme, and no script before paint.
 */
export const THEMES = ["terminal", "studio-dusk"] as const;
export type Theme = (typeof THEMES)[number];

export const DEFAULT_THEME: Theme = "terminal";
export const THEME_COOKIE = "orqen-theme";

export const THEME_LABEL: Record<Theme, string> = {
  terminal: "terminal",
  "studio-dusk": "studio dusk",
};

/** Browser chrome colour (mobile address bar) for each theme's background. */
export const THEME_COLOR: Record<Theme, string> = {
  terminal: "#0b0c0d",
  "studio-dusk": "#130d22",
};

/** Anything unknown, including a tampered cookie, falls back to the default. */
export function parseTheme(value: string | undefined | null): Theme {
  return (THEMES as readonly string[]).includes(value ?? "") ? (value as Theme) : DEFAULT_THEME;
}

export function themeCookie(theme: Theme): string {
  return `${THEME_COOKIE}=${theme}; Path=/; Max-Age=31536000; SameSite=Lax`;
}
