"use client";

import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";

import { THEME_COLOR, THEME_INFO, THEME_LABEL, themeCookie, themeMatches, THEMES, type Theme } from "@/lib/theme";

import styles from "./ThemePicker.module.css";

/** Show a theme on the page without saving it. */
function show(theme: Theme) {
  document.documentElement.dataset.theme = theme;
}

/** Save a theme: the cookie for the next server render, the page and the browser chrome. */
function save(theme: Theme) {
  document.cookie = themeCookie(theme);
  show(theme);
  for (const meta of document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]')) {
    meta.content = THEME_COLOR[theme];
  }
  for (const meta of document.querySelectorAll<HTMLMetaElement>('meta[name="color-scheme"]')) {
    meta.content = THEME_INFO[theme].scheme;
  }
}

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** Focus the first focusable element after `el` in document order, if any. */
function focusAfter(el: HTMLElement | null) {
  if (!el) return;
  const next = [...document.querySelectorAll<HTMLElement>(FOCUSABLE)].find(
    (c) => !el.contains(c) && el.compareDocumentPosition(c) & Node.DOCUMENT_POSITION_FOLLOWING,
  );
  next?.focus();
}

function Swatch({ theme, size = "sm" }: { theme: Theme; size?: "sm" | "lg" }) {
  const [bg, a, b] = THEME_INFO[theme].swatch;
  return (
    <span className={styles.swatch} data-size={size} aria-hidden="true" style={{ background: bg }}>
      <span style={{ background: a }} />
      <span style={{ background: b }} />
    </span>
  );
}

/**
 * The theme picker: a trigger in the top bar that opens a searchable list of themes.
 * It follows the ARIA combobox pattern: focus stays in the search box, arrow keys move
 * the active option (`aria-activedescendant`), Enter picks it, and Escape, Tab or a
 * click outside closes the list. The active option is previewed live on the page;
 * closing without a pick puts the saved theme back.
 */
export function ThemePicker({ initial }: { initial: Theme }) {
  const [saved, setSaved] = useState(initial);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const id = useId();
  const listId = `${id}-list`;
  const optionId = (t: Theme) => `${id}-${t}`;

  const matches = THEMES.filter((t) => themeMatches(t, query));
  const current = matches[active];

  const moveTo = (index: number, list: readonly Theme[] = matches) => {
    setActive(index);
    show(list[index] ?? saved);
  };

  const openList = () => {
    setQuery("");
    setOpen(true);
    moveTo(THEMES.indexOf(saved), THEMES);
  };

  const close = ({ refocus }: { refocus: boolean }) => {
    setOpen(false);
    show(saved);
    if (refocus) trigger.current?.focus();
  };

  const pick = (theme: Theme) => {
    save(theme);
    setSaved(theme);
    setOpen(false);
    trigger.current?.focus();
  };

  const onQuery = (value: string) => {
    setQuery(value);
    const next = THEMES.filter((t) => themeMatches(t, value));
    moveTo(Math.max(0, next.indexOf(saved)), next);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    const n = matches.length;
    switch (e.key) {
      case "ArrowDown":
        e.preventDefault();
        if (n) moveTo((active + 1) % n);
        break;
      case "ArrowUp":
        e.preventDefault();
        if (n) moveTo((active - 1 + n) % n);
        break;
      case "Home":
        if (n && !query) {
          e.preventDefault();
          moveTo(0);
        }
        break;
      case "End":
        if (n && !query) {
          e.preventDefault();
          moveTo(n - 1);
        }
        break;
      case "Enter":
        e.preventDefault();
        if (current) pick(current);
        break;
      case "Escape":
        e.preventDefault();
        close({ refocus: true });
        break;
      case "Tab":
        // The list closes as focus leaves, so move focus ourselves: back to the
        // trigger, or on to whatever follows the picker.
        e.preventDefault();
        close({ refocus: e.shiftKey });
        if (!e.shiftKey) focusAfter(root.current);
        break;
    }
  };

  // A press anywhere outside the picker closes it and puts the saved theme back.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) {
        setOpen(false);
        show(saved);
      }
    };
    document.addEventListener("pointerdown", onDown);
    return () => document.removeEventListener("pointerdown", onDown);
  }, [open, saved]);

  // Keep the active option in view while arrowing through a long list.
  useEffect(() => {
    if (open && current) document.getElementById(optionId(current))?.scrollIntoView?.({ block: "nearest" });
  });

  return (
    <div ref={root} className={styles.picker}>
      <button
        ref={trigger}
        type="button"
        className={styles.trigger}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={`theme: ${THEME_LABEL[saved]}. Change theme`}
        onClick={() => (open ? close({ refocus: false }) : openList())}
      >
        <Swatch theme={saved} />
        <span className={styles.triggerLabel}>{THEME_LABEL[saved]}</span>
        <span className={styles.caret} aria-hidden="true">
          ▾
        </span>
      </button>
      {open && (
        <div className={styles.popover} role="dialog" aria-label="choose a theme">
          <input
            className={styles.search}
            type="text"
            role="combobox"
            aria-label="search themes"
            aria-expanded="true"
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={current ? optionId(current) : undefined}
            placeholder="search: name, light, dark, neon…"
            autoComplete="off"
            spellCheck={false}
            autoFocus
            value={query}
            onChange={(e) => onQuery(e.target.value)}
            onKeyDown={onKeyDown}
          />
          <ul id={listId} className={styles.list} role="listbox" aria-label="themes">
            {matches.map((t, i) => {
              const info = THEME_INFO[t];
              return (
                <li
                  key={t}
                  id={optionId(t)}
                  role="option"
                  // The combobox pattern: the active option is the selected one. The saved
                  // theme is marked by its visible "current" tag instead.
                  aria-selected={i === active}
                  data-active={i === active || undefined}
                  className={styles.option}
                  // Move, not enter: scrolling the list under a still pointer (arrow keys)
                  // fires mouseenter and would steal the active option.
                  onPointerMove={() => i !== active && moveTo(i)}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => pick(t)}
                >
                  <Swatch theme={t} size="lg" />
                  <span className={styles.body}>
                    <span className={styles.head}>
                      <span className={styles.name}>{THEME_LABEL[t]}</span>
                      <span className={styles.tag}>{info.scheme}</span>
                      {t === saved && <span className={styles.check}>current</span>}
                    </span>
                    <span className={styles.description}>{info.description}</span>
                    <span className={styles.assets}>loads: {info.assets.join(", ")}</span>
                  </span>
                </li>
              );
            })}
          </ul>
          <p className={matches.length ? "sr-only" : styles.empty} role="status">
            {matches.length ? `${matches.length} themes` : `no themes match “${query.trim()}”`}
          </p>
        </div>
      )}
    </div>
  );
}
