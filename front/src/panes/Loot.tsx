import { useEffect, useState } from "preact/hooks";
import { useServerNow } from "../api/serverClock";
import { useAction } from "../api/hooks";
import type { Schemas } from "../api/client";
import { clock } from "../format";
import { t } from "../strings";
import { Button, Card, ErrorNotice, Form, FormActions, ListRow, Pane, PaneSection, Stack, Text, TextArea, PaneColumn } from "../ui";
import { PAST_LIMIT_CHECK_EVERY_MS } from "../console/RoundHeader";
import { attackWritesOpen, useAttackState, type AttackState } from "./Origins";
import type { PaneProps } from "./types";

type CheckedRow = Schemas["LootRow"];

interface LootSubmission {
  at: string;
  lost: boolean;
  objectives: string[];
  rows: CheckedRow[];
}

const submitted = new Map<number, LootSubmission[]>();
const watchers = new Set<() => void>();

export function forgetSubmittedLoot(): void {
  submitted.clear();
  watchers.clear();
}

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

function lootOf(text: string): unknown {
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

function checkedLines(checked: CheckedRow[]): string[] {
  const named = (verdict: CheckedRow["verdict"]) => checked.filter((row) => row.verdict === verdict);
  const blankNames = named("blank_username").length;
  const blankHashes = named("blank_hash");
  const wrong = named("wrong");
  const unchecked = named("unchecked").length;
  const matched = named("matched").length;
  const lines: string[] = [];
  if (blankNames) lines.push(t("loot.blank_usernames_short", { count: blankNames }));
  if (blankHashes.length) lines.push(t("loot.blank_rows", { names: blankHashes.map((row) => row.username).join(", ") }));
  if (unchecked) lines.push(t("loot.unchecked_count", { count: unchecked }));
  if (wrong.length) lines.push(matched ? t("loot.wrong_count", { count: wrong.length }) : t("loot.wrong_rows", { names: wrong.map((row) => row.username).join(", ") }));
  if (matched) lines.push(t("loot.already_lost", { matched }));
  return lines;
}

function fallenNames(said: { objective: { name: string } | null; objectives?: Array<{ name: string }> }): string[] {
  if (said.objectives?.length) return said.objectives.map((objective) => objective.name);
  return said.objective ? [said.objective.name] : [];
}

function SubmissionRow({ submission }: { submission: LootSubmission }) {
  return (
    <ListRow
      id={<Text mono>{clock(submission.at)}</Text>}
      main={submission.lost ? <Text strong>{submission.objectives.join(", ")}</Text> : <Stack gap="sm">{checkedLines(submission.rows).map((line) => <Text key={line}>{line}</Text>)}</Stack>}
      side={submission.lost ? <Text tone="danger" strong>{t("objective.lost")}</Text> : undefined}
    />
  );
}

function lootClosedText(state: AttackState | undefined, now: number): string | null {
  if (!state) return null;
  if (state.phase === "created" || state.phase === "starting") return t("loot.closed.not_started");
  if (state.phase === "ended") return null;
  if (state.ends_at && Date.parse(state.ends_at) <= now) return t("loot.closed.time_up");
  if (state.remaining.left === 0) return t("loot.closed.origins_spent");
  return null;
}

function LootForm({ round }: { round: number }) {
  const state = useAttackState(round);
  const loot = useAction("post", "/api/rounds/{round_id}/attack/loot/");
  const [text, setText] = useState("");
  const [unreadable, setUnreadable] = useState(false);
  const now = useServerNow(state.data?.phase === "running" && Boolean(state.data.ends_at), PAST_LIMIT_CHECK_EVERY_MS);
  const closed = lootClosedText(state.data, now);
  const open = attackWritesOpen(state.data) && closed === null && state.data?.phase !== "ended";

  const submit = async () => {
    if (!text.trim()) return;
    const value = lootOf(text);
    setText("");
    setUnreadable(value === undefined);
    if (value === undefined) return;
    const said = await loot.run({ params: { round_id: round }, body: { value } });
    if (!said) return;
    remember(round, { at: new Date().toISOString(), lost: said.lost, objectives: fallenNames(said), rows: said.rows ?? [] });
    if (said.lost) state.reload();
  };

  return (
    <Card pad="sm">
      <Form onSubmit={() => void submit()}>
        <TextArea mono rows={7} value={text} onValue={(typed) => { setText(typed); setUnreadable(false); }} label={t("pane.loot")} disabled={!open} />
        <FormActions>
          <Button tone="danger" small type="submit" busy={loot.busy} disabled={!open || !text.trim()}>{t("loot.submit")}</Button>
        </FormActions>
        {closed && <Text small>{closed}</Text>}
        {!unreadable && loot.error?.has("loot_not_accounts") && <Text tone="danger" small>{t("error.loot_not_accounts")}</Text>}
        {(unreadable || loot.error?.has("loot_format")) && <Text tone="danger" small>{t("error.loot_format")}</Text>}
        {!unreadable && loot.error && !loot.error.has("loot_format") && !loot.error.has("loot_not_accounts") && <ErrorNotice error={loot.error} />}
      </Form>
    </Card>
  );
}

export function Loot({ round }: PaneProps) {
  const submissions = useSubmissions(round);

  return (
    <Pane>
      <PaneColumn>
        <PaneSection title={t("loot.title")}>
          <Text small>{t("loot.lead")}</Text>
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
