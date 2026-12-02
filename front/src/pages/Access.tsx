import type { Schemas } from "../api/client";
import { useAction, useResource, useSession } from "../api/hooks";
import type { PageProps } from "../routes";
import { AppPage } from "../shell/AppPage";
import { t, tFor } from "../strings";
import { Button, Card, CardHead, Code, ConfirmButton, ErrorNotice, KeyValue, Loading, Notice, PageBody, Row, Section, Stack, Text } from "../ui";

type Ssh = Schemas["Ssh"];
type RoundLine = Schemas["RoundLine"];

export const KEY_FILE = "~/.ssh/cr-round";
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

export function sshConfig(ssh: Ssh): string {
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
    `  ProxyJump ${JUMP_ALIAS}`,
    `  IdentityFile ${KEY_FILE}`,
    "  IdentitiesOnly yes",
    `  DynamicForward ${SOCKS_PORT}`,
    "",
  ].join("\n");
}

function attackRound(lines: RoundLine[] | undefined, user: string | undefined): number | null {
  const playing = (lines ?? []).find((line) => line.phase === "running"
    && line.players.some((player) => player.side === "attack" && player.client === "human" && player.username === user));
  return playing ? playing.round : null;
}

function Profile() {
  const session = useSession();
  const shown = useResource("/api/vpn/profile/", {});
  const issue = useAction("post", "/api/vpn/profile/");
  const revoke = useAction("delete", "/api/vpn/profile/");
  const missing = !shown.loading && !shown.error && !shown.data;
  const issued = issue.data;
  const held = issued ?? shown.data;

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
        <Text tone="muted">{t("access.vpn.lead")}</Text>
        {held && !issued && <Text tone="muted" small>{t("access.vpn.replace_warning")}</Text>}
        {issue.error && <ErrorNotice error={issue.error} />}
        {revoke.error && <ErrorNotice error={revoke.error} />}
        {shown.error && !missing && <ErrorNotice error={shown.error} />}
        {shown.loading && !held && <Loading>{t("common.loading")}</Loading>}
        {missing && !issued && <Text>{t("access.vpn.none")}</Text>}
        {issued && <>
          <Notice tone="warn">{t("access.vpn.once")}</Notice>
          <Row>
            <Button tone="primary" small onClick={() => saveText(profileFileName(session.me?.user), issued.profile)}>
              {t("access.vpn.download")}
            </Button>
          </Row>
          <Code wrap>{issued.profile}</Code>
        </>}
        {held && <KeyValue items={[
          [t("access.vpn.address"), <Text mono>{held.address}</Text>],
          [t("access.vpn.endpoint"), <Text mono>{held.endpoint}</Text>],
          [t("access.vpn.attached"), held.attached_round ? t("round.name", { round: held.attached_round }) : t("access.vpn.detached")],
        ]} />}
        {held && held.targets.length > 0 && <>
          <Text>{t("access.vpn.targets")}</Text>
          <KeyValue items={held.targets.map((target) => [tFor("wargame", target.wargame), <Text mono>{target.url}</Text>])} />
        </>}
      </Stack>
    </Card>
  );
}

function SshSnippet({ round }: { round: number }) {
  const grant = useResource("/api/rounds/{round_id}/attack/terminal/", { params: { round_id: round } });
  return (
    <Card pad="md">
      <CardHead title={t("access.ssh.title")} meta={t("round.name", { round })} />
      <Stack>
        {grant.error && <ErrorNotice error={grant.error} />}
        {!grant.data && !grant.error && <Loading>{t("common.loading")}</Loading>}
        {grant.data && !grant.data.ssh && <Text tone="muted">{t("access.ssh.closed")}</Text>}
        {grant.data?.ssh && <>
          <Text>{t("access.ssh.key", { file: KEY_FILE })}</Text>
          <Code wrap>{grant.data.ssh.private_key}</Code>
          <Text>{t("access.ssh.config")}</Text>
          <Code wrap>{sshConfig(grant.data.ssh)}</Code>
          <Text tone="muted">{t("access.ssh.use", { alias: BOX_ALIAS, port: SOCKS_PORT })}</Text>
        </>}
      </Stack>
    </Card>
  );
}

export function Access(_props: PageProps) {
  const session = useSession();
  const mine = useResource("/api/rounds/", { query: { mine: true } });
  const round = attackRound(mine.data, session.me?.user);
  return (
    <AppPage title={t("page.access")} crumbs={[{ label: t("page.access") }]}>
      <PageBody>
        <Section title={t("page.access")} sub={t("access.lead")}>
          <Stack>
            <Profile />
            {round
              ? <SshSnippet round={round} />
              : <Card pad="md"><CardHead title={t("access.ssh.title")} /><Text tone="muted">{t("access.ssh.none")}</Text></Card>}
          </Stack>
        </Section>
      </PageBody>
    </AppPage>
  );
}
