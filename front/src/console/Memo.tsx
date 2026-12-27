import { useState } from "preact/hooks";
import { useRoundBrief } from "../panes/Brief";
import { objectiveCount, Objectives, useObjectives } from "../panes/Objectives";
import type { Side } from "../panes/types";
import { t } from "../strings";
import { ErrorNotice, Icon, Loading, Text, Written, type IconName } from "../ui";

export type MemoView = "closed" | "summary" | "body";

const VIEWS: MemoView[] = ["closed", "summary", "body"];

const MEMO_KEY = "cr.console.memo";

export function readMemoView(): MemoView {
  try {
    const held = globalThis.localStorage?.getItem(MEMO_KEY);
    return VIEWS.find((view) => view === held) ?? "summary";
  } catch {
    return "summary";
  }
}

function writeMemoView(view: MemoView): void {
  try {
    globalThis.localStorage?.setItem(MEMO_KEY, view);
  } catch {
    return;
  }
}

function MemoTool({ icon, label, onPress }: { icon: IconName; label: string; onPress: () => void }) {
  return (
    <button type="button" class="memo-tool" aria-label={label} title={label}
      onClick={(event) => { event.stopPropagation(); onPress(); }}>
      <Icon name={icon} size={16} />
    </button>
  );
}

export function Memo({ round, side }: { round: number; side: Side }) {
  const [view, setView] = useState<MemoView>(readMemoView);
  const { problem, address, error } = useRoundBrief(round, side);
  const objectives = useObjectives(round, side === "attack");
  const count = objectiveCount(objectives);
  const show = (next: MemoView) => {
    setView(next);
    writeMemoView(next);
  };
  const escape = (event: KeyboardEvent) => {
    if (event.key === "Escape") show("closed");
  };
  const waiting = error ? <ErrorNotice error={error} /> : <Loading>{t("common.loading")}</Loading>;
  const where = address ? <Text mono>{address}</Text> : null;
  const title = problem?.title ?? "";

  return (
    <div class="memo">
      {view === "summary" && (
        <div class="memo-card is-summary" role="group" aria-label={title || t("memo.open")} onClick={() => problem && show("body")} onKeyDown={escape}>
          <div class="memo-head">
            <b class="memo-title">{title}</b>
            <span class="memo-tools">
              {problem && <MemoTool icon="grow" label={t("memo.grow")} onPress={() => show("body")} />}
              <MemoTool icon="close" label={t("memo.close")} onPress={() => show("closed")} />
            </span>
          </div>
          {problem ? <>{problem.summary && <p class="memo-summary">{problem.summary}</p>}{where}</> : waiting}
          <Objectives lines={objectives} />
        </div>
      )}
      {view === "body" && (
        <div class="memo-card is-body" role="group" aria-label={title || t("memo.open")} onKeyDown={escape}>
          <div class="memo-head">
            <b class="memo-title">{title}</b>
            <span class="memo-tools">
              <MemoTool icon="shrink" label={t("memo.shrink")} onPress={() => show("summary")} />
              <MemoTool icon="close" label={t("memo.close")} onPress={() => show("closed")} />
            </span>
          </div>
          <div class="memo-scroll">
            {problem ? <>{where}<Written text={problem.body.trim() || problem.summary} /></> : waiting}
            <Objectives lines={objectives} />
          </div>
        </div>
      )}
      <div class="memo-foot">
        <button type="button" class={view === "closed" ? "memo-fab" : "memo-fab is-on"} aria-label={t("memo.open")} title={t("memo.open")}
          aria-expanded={view !== "closed"} onClick={() => show(view === "closed" ? "summary" : "closed")}>
          <Icon name="memo" size={24} />
        </button>
        {view === "closed" && count.total > 0 && <span class="memo-count">{t("memo.count", count)}</span>}
      </div>
    </div>
  );
}
