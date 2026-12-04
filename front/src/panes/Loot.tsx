import { useEffect, useState } from "preact/hooks";
import { useDockTitle } from "../console/dockTitle";
import { followNow } from "../api/follow";
import { useAction } from "../api/hooks";
import type { Schemas } from "../api/client";
import { clock } from "../format";
import { setHash } from "../router";
import { t } from "../strings";
import { AsideCard, Badge, Button, Card, ErrorNotice, Form, FormActions, ListRow, Pane, PaneSection, Stack, Text, TextArea, PaneColumn } from "../ui";
import { objectivesChanged } from "./Objectives";
import { PAST_LIMIT_CHECK_EVERY_MS } from "../console/RoundHeader";
import { attackWritesOpen, useAttackState, type AttackState } from "./Origins";
import type { PaneProps } from "./types";

const JSON_FORMATS = ["r23.loot.json.map", "r23.loot.json.pairs", "r23.loot.json.records"] as const;

export interface LootSubmission {
  at: string;
  lost: boolean;
  objectives: string[];
  matched?: number;
  refused?: string | null;
  blank?: number;
  blankUsernames?: number;
  rows?: LootRow[];
  checked?: CheckedRow[];
}

export type CheckedRow = Schemas["LootRow"];

export interface LootRow {
  username: string;
  hash: string;
}

const submitted = new Map<number, LootSubmission[]>();
const watchers = new Set<() => void>();

function remember(round: number, submission: LootSubmission): void {
  submitted.set(round, [submission, ...(submitted.get(round) ?? [])]);
  watchers.forEach((watcher) => watcher());
}

function useSubmissions(round: number): LootSubmission[] {
  const [, setSeen] = useState(0);
  useEffect(() => {
    const watcher = () => setSeen((was) => was + 1);
    watchers.add(watcher);
    return () => {
      watchers.delete(watcher);
    };
  }, []);
  return submitted.get(round) ?? [];
}

function isPair(row: unknown): boolean {
  if (Array.isArray(row)) return row.length === 2 && typeof row[0] === "string" && typeof row[1] === "string";
  if (!row || typeof row !== "object") return false;
  const { username, hash, password } = row as Record<string, unknown>;
  return typeof username === "string" && typeof (hash ?? password) === "string";
}

const CSV_USERNAME = ["username", "user_login"];
const CSV_HASH = ["password", "user_pass", "hash"];

function csvCells(line: string): string[] {
  const cells: string[] = [];
  let cell = "";
  let quoted = false;
  for (let at = 0; at < line.length; at += 1) {
    const char = line[at];
    if (quoted && char === '"' && line[at + 1] === '"') {
      cell += '"';
      at += 1;
    } else if (char === '"') {
      quoted = !quoted;
    } else if (char === "," && !quoted) {
      cells.push(cell.trim());
      cell = "";
    } else {
      cell += char;
    }
  }
  cells.push(cell.trim());
  return cells;
}

export function csvLootOf(text: string): Array<{ username: string; password: string }> | undefined {
  const [head, ...body] = text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  if (head === undefined || !body.length) return undefined;
  const header = csvCells(head).map((name) => name.toLowerCase());
  const user = header.findIndex((name) => CSV_USERNAME.includes(name));
  const hash = header.findIndex((name) => CSV_HASH.includes(name));
  if (user < 0 || hash < 0) return undefined;
  const rows = body.map(csvCells).flatMap((cells) => {
    const username = cells[user];
    const password = cells[hash];
    return username && password ? [{ username, password }] : [];
  });
  return rows.length ? rows : undefined;
}

export function lootOf(text: string): unknown {
  let value: unknown;
  try {
    value = JSON.parse(text) as unknown;
  } catch {
    return text.trim();
  }
  if (Array.isArray(value)) return value.some(isPair) ? value : undefined;
  if (value && typeof value === "object") return Object.values(value).some((digest) => typeof digest === "string") ? value : undefined;
  return undefined;
}

function rowOf(row: unknown): LootRow | null {
  if (Array.isArray(row)) return row.length === 2 && typeof row[0] === "string" && typeof row[1] === "string" ? { username: row[0], hash: row[1] } : null;
  if (!row || typeof row !== "object") return null;
  const { username, hash, password } = row as Record<string, unknown>;
  const digest = hash ?? password;
  return typeof username === "string" && typeof digest === "string" ? { username, hash: digest } : null;
}

export function lootRows(value: unknown): LootRow[] {
  if (typeof value === "string") return (csvLootOf(value) ?? []).map(({ username, password }) => ({ username, hash: password }));
  if (Array.isArray(value)) return value.map(rowOf).filter((row): row is LootRow => row !== null);
  if (value && typeof value === "object") {
    return Object.entries(value).filter((entry): entry is [string, string] => typeof entry[1] === "string").map(([username, hash]) => ({ username, hash }));
  }
  return [];
}

const BLANK_HASHES = new Set(["", "<blank>", "null", "none"]);

export function isBlankHash(hash: string): boolean {
  return BLANK_HASHES.has(hash.trim().toLowerCase());
}

function checkedLines(submission: LootSubmission, checked: CheckedRow[]): string[] {
  const named = (verdict: CheckedRow["verdict"]) => checked.filter((row) => row.verdict === verdict);
  const blankNames = named("blank_username").length;
  const blankHashes = named("blank_hash");
  const wrong = named("wrong");
  const unchecked = named("unchecked").length;
  const matched = named("matched").length;
  const lines: string[] = [];
  if (blankNames) lines.push(t("r38.loot.blank_usernames", { count: blankNames }));
  if (blankHashes.length) lines.push(t("r28.loot.blank_rows", { names: blankHashes.map((row) => row.username).join(", ") }));
  if (unchecked) lines.push(t("r38.loot.unchecked_count", { count: unchecked }));
  if (wrong.length) lines.push(matched ? t("r28.loot.wrong_count", { count: wrong.length }) : t("r28.loot.wrong_rows", { names: wrong.map((row) => row.username).join(", ") }));
  if (matched) lines.push(t("loot.already_lost", { matched }));
  return lines.length ? lines : [noNewObjective(submission)];
}

export function submissionLines(submission: LootSubmission): string[] {
  if (submission.checked?.length) return checkedLines(submission, submission.checked);
  if (submission.refused === "blank_usernames") return [blankUsernamesLine(submission)];
  const rows = submission.rows ?? [];
  if (!rows.length) return [noNewObjective(submission)];
  const matched = submission.matched ?? 0;
  const blank = rows.filter((row) => isBlankHash(row.hash));
  const filled = rows.filter((row) => !isBlankHash(row.hash));
  const wrong = filled.length - matched;
  const lines: string[] = [];
  if (blank.length) lines.push(t("r28.loot.blank_rows", { names: blank.map((row) => row.username).join(", ") }));
  if (wrong > 0) lines.push(matched ? t("r28.loot.wrong_count", { count: wrong }) : t("r28.loot.wrong_rows", { names: filled.map((row) => row.username).join(", ") }));
  if (matched) lines.push(t("loot.already_lost", { matched }));
  return lines.length ? lines : [noNewObjective(submission)];
}

export function fallenNames(said: { objective: { name: string } | null; objectives?: Array<{ name: string }> }): string[] {
  if (said.objectives?.length) return said.objectives.map((objective) => objective.name);
  return said.objective ? [said.objective.name] : [];
}

function blankUsernamesLine(submission: LootSubmission): string {
  return t("r37.loot.blank_usernames", { count: submission.blankUsernames ?? (submission.rows ?? []).filter((row) => !row.username.trim()).length });
}

export function noNewObjective(submission: LootSubmission): string {
  if (submission.refused === "blank_usernames") return blankUsernamesLine(submission);
  if (submission.refused === "blank_hashes") return t("r26.loot.blank_hashes", { blank: submission.blank ?? 0 });
  if (submission.refused === "no_match") return t("loot.no_match");
  return submission.matched ? t("loot.already_lost", { matched: submission.matched }) : t("loot.no_match");
}

export function SubmissionRow({ submission }: { submission: LootSubmission }) {
  return (
    <ListRow
      id={<Text mono>{clock(submission.at)}</Text>}
      main={submission.lost ? <Text strong>{submission.objectives.join(", ")}</Text> : <Stack gap="sm">{submissionLines(submission).map((line) => <Text key={line}>{line}</Text>)}</Stack>}
      side={submission.lost ? <Badge tone="danger">{t("objective.lost")}</Badge> : undefined}
    />
  );
}

export function lootClosedText(state: AttackState | undefined, now: number): string | null {
  if (!state) return null;
  if (state.phase === "created" || state.phase === "starting") return t("loot.closed.not_started");
  if (state.phase === "ended") return null;
  if (state.ends_at && Date.parse(state.ends_at) <= now) return t("loot.closed.time_up");
  if (state.remaining.left === 0) return t("loot.closed.origins_spent");
  return null;
}

function useClock(ticking: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!ticking) return undefined;
    const timer = setInterval(() => setNow(Date.now()), PAST_LIMIT_CHECK_EVERY_MS);
    return () => clearInterval(timer);
  }, [ticking]);
  return now;
}

function LootForm({ round }: { round: number }) {
  const state = useAttackState(round);
  const loot = useAction("post", "/api/rounds/{round_id}/attack/loot/");
  const [text, setText] = useState("");
  const [unreadable, setUnreadable] = useState(false);
  const now = useClock(state.data?.phase === "running" && Boolean(state.data.ends_at));
  const closed = lootClosedText(state.data, now);
  const open = attackWritesOpen(state.data) && closed === null && state.data?.phase !== "ended";

  const submit = async () => {
    if (!text.trim()) return;
    const value = lootOf(text);
    setUnreadable(value === undefined);
    if (value === undefined) return;
    const said = await loot.run({ params: { round_id: round }, body: { value } });
    if (!said) return;
    if (said.lost || (said.matched ?? 0) > 0) setText("");
    remember(round, { at: new Date().toISOString(), lost: said.lost, objectives: fallenNames(said), matched: said.matched, refused: said.refused, blank: said.blank, blankUsernames: said.blank_usernames, rows: lootRows(value), checked: said.rows });
    if (said.lost) {
      state.reload();
      objectivesChanged(round);
      followNow(round);
    }
  };

  return (
    <Card pad="sm">
      <Form onSubmit={() => void submit()}>
        <TextArea mono rows={7} value={text} onValue={(typed) => { setText(typed); setUnreadable(false); }} label={t("pane.loot")} disabled={!open} />
        <FormActions>
          <Button tone="danger" small type="submit" busy={loot.busy} disabled={!open || !text.trim()}>{t("loot.submit")}</Button>
        </FormActions>
        {closed && <Text small>{closed}</Text>}
        {(unreadable || loot.error?.has("loot_format")) && <Text tone="danger" small>{t("error.loot_format")}</Text>}
        {!unreadable && loot.error && !loot.error.has("loot_format") && <ErrorNotice error={loot.error} />}
      </Form>
    </Card>
  );
}

export function Loot({ round, placement }: PaneProps) {
  const submissions = useSubmissions(round);
  useDockTitle(t("loot.title"));

  if (placement !== "main") {
    return (
      <AsideCard>
        <span>
          <Button small onClick={() => setHash("loot")}>{t("loot.open")}</Button>
        </span>
      </AsideCard>
    );
  }

  return (
    <Pane>
      <PaneColumn>
        <PaneSection title={t("loot.title")}>
          <Text small>{t("loot.lead")}</Text>
          <Text small>{t("r37.loot.table_lead")}</Text>
          <Stack gap="sm">
            <Text small>{t("r23.loot.json_lead")}</Text>
            {JSON_FORMATS.map((key) => <Text key={key} small mono>{t(key)}</Text>)}
          </Stack>
          <LootForm round={round} />
        </PaneSection>
        {submissions.length > 0 && (
          <PaneSection title={t("loot.results")}>
            <Card list>
              {submissions.map((submission, index) => <SubmissionRow key={`${submission.at}-${index}`} submission={submission} />)}
            </Card>
          </PaneSection>
        )}
      </PaneColumn>
    </Pane>
  );
}
