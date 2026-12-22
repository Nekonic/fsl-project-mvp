import type { Schemas } from "../../api/client";
import { errorLine, t, type ShownError, type StringKey } from "../../strings";

export type StoredDocument = Schemas["StoredDocument"];
export type DocumentBody = Schemas["DocumentRequest"];
export type ProblemBody = Schemas["ProblemFieldsRequest"];
export type SetupBody = Schemas["RoundSetupRequest"];
export type ProblemSide = Schemas["ProblemSideEnum"];

export const SIDES: ProblemSide[] = ["defence", "attack", "both"];

export interface DraftPosture {
  suricata_rules: string | null;
  waf_files: Record<string, string>;
}

export interface Draft {
  problem: ProblemBody;
  round: SetupBody;
  start_posture: DraftPosture | null;
}

export function blankSetup(steps: string[] = []): SetupBody {
  return { time_limit_s: 1800, bot_steps: steps, missions: null };
}

export function seatsAttack(side: ProblemSide): boolean {
  return side !== "defence";
}

export function botStepLabel(side: ProblemSide): StringKey {
  if (side === "defence") return "staff.round.bot_step.attack";
  if (side === "attack") return "staff.round.bot_step.defence";
  return "staff.round.bot_steps";
}

export function minutesOf(seconds: number | null | undefined): string {
  return seconds ? String(Math.round((seconds / 60) * 100) / 100) : "";
}

export function secondsOf(minutes: string): number | null {
  const value = Number.parseFloat(minutes);
  if (!minutes.trim()) return null;
  return Number.isNaN(value) ? 0 : Math.round(value * 60);
}

export function blankDraft(wargame: string, steps: string[] = []): Draft {
  return {
    problem: { wargame, side: "defence", title: "", summary: "", body: "", published: false },
    round: blankSetup(steps),
    start_posture: null,
  };
}

export function draftOf(stored: StoredDocument): Draft {
  const { wargame, side, title, summary, body, published } = stored.problem;
  const given = stored.start_posture;
  return {
    problem: { wargame, side, title, summary, body, published },
    round: stored.round ? { ...stored.round, bot_steps: stored.round.bot_steps ?? [] } : blankSetup(),
    start_posture: given ? { suricata_rules: given.suricata_rules || null, waf_files: { ...given.waf_files } } : null,
  };
}

function filledFiles(files: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(files).filter(([, text]) => text.trim() !== ""));
}

export function settled(draft: Draft): Draft {
  if (!draft.start_posture) return draft;
  const { suricata_rules } = draft.start_posture;
  const waf_files = filledFiles(draft.start_posture.waf_files);
  const own = suricata_rules === null && !Object.keys(waf_files).length;
  return { ...draft, start_posture: own ? null : { suricata_rules, waf_files } };
}

export function sameDraft(one: Draft, other: Draft): boolean {
  return JSON.stringify(settled(one)) === JSON.stringify(settled(other));
}

export function built(draft: Draft): DocumentBody {
  const missions = seatsAttack(draft.problem.side) && draft.round.missions?.length ? draft.round.missions : null;
  const waf_files = filledFiles(draft.start_posture?.waf_files ?? {});
  const suricata_rules = draft.start_posture?.suricata_rules?.trim() ? draft.start_posture.suricata_rules : "";
  return {
    problem: draft.problem,
    round: { ...draft.round, missions },
    start_posture: suricata_rules || Object.keys(waf_files).length ? { suricata_rules, waf_files } : null,
  };
}

const FIELD_NAMES: Array<[string, StringKey]> = [
  ["problem.wargame", "col.wargame"],
  ["problem.side", "staff.problem.side"],
  ["problem.title", "staff.problem.title"],
  ["problem.summary", "staff.problem.summary"],
  ["problem.body", "staff.problem.body"],
  ["problem.published", "staff.publish"],
  ["round.bot_steps", "staff.round.bot_steps"],
  ["round.missions", "staff.round.missions"],
  ["round.time_limit_s", "staff.round.time_limit"],
];

const SECTIONS: Array<[string, StringKey]> = [
  ["problem", "staff.field.problem"],
  ["round", "staff.round.title"],
  ["start_posture", "staff.problem.start_posture"],
];

const POSTURE_PARTS: Array<[string, StringKey]> = [
  ["suricata_rules", "pane.ids_rules"],
  ["waf_files", "pane.waf"],
];

function posturePart(path: string): string | null {
  const rest = path.startsWith("start_posture.") ? path.slice("start_posture.".length) : null;
  if (rest === null) return null;
  const part = POSTURE_PARTS.find(([name]) => rest === name || rest.startsWith(`${name}.`));
  if (!part) return null;
  const file = rest.slice(part[0].length + 1);
  return [t("staff.problem.start_posture"), t(part[1]), file].filter(Boolean).join(" / ");
}

function sectionPart(path: string): string {
  const section = SECTIONS.find(([name]) => path === name || path.startsWith(`${name}.`));
  if (!section) return path ? `${t("staff.field.document")} / ${path}` : path;
  const rest = path.slice(section[0].length + 1);
  return rest ? `${t(section[1])} / ${rest}` : t(section[1]);
}

export function fieldName(path: string): string {
  const posture = posturePart(path);
  if (posture) return posture;
  const found = FIELD_NAMES.find(([prefix]) => path === prefix || path.startsWith(`${prefix}.`) || path.startsWith(`${prefix}[`));
  if (!found) return sectionPart(path);
  const [prefix, key] = found;
  const index = /^\[(\d+)\]/.exec(path.slice(prefix.length));
  return index ? t("staff.field.nth", { field: t(key), n: Number(index[1]) + 1 }) : t(key);
}

export function errorsUnder(errors: ShownError[], prefix: string): ShownError[] {
  return errors.filter((error) => error.path === prefix || error.path.startsWith(`${prefix}.`) || error.path.startsWith(`${prefix}[`));
}

export function textUnder(errors: ShownError[], prefix: string): string | undefined {
  const found = errorsUnder(errors, prefix);
  return found.length ? found.map(errorLine).join(" ") : undefined;
}

export function textAt(errors: ShownError[], path: string): string | undefined {
  const found = errors.filter((error) => error.path === path);
  return found.length ? found.map(errorLine).join(" ") : undefined;
}

const LEFT_BY_TESTS = /^(Cloud check |Live |Acceptance |봇 라운드 |게이트2 r\d+ |r\d+ )/;

export function leftByTests(title: string): boolean {
  return LEFT_BY_TESTS.test(title);
}

export function downloadJson(name: string, value: unknown): void {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }));
  link.download = name;
  link.click();
  URL.revokeObjectURL(link.href);
}

export function readJsonFile(file: File): Promise<unknown> {
  return file.text().then((text) => JSON.parse(text) as unknown);
}
