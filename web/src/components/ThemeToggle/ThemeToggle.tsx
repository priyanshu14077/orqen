"use client";

import { useState } from "react";

import { THEME_LABEL, themeCookie, THEMES, type Theme } from "@/lib/theme";

import styles from "./ThemeToggle.module.css";

/**
 * Cycles the site theme. It sets the cookie for the next server render and switches
 * `<html data-theme>` in place, so the change shows without a reload.
 */
export function ThemeToggle({ initial }: { initial: Theme }) {
  const [theme, setTheme] = useState(initial);
  const next = THEMES[(THEMES.indexOf(theme) + 1) % THEMES.length];

  const apply = () => {
    document.cookie = themeCookie(next);
    document.documentElement.dataset.theme = next;
    setTheme(next);
  };

  return (
    <button
      type="button"
      className={styles.toggle}
      onClick={apply}
      title={`switch to the ${THEME_LABEL[next]} theme`}
      aria-label={`theme: ${THEME_LABEL[theme]}. Switch to ${THEME_LABEL[next]}`}
    >
      <span className={styles.swatch} data-swatch={theme} aria-hidden="true" />
      {THEME_LABEL[theme]}
    </button>
  );
}
