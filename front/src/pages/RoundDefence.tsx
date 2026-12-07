import { Console } from "../console/Console";
import { RoundHeader } from "../console/RoundHeader";
import { layouts } from "../layouts";
import { LimitWarningBanner } from "../panes/LimitWarning";
import type { PageProps } from "../routes";
import { t } from "../strings";
import { MatchupLoading, SandboxConsole, useSandbox } from "./RoundAttack";

export function RoundDefence({ params }: PageProps) {
  const round = Number(params.round);
  const sandbox = useSandbox(round);
  if (sandbox === undefined) return <MatchupLoading />;
  if (sandbox) return <SandboxConsole round={round} side="defence" />;
  return <Console spec={layouts.defence} round={round} title={t("page.defence")} header={<><RoundHeader round={round} side="defence" /><LimitWarningBanner round={round} /></>} />;
}
