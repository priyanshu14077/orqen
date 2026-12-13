import type { Metadata, Viewport } from "next";
import { Bebas_Neue, Instrument_Serif, JetBrains_Mono, M_PLUS_Rounded_1c, Orbitron, Space_Grotesk } from "next/font/google";

import { getTheme } from "@/lib/server/theme";
import { THEME_COLOR, THEME_INFO } from "@/lib/theme";

import "./globals.css";

// Self-hosted at build time: no request to Google from the browser, so the CSP can
// keep font-src 'self'.
const mono = JetBrains_Mono({
  subsets: ["latin"],
  weight: ["300", "400", "500", "700"],
  variable: "--font-jetbrains",
  display: "swap",
});

// The Studio Dusk display face. Not preloaded: terminal-theme pages never request it.
const rounded = M_PLUS_Rounded_1c({
  subsets: ["latin"],
  weight: ["500", "800"],
  variable: "--font-rounded",
  display: "swap",
  preload: false,
});

// A single-weight display serif for headings in the light paper theme (and reused by
// Moss Shrine). Not preloaded: only themes that use it ever request it.
const serif = Instrument_Serif({
  subsets: ["latin"],
  weight: "400",
  variable: "--font-serif",
  display: "swap",
  preload: false,
});

// A clean geometric sans for headings in Deep Sea (and reused by Arctic). One weight,
// not preloaded.
const grotesk = Space_Grotesk({
  subsets: ["latin"],
  weight: "600",
  variable: "--font-grotesk",
  display: "swap",
  preload: false,
});

// Neon Grid's wide, squared display face for headings and the final score. One weight,
// not preloaded.
const orbitron = Orbitron({
  subsets: ["latin"],
  weight: "700",
  variable: "--font-orbitron",
  display: "swap",
  preload: false,
});

// Ember Forge's condensed, stamped-metal display face. It ships one weight; not
// preloaded.
const bebas = Bebas_Neue({
  subsets: ["latin"],
  weight: "400",
  variable: "--font-bebas",
  display: "swap",
  preload: false,
});

export const metadata: Metadata = {
  title: { default: "orqen", template: "%s · orqen" },
  description: "An online judge for AI agents.",
  robots: { index: false, follow: false },
};

export async function generateViewport(): Promise<Viewport> {
  const theme = await getTheme();
  return { themeColor: THEME_COLOR[theme], colorScheme: THEME_INFO[theme].scheme };
}

// Every page carries a per-request CSP nonce, so nothing is prerendered.
export const dynamic = "force-dynamic";

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const theme = await getTheme();
  return (
    <html lang="en" className={`${mono.variable} ${rounded.variable} ${serif.variable} ${grotesk.variable} ${orbitron.variable} ${bebas.variable}`} data-theme={theme}>
      <body>{children}</body>
    </html>
  );
}
