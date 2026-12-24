import { useEffect, useRef } from "preact/hooks";
import type { Schemas } from "../api/client";
import { useAction, useResource, useSession } from "../api/hooks";
import { watchRounds } from "../api/watch";
import type { PageProps } from "../routes";
import { AppPage } from "../shell/AppPage";
import { t } from "../strings";
import { Button, Card, CardHead, Code, ConfirmButton, CopyButton, ErrorNotice, KeyValue, Loading, Notice, PageBody, Row, Stack, Text } from "../ui";
import { wargameName } from "../wargame";

type Ssh = Schemas["Ssh"];
type RoundLine = Schemas["RoundLine"];

const KEY_FILE = "~/.ssh/cr-round";
const CONFIG_FILE = "~/.ssh/cr-round.conf";
const JUMP_ALIAS = "range-jump";
const BOX_ALIAS = "range-box";
const SOCKS_PORT = 1080;
const INTERFACE_NAME_MAX = 15;

export function profileFileName(user: string | undefined): string {
  const safe = (user ?? "").replace(/[^A-Za-z0-9_=+.-]/g, "");
  const name = `cr-${safe || "vpn"}`.slice(0, INTERFACE_NAME_MAX);
  return `${name}.conf`;
}

function saveText(name: string, text: string): void {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
  link.download = name;
  link.click();
  URL.revokeObjectURL(link.href);
}

function sshConfig(ssh: Ssh, round: number): string {
  return [
    `Host ${JUMP_ALIAS}`,
    `  HostName ${ssh.host}`,
    `  Port ${ssh.port}`,
    `  User ${ssh.user}`,
    `  IdentityFile ${KEY_FILE}`,
    "  IdentitiesOnly yes",
    "",
    `Host ${BOX_ALIAS}`,
    `  HostName ${ssh.target_host}`,
    `  User ${ssh.target_user}`,
    `  HostKeyAlias ${BOX_ALIAS}-${round}`,
    `  ProxyJump ${JUMP_ALIAS}`,
    `  IdentityFile ${KEY_FILE}`,
    "  IdentitiesOnly yes",
    `  DynamicForward ${SOCKS_PORT}`,
  ].join("\n");
}

function written(file: string, text: string): string[] {
  return [`cat > ${file} <<'END'`, text.trimEnd(), "END"];
}

export function sshCommand(ssh: Ssh, round: number): string {
  return [
    "mkdir -p ~/.ssh",
    ...written(KEY_FILE, ssh.private_key),
    `chmod 600 ${KEY_FILE}`,
    ...written(CONFIG_FILE, sshConfig(ssh, round)),
    `ssh -F ${CONFIG_FILE} ${BOX_ALIAS}`,
    "",
  ].join("\n");
}

function attackRound(lines: RoundLine[] | undefined, user: string | undefined): number | null {
  const playing = (lines ?? []).find((line) => line.phase === "running"
    && line.players.some((player) => player.side === "attack" && player.client === "human" && player.username === user));
  return playing ? playing.round : null;
}

function useProfileRead() {
  return useResource("/api/vpn/profile/", {});
}

function Profile({ shown, rounds }: { shown: ReturnType<typeof useProfileRead>; rounds: RoundLine[] | undefined }) {
  const session = useSession();
  const issue = useAction("post", "/api/vpn/profile/");
  const revoke = useAction("delete", "/api/vpn/profile/");
  const answered = useRef(false);
  if (!shown.loading) answered.current = true;
  const missing = answered.current && !shown.error && !shown.data;
  const issued = issue.data;
  const held = issued ?? shown.data;
  const over = rounds?.some((line) => line.round === shown.data?.attached_round && line.phase === "ended");
  const attached = over ? undefined : shown.data;

  const reissue = async () => {
    if (await issue.run()) shown.reload();
  };
  const drop = async () => {
    await revoke.run();
    issue.reset();
    shown.reload();
  };

  return (
    <Card pad="md">
      <CardHead title={t("access.vpn.title")} actions={<>
        {held
          ? <ConfirmButton tone="primary" small busy={issue.busy} confirm={t("access.vpn.reissue_confirm")} onConfirm={() => void reissue()}>
            {t("access.vpn.reissue")}
          </ConfirmButton>
          : <Button tone="primary" small busy={issue.busy} onClick={() => void reissue()}>{t("access.vpn.issue")}</Button>}
        {held && <ConfirmButton small busy={revoke.busy} confirm={t("access.vpn.revoke_confirm")} onConfirm={() => void drop()}>{t("access.vpn.revoke")}</ConfirmButton>}
      </>} />
      <Stack>
        {missing && !issued && <Text>{t("access.vpn.when")}</Text>}
        {held && !issued && <Text small>{t("access.vpn.replace_warning")}</Text>}
        {issue.error && <ErrorNotice error={issue.error} />}
        {revoke.error && <ErrorNotice error={revoke.error} />}
        {shown.error && <ErrorNotice error={shown.error} />}
        {!answered.current && !held && <Loading>{t("common.loading")}</Loading>}
        {issued && <>
          <Notice tone="warn">{t("access.vpn.once")}</Notice>
          <Row>
            <Button tone="primary" small onClick={() => saveText(profileFileName(session.me?.user), issued.profile)}>
              {t("access.vpn.download")}
            </Button>
          </Row>
          <Code wrap>{issued.profile}</Code>
        </>}
        {held && (!issued || attached?.attached_round) && <KeyValue items={[
          ...(issued ? [] : [
            [t("access.vpn.address"), <Text mono>{held.address}</Text>] as [string, preact.ComponentChild],
            [t("access.vpn.endpoint"), <Text mono>{held.endpoint}</Text>] as [string, preact.ComponentChild],
          ]),
          ...(attached?.attached_round ? [[t("access.vpn.attached"), t("round.name", { round: attached.attached_round })] as [string, string]] : []),
        ]} />}
        {attached && attached.targets.length > 0 && <>
          <Text>{t("access.vpn.targets")}</Text>
          <KeyValue items={attached.targets.map((target) => [wargameName(target.wargame), <Text mono>{target.url}</Text>])} />
        </>}
      </Stack>
    </Card>
  );
}

function SshSnippet({ round }: { round: number }) {
  const grant = useResource("/api/rounds/{round_id}/attack/terminal/", { params: { round_id: round } });
  return (
    <Card pad="md">
      <CardHead title={t("access.ssh.title")} meta={t("round.name", { round })} actions={grant.data?.ssh && <CopyButton tone="primary" text={sshCommand(grant.data.ssh, round)} />} />
      <Stack>
        {grant.error && <ErrorNotice error={grant.error} />}
        {!grant.data && !grant.error && <Loading>{t("common.loading")}</Loading>}
        {grant.data && !grant.data.ssh && <Text>{t("access.ssh.closed")}</Text>}
        {grant.data?.ssh && <>
          <Text>{t("access.ssh.use", { port: SOCKS_PORT })}</Text>
          <Code wrap>{sshCommand(grant.data.ssh, round)}</Code>
        </>}
      </Stack>
    </Card>
  );
}

function SshLater() {
  return (
    <Card pad="md">
      <CardHead title={t("access.ssh.title")} />
      <Text>{t("access.ssh.when")}</Text>
    </Card>
  );
}

export function Access(_props: PageProps) {
  const session = useSession();
  const mine = useResource("/api/rounds/", { query: { mine: true } });
  const profile = useProfileRead();
  useEffect(() => watchRounds(() => {
    mine.reload();
    profile.reload();
  }), [mine.reload, profile.reload]);
  const round = attackRound(mine.data, session.me?.user);
  const playingNone = mine.data?.every((line) => line.phase !== "running");
  return (
    <AppPage title={t("nav.access")} crumbs={[{ label: t("nav.access") }]}>
      <PageBody>
        <Stack>
          <Profile shown={profile} rounds={mine.data} />
          {round ? <SshSnippet round={round} /> : playingNone && <SshLater />}
        </Stack>
      </PageBody>
    </AppPage>
  );
}
