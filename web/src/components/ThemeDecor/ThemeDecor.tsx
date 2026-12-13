"use client";

import { useSyncExternalStore, type ComponentType } from "react";

import { parseTheme, type Theme } from "@/lib/theme";

import { Arctic } from "./decors/Arctic";
import { DeepSea } from "./decors/DeepSea";
import { EmberForge } from "./decors/EmberForge";
import { MossShrine } from "./decors/MossShrine";
import { NeonGrid } from "./decors/NeonGrid";
import { PaperLantern } from "./decors/PaperLantern";
import { StudioDusk } from "./decors/StudioDusk";
import styles from "./ThemeDecor.module.css";

/** Each theme's backdrop. A theme without one (terminal) draws nothing. */
const DECOR: Partial<Record<Theme, ComponentType>> = {
  "studio-dusk": StudioDusk,
  "paper-lantern": PaperLantern,
  "deep-sea": DeepSea,
  "neon-grid": NeonGrid,
  "moss-shrine": MossShrine,
  arctic: Arctic,
  "ember-forge": EmberForge,
};

function subscribe(onChange: () => void) {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  return () => observer.disconnect();
}

const current = () => parseTheme(document.documentElement.dataset.theme);

/**
 * The active theme's backdrop, and only that one. It follows `<html data-theme>`, so a
 * picker preview or a switch swaps the art without a reload. Decorative only: hidden
 * from assistive tech and never takes pointer events.
 */
export function ThemeDecor({ initial }: { initial: Theme }) {
  const theme = useSyncExternalStore(subscribe, current, () => initial);
  const Decor = DECOR[theme];
  if (!Decor) return null;
  return (
    <div className={styles.decor} data-decor={theme} aria-hidden="true">
      <Decor />
    </div>
  );
}
