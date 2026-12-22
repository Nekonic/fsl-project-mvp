import { act, fireEvent } from "@testing-library/preact";
import { vi } from "vitest";

const PREACT_EFFECTS_BY_MS = 35;

type Control = HTMLInputElement & HTMLSelectElement & HTMLTextAreaElement;

export function buttons(root: Element, name: string): HTMLButtonElement[] {
  const hidden = [...root.querySelectorAll("[hidden]")];
  return [...root.querySelectorAll("button")].filter((one) => one.textContent === name && !hidden.some((part) => part.contains(one)));
}

export function button(root: Element, name: string): HTMLButtonElement {
  const [found] = buttons(root, name);
  if (!found) throw new Error(`no button ${name}`);
  return found;
}

export function press(root: Element, name: string): void {
  fireEvent.click(button(root, name));
}

export function field(root: Element, label: string): Control {
  const named = [...root.querySelectorAll("label.field")].find((one) => one.querySelector(".field-label")?.textContent === label);
  const found = named?.querySelector("input, select, textarea") ?? root.querySelector(`[aria-label="${label}"]:is(input, select, textarea)`);
  if (!found) throw new Error(`no field ${label}`);
  return found as Control;
}

export function type(control: Element, value: string): void {
  fireEvent.input(control, { target: { value } });
}

export async function settled(): Promise<void> {
  await act(async () => {
    for (const wait of [PREACT_EFFECTS_BY_MS, 5]) await new Promise((done) => setTimeout(done, wait));
  });
}

export function downloads(): Array<{ name: string; text: Promise<string> }> {
  const held = new Map<string, Blob>();
  const saved: Array<{ name: string; text: Promise<string> }> = [];
  vi.spyOn(URL, "createObjectURL").mockImplementation((blob) => {
    const address = `blob:${held.size}`;
    held.set(address, blob as Blob);
    return address;
  });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function click(this: HTMLAnchorElement) {
    saved.push({ name: this.download, text: held.get(this.href)?.text() ?? Promise.resolve("") });
  });
  return saved;
}
