import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { useResource } from "../api/hooks";
import { forgetElapsed, useElapsedSeconds } from "../elapsed";
import { errorText, t, type StringKey } from "../strings";
import { Button, FrameEmpty, KeptPane, Pane, Stack, Text, ToolFrame } from "../ui";
import { useRoundPhase } from "./phase";
import type { PaneProps } from "./types";

const TERMINAL_PATH = {
  attack: "/api/rounds/{round_id}/attack/terminal/",
  waf: "/api/rounds/{round_id}/defence/waf/terminal/",
  ids: "/api/rounds/{round_id}/defence/ids/terminal/",
} as const;

type Box = keyof typeof TERMINAL_PATH;
type DefenceBox = Exclude<Box, "attack">;

const TITLE: Record<Box, StringKey> = {
  attack: "terminal.attack.title",
  waf: "terminal.waf.title",
  ids: "terminal.ids.title",
};

const SWITCH: Record<DefenceBox, StringKey> = { waf: "terminal.switch.waf", ids: "terminal.switch.ids" };

const SHELL_ENDING_EVENTS = ["round.started", "round.ended"];

export interface TerminalProps {
  round: number;
  box: Box;
  actions?: ComponentChildren;
}

export const TERMINAL_CHECK_EVERY_MS = 300;
export const TERMINAL_RETRY_AFTER_MS = 2_000;
export const TERMINAL_RETRIES = 5;
export const TERMINAL_GIVE_UP_MS = 30_000;

interface ShellLine {
  translateToString?: (trim?: boolean) => string;
}

interface ShellBuffer {
  length?: number;
  baseY?: number;
  cursorY?: number;
  getLine?: (row: number) => ShellLine | undefined;
}

interface ShellWindow extends Window {
  term?: { buffer?: { active?: ShellBuffer } };
}

export type ShellState = "connecting" | "output" | "ready" | "refused";

export const SHELL_SETTLED_MS = 3_000;
const PROMPT_AT_CURSOR = /[$#%>]$/;
const HELD_KEYS = ["keydown", "keypress", "keyup", "paste", "compositionstart", "compositionupdate", "compositionend", "beforeinput", "input"];

function screenOf(buffer: ShellBuffer): { text: string; cursor: string } {
  const lines: string[] = [];
  for (let row = 0; row < Math.min(buffer.length ?? 0, 200); row += 1) lines.push(buffer.getLine?.(row)?.translateToString?.(true) ?? "");
  const at = buffer.cursorY === undefined ? lines.map((line) => line.trim()).filter(Boolean).length - 1 : (buffer.baseY ?? 0) + buffer.cursorY;
  const cursor = buffer.cursorY === undefined ? (lines.filter((line) => line.trim())[at] ?? "") : (lines[at] ?? "");
  return { text: lines.join("\n").trim(), cursor: cursor.trimEnd() };
}

export function shellScreen(frame: HTMLIFrameElement | null): string {
  try {
    const buffer = (frame?.contentWindow as ShellWindow | null | undefined)?.term?.buffer?.active;
    if (buffer?.getLine) return screenOf(buffer).text;
    return (frame?.contentDocument?.querySelector(".xterm-rows, .xterm-accessibility")?.textContent ?? "").trim();
  } catch {
    return "";
  }
}

export function shellStateOf(frame: HTMLIFrameElement | null): ShellState {
  const shown = frame?.contentWindow as ShellWindow | null | undefined;
  let page: Document | null | undefined;
  try {
    page = frame?.contentDocument;
  } catch {
    return "connecting";
  }
  if (!page || !page.body) return "connecting";
  if (!page.querySelector(".xterm")) {
    const gatewayPage = !page.querySelector("script");
    return gatewayPage && /\b5\d\d\b/.test(page.body.textContent ?? "") ? "refused" : "connecting";
  }
  const buffer = shown?.term?.buffer?.active;
  if (buffer?.getLine) {
    const screen = screenOf(buffer);
    if (!screen.text) return "connecting";
    return PROMPT_AT_CURSOR.test(screen.cursor) ? "ready" : "output";
  }
  const rows = page.querySelector(".xterm-rows, .xterm-accessibility");
  const text = (rows?.textContent ?? "").trim();
  if (!text) return "connecting";
  return PROMPT_AT_CURSOR.test(text) ? "ready" : "output";
}

function holdKeysUntilReady(frame: HTMLIFrameElement | null, ready: { current: boolean }, held: WeakSet<Document>): void {
  let page: Document | null | undefined;
  try {
    page = frame?.contentDocument;
  } catch {
    return;
  }
  if (!page || held.has(page)) return;
  held.add(page);
  const refuse = (event: Event) => {
    if (ready.current) return;
    event.preventDefault();
    event.stopImmediatePropagation();
  };
  HELD_KEYS.forEach((kind) => page?.addEventListener(kind, refuse, true));
}

export function ShellFrame({ src, title }: { src: string; title: string }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const ready = useRef(false);
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<ShellState>("connecting");
  const [gaveUp, setGaveUp] = useState(false);
  const waiting = state !== "ready" && !gaveUp;
  const seconds = useElapsedSeconds(waiting ? `shell:${src}` : null);
  useEffect(() => {
    ready.current = false;
    setState("connecting");
    setGaveUp(false);
    const began = Date.now();
    const held = new WeakSet<Document>();
    let seen = "";
    let seenSince = began;
    let retry: ReturnType<typeof setTimeout> | undefined;
    const timer = setInterval(() => {
      holdKeysUntilReady(frame.current, ready, held);
      const now = shellStateOf(frame.current);
      const screen = now === "output" ? shellScreen(frame.current) : "";
      if (screen !== seen) {
        seen = screen;
        seenSince = Date.now();
      }
      const settled = now === "output" && Date.now() - seenSince >= SHELL_SETTLED_MS;
      if (now === "ready" || settled) {
        ready.current = true;
        forgetElapsed(`shell:${src}`);
        setState("ready");
        clearInterval(timer);
      } else if (now === "refused" && retry === undefined && attempt < TERMINAL_RETRIES) {
        retry = setTimeout(() => setAttempt((was) => was + 1), TERMINAL_RETRY_AFTER_MS);
        clearInterval(timer);
      } else if (Date.now() - began > TERMINAL_GIVE_UP_MS || (now === "refused" && attempt >= TERMINAL_RETRIES)) {
        forgetElapsed(`shell:${src}`);
        setGaveUp(true);
        clearInterval(timer);
      }
    }, TERMINAL_CHECK_EVERY_MS);
    return () => {
      clearInterval(timer);
      if (retry !== undefined) clearTimeout(retry);
    };
  }, [src, attempt]);
  return (
    <div class="term-holder">
      <ToolFrame key={attempt} frameRef={frame} class="term-frame" src={src} title={title} />
      {state !== "ready" && (
        <div class="term-connecting" role="status">
          {gaveUp
            ? <>{t("terminal.unreachable")} <Button small tone="ghost" onClick={() => setAttempt((was) => was + 1)}>{t("terminal.retry")}</Button></>
            : t("terminal.connecting", { seconds })}
        </div>
      )}
    </div>
  );
}

function BeforeStart({ problem, box }: { problem: number | null | undefined; box: Box }) {
  const read = useResource("/api/problems/{problem_id}/", box === "waf" && problem ? { params: { problem_id: problem } } : null);
  const detectionOnly = box === "waf" && (problem === null || read.data?.sets_rule_engine === false);
  return (
    <FrameEmpty dark>
      <Stack gap="sm">
        <Text>{t("pane.before_start")}</Text>
        {detectionOnly && <Text>{t("lobby.engine_rule")}</Text>}
      </Stack>
    </FrameEmpty>
  );
}

function TerminalBody({ round, box, title }: { round: number; box: Box; title: string }) {
  const { phase, problem, waiting } = useRoundPhase(round);
  const grant = useResource(TERMINAL_PATH[box], phase === "running" ? { params: { round_id: round } } : null, { refreshOn: { round, kinds: SHELL_ENDING_EVENTS } });
  if (waiting) return <BeforeStart problem={problem} box={box} />;
  if (phase === "ended" && !grant.data) return <FrameEmpty dark>{t("terminal.closed")}</FrameEmpty>;
  if (grant.data?.ws_url) return <ShellFrame src={grant.data.ws_url} title={title} />;
  if (grant.data) return <FrameEmpty dark>{t("terminal.closed")}</FrameEmpty>;
  return <FrameEmpty dark>{grant.error?.has("round_closed") || grant.error?.has("round_not_started") ? null : grant.error ? errorText(grant.error) : t("common.loading")}</FrameEmpty>;
}

export function Terminal({ round, box, actions }: TerminalProps) {
  const title = t(TITLE[box]);
  return (
    <Pane dark scroll={false} title={title} actions={actions}>
      <TerminalBody round={round} box={box} title={title} />
    </Pane>
  );
}

export function TerminalKali({ round }: PaneProps) {
  return <Terminal round={round} box="attack" />;
}

const DEFENCE_BOXES = Object.keys(SWITCH) as DefenceBox[];

export function TerminalDefence({ round }: PaneProps) {
  const [box, setBox] = useState<DefenceBox>("waf");
  const actions = DEFENCE_BOXES.map((one) => (
    <Button key={one} small tone={one === box ? "primary" : "dark"} pressed={one === box} onClick={() => setBox(one)}>{t(SWITCH[one])}</Button>
  ));
  return (
    <Pane dark scroll={false} title={t(TITLE[box])} actions={actions}>
      <div class="term-holder">
        {DEFENCE_BOXES.map((one) => (
          <KeptPane key={one} shown={one === box}>
            <TerminalBody round={round} box={one} title={t(TITLE[one])} />
          </KeptPane>
        ))}
      </div>
    </Pane>
  );
}
