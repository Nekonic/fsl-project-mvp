import { useAction, useResource } from "../api/hooks";
import type { Schemas } from "../api/client";
import { caseLabel } from "../format";
import { t, tFor } from "../strings";
import { useDockTitle } from "../console/dockTitle";
import { AsideCard, Badge, Button, ErrorNotice, Loading, Pane, RowLine, Text } from "../ui";
import { attackWritesOpen, useAttackState } from "./Origins";
import type { PaneProps } from "./types";

type CaseEntry = Schemas["CaseEntry"];
type LastFired = NonNullable<CaseEntry["last"]>;

const REFUSED_STATUSES = [400, 403];
const CASE_EVENTS = ["action.sent", "tool.started", "tool.ended", "round.started"];

export function FiredState({ fired, refused }: { fired: LastFired; refused: number[] }) {
  if (fired.run !== null && fired.running) return <Badge tone="info">{t("cases.tool_started")}</Badge>;
  if (fired.run !== null && fired.stopped_by) {
    return <Text tiny tone="danger">{tFor("cases.tool_stopped", fired.stopped_by, { code: String(fired.exit_code ?? "-") }, "cases.tool_exit")}</Text>;
  }
  if (fired.run !== null) {
    return fired.exit_code === 0
      ? <Text tiny tone="ok">{t("cases.tool_ended")}</Text>
      : <Text tiny tone="danger">{t("cases.tool_exit", { code: String(fired.exit_code ?? "-") })}</Text>;
  }
  if (fired.status === null) return <Text tiny>{t("cases.sent")}</Text>;
  return <Text tiny mono tone={refused.includes(fired.status) ? "danger" : "ok"}>{fired.status}</Text>;
}

function CaseRow({ entry, round, open, refused, onFired }: { entry: CaseEntry; round: number; open: boolean; refused: number[]; onFired: () => void }) {
  const fire = useAction("post", "/api/rounds/{round_id}/attack/cases/");
  const shoot = async () => {
    if (await fire.run({ params: { round_id: round }, body: { case: entry.case } })) onFired();
  };
  return (
    <>
      <RowLine>
        <span>
          <Text tiny tone="heading">{caseLabel(entry)}</Text>
          {entry.last && <> <FiredState fired={entry.last} refused={refused} /></>}
        </span>
        <Button small busy={fire.busy} disabled={!open} onClick={() => void shoot()}>
          {t("cases.fire")}
        </Button>
      </RowLine>
      {fire.error && <ErrorNotice error={fire.error} />}
    </>
  );
}

export function AttackCases({ round, placement }: PaneProps) {
  const cases = useResource("/api/rounds/{round_id}/attack/cases/", { params: { round_id: round } }, { refreshOn: { round, kinds: CASE_EVENTS } });
  const state = useAttackState(round);
  const declared = (cases.data ?? []).filter((entry) => entry.malicious);
  const open = attackWritesOpen(state.data);

  const body = !cases.data
    ? cases.error ? <ErrorNotice error={cases.error} /> : <Loading>{t("common.loading")}</Loading>
    : declared.length === 0
      ? null
      : declared.map((entry) => <CaseRow key={entry.case} entry={entry} round={round} open={open} refused={REFUSED_STATUSES} onFired={cases.reload} />);

  useDockTitle(t("pane.cases"), undefined, Boolean(cases.data) && declared.length === 0);
  if (placement === "main") {
    return <Pane title={t("pane.cases")}>{body}</Pane>;
  }
  return <AsideCard>{body}</AsideCard>;
}
