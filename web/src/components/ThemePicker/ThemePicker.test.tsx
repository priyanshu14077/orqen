// @vitest-environment jsdom
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { THEMES } from "@/lib/theme";

import { ThemePicker } from "./ThemePicker";

const html = () => document.documentElement;
const options = () => screen.queryAllByRole("option");
const names = () => options().map((o) => o.querySelector("span span span")?.textContent);
const activeOption = () => {
  const id = screen.getByRole("combobox").getAttribute("aria-activedescendant");
  return id ? document.getElementById(id) : null;
};

function setup(initial: (typeof THEMES)[number] = "terminal") {
  html().dataset.theme = initial;
  const user = userEvent.setup();
  render(
    <>
      <ThemePicker initial={initial} />
      <button type="button">after</button>
    </>,
  );
  return { user, trigger: screen.getByRole("button", { name: /theme:/ }) };
}

beforeEach(() => {
  document.cookie = "orqen-theme=; Max-Age=0; Path=/";
  document.head.innerHTML = '<meta name="theme-color" content="#0b0c0d">';
});
afterEach(cleanup);

describe("ThemePicker", () => {
  it("shows the current theme on a closed trigger", () => {
    const { trigger } = setup("deep-sea");
    expect(trigger).toHaveProperty("textContent", expect.stringContaining("deep sea"));
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("opens with the search box focused, every theme listed and the saved one active", async () => {
    const { user, trigger } = setup("arctic");
    await user.click(trigger);
    const box = screen.getByRole("combobox");
    expect(document.activeElement).toBe(box);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    expect(options()).toHaveLength(THEMES.length);
    const selected = options().filter((o) => o.getAttribute("aria-selected") === "true");
    expect(selected).toHaveLength(1);
    expect(selected[0].id).toBe(activeOption()?.id);
    expect(within(selected[0]).getByText("arctic")).toBeTruthy();
    expect(within(selected[0]).getByText("current")).toBeTruthy();
    expect(box.getAttribute("aria-controls")).toBe(screen.getByRole("listbox").id);
  });

  it("filters by name, description and tags as you type", async () => {
    const { user, trigger } = setup();
    await user.click(trigger);
    await user.type(screen.getByRole("combobox"), "light");
    expect(names()).toEqual(["paper lantern", "arctic"]);

    await user.clear(screen.getByRole("combobox"));
    await user.type(screen.getByRole("combobox"), "neon");
    expect(names()).toEqual(["neon grid"]);

    await user.clear(screen.getByRole("combobox"));
    await user.type(screen.getByRole("combobox"), "bioluminescent");
    expect(names()).toEqual(["deep sea"]);
  });

  it("lists what each theme loads", async () => {
    const { user, trigger } = setup();
    await user.click(trigger);
    expect(screen.getByText(/loads: Orbitron display font/)).toBeTruthy();
  });

  it("says when nothing matches", async () => {
    const { user, trigger } = setup();
    await user.click(trigger);
    await user.type(screen.getByRole("combobox"), "zzz");
    expect(options()).toHaveLength(0);
    expect(screen.getByRole("status").textContent).toBe("no themes match “zzz”");
    expect(screen.getByRole("combobox").hasAttribute("aria-activedescendant")).toBe(false);
    expect(html().dataset.theme).toBe("terminal");
  });

  it("moves the active option with the arrow keys, wrapping, and previews it", async () => {
    const { user, trigger } = setup("terminal");
    await user.click(trigger);
    expect(activeOption()?.textContent).toContain("terminal");

    await user.keyboard("{ArrowDown}");
    expect(activeOption()?.textContent).toContain("studio dusk");
    expect(html().dataset.theme).toBe("studio-dusk");
    // Selection follows the active option, and only the active one is selected.
    expect(options().filter((o) => o.getAttribute("aria-selected") === "true")).toEqual([activeOption()]);

    await user.keyboard("{ArrowUp}{ArrowUp}");
    expect(activeOption()?.textContent).toContain("ember forge");
    expect(html().dataset.theme).toBe("ember-forge");
    expect(document.cookie).not.toContain("orqen-theme=");
  });

  it("jumps to the first and last option with Home and End", async () => {
    const { user, trigger } = setup("deep-sea");
    await user.click(trigger);
    await user.keyboard("{End}");
    expect(activeOption()?.textContent).toContain("ember forge");
    await user.keyboard("{Home}");
    expect(activeOption()?.textContent).toContain("terminal");
    expect(html().dataset.theme).toBe("terminal");
  });

  it("previews on hover", async () => {
    const { user, trigger } = setup();
    await user.click(trigger);
    await user.hover(screen.getByText("moss shrine"));
    expect(html().dataset.theme).toBe("moss-shrine");
  });

  it("selects with Enter: saves the cookie, data-theme and theme-color, and closes", async () => {
    const { user, trigger } = setup();
    await user.click(trigger);
    await user.type(screen.getByRole("combobox"), "ember");
    await user.keyboard("{Enter}");
    expect(document.cookie).toContain("orqen-theme=ember-forge");
    expect(html().dataset.theme).toBe("ember-forge");
    expect(document.querySelector('meta[name="theme-color"]')?.getAttribute("content")).toBe("#110c0a");
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(document.activeElement).toBe(trigger);
    expect(trigger.textContent).toContain("ember forge");
  });

  it("selects with a click", async () => {
    const { user, trigger } = setup();
    await user.click(trigger);
    await user.click(screen.getByText("paper lantern"));
    expect(document.cookie).toContain("orqen-theme=paper-lantern");
    expect(html().dataset.theme).toBe("paper-lantern");
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("closes on Escape, reverts the preview and returns focus to the trigger", async () => {
    const { user, trigger } = setup("studio-dusk");
    await user.click(trigger);
    await user.keyboard("{ArrowDown}{ArrowDown}");
    expect(html().dataset.theme).not.toBe("studio-dusk");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(html().dataset.theme).toBe("studio-dusk");
    expect(document.activeElement).toBe(trigger);
    expect(document.cookie).not.toContain("orqen-theme=");
  });

  it("closes on Tab, reverts, and moves focus on past the picker", async () => {
    const { user, trigger } = setup();
    await user.click(trigger);
    await user.keyboard("{ArrowDown}");
    await user.tab();
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(html().dataset.theme).toBe("terminal");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "after" }));
  });

  it("closes on a click outside and reverts", async () => {
    const { user, trigger } = setup();
    await user.click(trigger);
    await user.keyboard("{ArrowDown}");
    await user.click(document.body);
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(html().dataset.theme).toBe("terminal");
  });
});
