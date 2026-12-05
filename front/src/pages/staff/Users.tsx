import { useState } from "preact/hooks";
import type { Schemas } from "../../api/client";
import { useResource, useRowAction, useSession } from "../../api/hooks";
import { clock, count, day } from "../../format";
import type { PageProps } from "../../routes";
import { AppPage } from "../../shell/AppPage";
import { errorText, t, tFor, type StringKey } from "../../strings";
import { Badge, Button, Card, ConfirmButton, CardHead, ErrorNotice, Loading, PageBody, Row, Section, Stack, Table, Text, type BadgeTone, type Column, RowActions, IdentityCell } from "../../ui";

type Account = Schemas["Account"];
type Block = Schemas["Block"];
type Standing = "pending" | "active" | "disabled";

export const RESET_COLUMN_WIDTH = "16rem";
export const MANAGE_COLUMN_WIDTH = "17rem";

export function standingOf(account: Account): Standing {
  if (account.approved) return "active";
  return account.disabled ? "disabled" : "pending";
}

interface StandingSection {
  standing: Standing;
  title: StringKey;
  tone: BadgeTone;
  columns: Array<"account" | "email" | "role" | "joined" | "approve" | "enable" | "reset" | "disable">;
}

const SECTIONS: StandingSection[] = [
  { standing: "pending", title: "users.pending", tone: "warn", columns: ["account", "email", "joined", "approve"] },
  { standing: "active", title: "users.active", tone: "neutral", columns: ["account", "email", "role", "joined", "reset", "disable"] },
  { standing: "disabled", title: "users.disabled", tone: "neutral", columns: ["account", "email", "role", "joined", "enable"] },
];

function roleBadge(account: Account) {
  return (
    <Badge tone={account.is_staff ? "info" : "neutral"}>
      {t(account.is_staff ? "users.role.staff" : "users.role.learner")}
    </Badge>
  );
}

function AccountsCard({ section, accounts, onChanged, onRemoved }: { section: StandingSection; accounts: Account[]; onChanged: (account: Account) => void; onRemoved: (username: string) => void }) {
  const remove = useRowAction<string, "delete", "/api/staff/users/{username}/">("delete", "/api/staff/users/{username}/");
  const removeFor = (account: Account) => void remove.run(account.username, { params: { username: account.username } }).then((said) => said.ok && onRemoved(account.username));
  const approve = useRowAction<string, "post", "/api/staff/users/{username}/approve/">("post", "/api/staff/users/{username}/approve/");
  const disable = useRowAction<string, "post", "/api/staff/users/{username}/disable/">("post", "/api/staff/users/{username}/disable/");
  const reset = useRowAction<string, "post", "/api/staff/users/{username}/password/">("post", "/api/staff/users/{username}/password/");
  const [issued, setIssued] = useState<Record<string, string>>({});
  const resetFor = async (account: Account) => {
    const said = await reset.run(account.username, { params: { username: account.username } });
    if (said.data) setIssued((was) => ({ ...was, [account.username]: said.data!.temporary_password }));
  };
  const { me } = useSession();
  const settled = (said: { data?: Account }) => said.data && onChanged(said.data);
  const deleteButton = (account: Account) => (
    <ConfirmButton tone="danger" small busy={remove.busyFor(account.username)} confirm={t("users.delete_confirm")}
      warning={t("users.delete_warning", { username: account.username })} onConfirm={() => removeFor(account)}>
      {t("users.delete")}
    </ConfirmButton>
  );
  const every: Record<StandingSection["columns"][number], Column<Account>> = {
    account: { key: "account", label: t("users.col.account"), cell: (account) => <IdentityCell name={account.username} /> },
    email: { key: "email", label: t("users.col.email"), cell: (account) => <Text cut>{account.email}</Text> },
    role: { key: "role", label: t("users.col.role"), cell: (account) => roleBadge(account) },
    joined: { key: "joined", label: t("users.col.joined"), kind: "nowrap", cell: (account) => <Text>{day(account.joined)}</Text> },
    approve: {
      key: "approve", label: "", kind: "end",
      cell: (account) => {
        const failed = approve.errorFor(account.username) ?? remove.errorFor(account.username);
        return (
          <RowActions error={failed && errorText(failed)}>
            <Button tone="primary" small busy={approve.busyFor(account.username)}
              onClick={() => void approve.run(account.username, { params: { username: account.username } }).then(settled)}>
              {t("users.approve")}
            </Button>
            <ConfirmButton small busy={remove.busyFor(account.username)} confirm={t("users.reject_confirm")}
              onConfirm={() => removeFor(account)}>
              {t("users.reject")}
            </ConfirmButton>
          </RowActions>
        );
      },
    },
    enable: {
      key: "enable", label: "", kind: "end", width: MANAGE_COLUMN_WIDTH,
      cell: (account) => {
        const failed = approve.errorFor(account.username) ?? remove.errorFor(account.username);
        return (
          <RowActions error={failed && errorText(failed)}>
            <Button small busy={approve.busyFor(account.username)}
              onClick={() => void approve.run(account.username, { params: { username: account.username } }).then(settled)}>
              {t("users.enable")}
            </Button>
            {deleteButton(account)}
          </RowActions>
        );
      },
    },
    reset: {
      key: "reset", label: t("users.col.password"), kind: "nowrap", width: RESET_COLUMN_WIDTH,
      cell: (account) => account.is_staff ? null : issued[account.username] ? <Text mono tone="heading">{issued[account.username]}</Text> : (
        <RowActions error={reset.errorFor(account.username) && errorText(reset.errorFor(account.username))}>
          <ConfirmButton small busy={reset.busyFor(account.username)} confirm={t("users.reset_confirm")}
            onConfirm={() => void resetFor(account)}>
            {t("users.reset")}
          </ConfirmButton>
        </RowActions>
      ),
    },
    disable: {
      key: "disable", label: "", kind: "end", width: MANAGE_COLUMN_WIDTH,
      cell: (account) => {
        if (account.username === me?.user) return <Text>{t("users.self")}</Text>;
        const failed = disable.errorFor(account.username) ?? remove.errorFor(account.username);
        return (
          <RowActions error={failed && errorText(failed)}>
            <ConfirmButton small busy={disable.busyFor(account.username)} confirm={t("users.disable_confirm")}
              onConfirm={() => void disable.run(account.username, { params: { username: account.username } }).then(settled)}>
              {t("users.disable")}
            </ConfirmButton>
            {deleteButton(account)}
          </RowActions>
        );
      },
    },
  };
  return (
    <Card>
      <CardHead title={t(section.title)} meta={<Badge tone={section.tone}>{count(accounts.length)}</Badge>} />
      <Table variant="grid" columns={section.columns.map((name) => every[name])} rows={accounts} rowKey={(account) => account.username}
        />
    </Card>
  );
}

function BlocksCard() {
  const blocks = useResource("/api/staff/blocks/", {});
  const unblock = useRowAction<number, "delete", "/api/staff/blocks/{block_id}/">("delete", "/api/staff/blocks/{block_id}/");
  const lift = async (block: Block) => {
    const said = await unblock.run(block.id, { params: { block_id: block.id } });
    if (said.ok && blocks.data) blocks.setData(blocks.data.filter((one) => one.id !== block.id));
  };
  const columns: Column<Block>[] = [
    {
      key: "what", label: t("users.col.blocked"), kind: "nowrap",
      cell: (block) => (
        <Row>
          <Badge tone="danger">{tFor("users.block", block.kind)}</Badge>
          <Text mono tone="heading" cut>{block.value}</Text>
        </Row>
      ),
    },
    { key: "username", label: t("users.col.target"), cell: (block) => block.username },
    { key: "failures", label: t("users.col.failures"), kind: "num", cell: (block) => count(block.failures) },
    { key: "until", label: t("users.col.until"), kind: "mono", cell: (block) => <Text>{clock(block.until)}</Text> },
    {
      key: "unblock", label: "", kind: "end",
      cell: (block) => (
        <RowActions error={unblock.errorFor(block.id) && errorText(unblock.errorFor(block.id))}>
          <Button small busy={unblock.busyFor(block.id)} onClick={() => void lift(block)}>{t("users.unblock")}</Button>
        </RowActions>
      ),
    },
  ];
  if (blocks.data && !blocks.data.length) return null;
  return (
    <Card>
      <CardHead title={t("users.blocks")} meta={blocks.data && <Badge tone="danger">{count(blocks.data.length)}</Badge>} />
      {blocks.error ? <ErrorNotice error={blocks.error} /> : !blocks.data ? <Loading>{t("common.loading")}</Loading> : (
        <Table variant="grid" columns={columns} rows={blocks.data} rowKey={(block) => block.id}
          />
      )}
    </Card>
  );
}

export function Users(_props: PageProps) {
  const users = useResource("/api/staff/users/", {});
  const changed = (account: Account) => users.data && users.setData(users.data.map((one) => (one.username === account.username ? account : one)));
  const removed = (username: string) => users.data && users.setData(users.data.filter((one) => one.username !== username));
  const of = (standing: Standing) => (users.data ?? []).filter((account) => standingOf(account) === standing);
  const shown = SECTIONS.filter((section) => section.standing === "active" || of(section.standing).length > 0);
  return (
    <AppPage title={t("page.staff.users")} crumbs={[{ label: t("page.staff.users") }]}>
      <PageBody>
        <Section title={t("users.title")} large>
          {users.error ? <ErrorNotice error={users.error} /> : !users.data ? <Loading>{t("common.loading")}</Loading> : (
            <Stack>
              {shown.map((section) => <AccountsCard key={section.standing} section={section} accounts={of(section.standing)} onChanged={changed} onRemoved={removed} />)}
              <BlocksCard />
            </Stack>
          )}
        </Section>
      </PageBody>
    </AppPage>
  );
}
