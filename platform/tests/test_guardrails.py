import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    loader = SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    sys.modules[name] = module
    loader.exec_module(module)
    return module


orders = load("cr_orders_check", ROOT / "bin/orders-check")
facts = load("cr_facts", ROOT / "bin/facts")
reply = load("cr_reply_check", ROOT / ".claude/hooks/reply-check.py")
release = load("cr_release_check", ROOT / "bin/release-check")

ORDERS = """| # | 지시 (사용자 말) | 날짜 | 상태 | 근거 / 남은 일 | 검사 | 미확인 |
|---|---|---|---|---|---|---|
| 1 | done and true | 11-28 | 끝남 | x | fast `true` | nothing |
| 2 | done but false | 11-28 | 끝남 | x | fast `echo a \\| grep -q b` | the rest |
| 3 | done, slow | 11-28 | 끝남 | x | `true` | |
| 4 | done, no check | 11-28 | 끝남 | x | | |
| 5 | still going | 11-28 | 진행 | x | fast `false` | |
"""


def test_an_orders_row_reads_its_check_its_speed_and_what_it_does_not_see():
    read = orders.orders_in(ORDERS)

    assert [(order.number, order.state, order.check, order.fast) for order in read] == [
        ("1", "끝남", "true", True), ("2", "끝남", "echo a | grep -q b", True), ("3", "끝남", "true", False),
        ("4", "끝남", "", False), ("5", "진행", "false", True),
    ]
    assert read[1].unseen == "the rest"


def test_a_done_row_whose_check_fails_or_is_missing_is_a_defect_and_open_rows_are_not_run():
    outcomes = {outcome.order.number: outcome for outcome in orders.check_all(orders.orders_in(ORDERS), fast_only=True)}

    assert {number: outcome.result for number, outcome in outcomes.items()} == {
        "1": "pass", "2": "fail", "3": "건너뜀 (fast 아님)", "4": "검사 없음"}
    assert [number for number, outcome in outcomes.items() if outcome.defect] == ["2", "4"]


def test_orders_check_exits_one_on_a_defect(tmp_path):
    written = tmp_path / "user-orders.md"
    written.write_text(ORDERS, encoding="utf-8")
    argv = ["--fast", "--orders", str(written), "--archive", str(tmp_path / "none.md")]

    assert orders.main(argv) == 1
    written.write_text(ORDERS.splitlines()[0] + "\n|---|\n| 1 | a | b | 끝남 | c | fast `true` | d |\n", encoding="utf-8")
    assert orders.main(argv) == 0


def test_orders_check_runs_the_done_rows_of_the_archive_too(tmp_path):
    ledger, archive = tmp_path / "user-orders.md", tmp_path / "user-orders-archive.md"
    header = ORDERS.splitlines()[0] + "\n|---|\n"
    ledger.write_text(header + "| 7 | open | 12-21 | 남음 | c | fast `false` | d |\n", encoding="utf-8")
    archive.write_text(header + "| 8 | archived | 12-01 | 끝남 | c | fast `false` | d |\n", encoding="utf-8")
    argv = ["--fast", "--orders", str(ledger), "--archive", str(archive)]

    assert orders.main(argv) == 1
    archive.write_text(header + "| 8 | archived | 12-01 | 끝남 | c | fast `true` | d |\n", encoding="utf-8")
    assert orders.main(argv) == 0
    archive.unlink()
    assert orders.main(argv) == 0


def test_a_check_reads_origin_dev_as_the_commit_it_is_given_and_one_that_failed_before_is_not_counted(tmp_path,
                                                                                                    monkeypatch):
    def git(*arguments):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *arguments], cwd=tmp_path,
                              check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    (tmp_path / "marker").write_text("kept\n")
    git("add", "-A")
    git("commit", "-qm", "one")
    before = git("rev-parse", "HEAD")
    (tmp_path / "marker").write_text("gone\n")
    git("commit", "-qam", "two")
    after = git("rev-parse", "HEAD")
    monkeypatch.setattr(orders, "ROOT", tmp_path)
    row = orders.Order("1", "marker", "끝남", "git show origin/dev:marker | grep -q kept", True, "")
    never = orders.Order("2", "never", "끝남", "false", True, "")

    assert orders.checked(row, 5, before).result == "pass" and orders.checked(row, 5, after).result == "fail"
    found = {outcome.order.number: outcome.result for outcome in orders.check_all([row, never], True, after, before)}
    assert found == {"1": "fail", "2": orders.BROKEN_BEFORE}
    assert [outcome.order.number for outcome in orders.check_all([row, never], True, after, before)
            if outcome.defect] == ["1"]


def two_commits(repository):
    def git(*arguments):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *arguments], cwd=repository,
                              check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    (repository / "marker").write_text("kept\n")
    git("add", "-A")
    git("commit", "-qm", "one")
    before = git("rev-parse", "HEAD")
    (repository / "marker").write_text("gone\n")
    git("commit", "-qam", "two")
    return before, git("rev-parse", "HEAD"), git


def test_a_check_reading_the_checkout_s_working_tree_is_refused_even_from_another_worktree(tmp_path, monkeypatch):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    before, after, git = two_commits(checkout)
    git("worktree", "add", "-q", "--detach", str(tmp_path / "scratch"), after)
    monkeypatch.setattr(orders, "ROOT", tmp_path / "scratch")
    monkeypatch.setattr(orders, "GONE_AFTER_REBOOT", re.compile(r"(?!)"))

    for check in (f"cd {checkout} && grep -q gone marker", f"grep -q gone {checkout}/marker",
                  f"cd {checkout}/ && true"):
        outcome = orders.checked(orders.Order("1", "demo", "끝남", check, True, ""), 5, before)
        assert outcome.result == "fail" and outcome.defect and "작업 트리" in outcome.detail, check
    for check in ("git show origin/dev:marker | grep -q kept", f"git -C {checkout} show origin/dev:marker | grep -q kept",
                  f"test -d {checkout}-other || true"):
        assert orders.checked(orders.Order("1", "demo", "끝남", check, True, ""), 5, before).result == "pass", check

    refused = [orders.Order(str(number), "demo", "끝남", check, True, "") for number, check in enumerate((
        f"grep -q kept {checkout}/marker", "test -s ~/.cache/fsl-work/pvp-check/w1/checks.json"), start=1)]
    compared = orders.check_all(refused, True, after, before)
    assert [(outcome.result, outcome.defect) for outcome in compared] == [(orders.NOT_COMPARED, False)] * 2


def test_a_row_that_runs_out_of_time_is_not_compared_and_never_passes_as_broken_before(tmp_path, monkeypatch, capsys):
    before, after, _ = two_commits(tmp_path)
    monkeypatch.setattr(orders, "ROOT", tmp_path)
    monkeypatch.setattr(orders, "FAST_BUDGET_SECONDS", 3.0)
    hung = orders.Order("1", "hung", "끝남", "sleep 30", True, "")
    slow_break = orders.Order("2", "broken by the push, 0.8 s", "끝남",
                              "sleep 0.8 && git show origin/dev:marker | grep -q kept", True, "")
    hung_before = orders.Order("3", "fails now, hangs before", "끝남",
                               "git show origin/dev:marker | grep -q gone && exit 1; sleep 30", True, "")

    found = {outcome.order.number: outcome for outcome in orders.check_all([hung, slow_break, hung_before], True,
                                                                           after, before)}
    assert {number: outcome.result for number, outcome in found.items()} == {
        "1": orders.NOT_COMPARED, "2": "fail", "3": orders.NOT_COMPARED}
    assert [number for number, outcome in found.items() if outcome.defect] == ["2"]
    assert orders.checked(hung, 0.2).defect, "without --against a check that did not finish still fails the run"

    header = ORDERS.splitlines()[0] + "\n|---|\n"
    (tmp_path / "rows.md").write_text(header + "| 1 | hung | 12-21 | 끝남 | c | fast `sleep 30` | d |\n"
                                      "| 4 | fine | 12-21 | 끝남 | c | fast `true` | d |\n", encoding="utf-8")
    argv = ["--fast", "--orders", str(tmp_path / "rows.md"), "--archive", str(tmp_path / "none.md")]
    assert orders.main(argv + ["--rev", after, "--against", before]) == orders.NOT_COMPARED_EXIT
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert "비교 못 함 1건" in last and last.endswith("#1")
    assert orders.main(argv) == 1


def test_a_check_reading_the_pvp_check_files_is_refused():
    order = orders.Order("1", "demo", "끝남", "test -s ~/.cache/fsl-work/pvp-check/w1/checks.json", True, "")
    outcome = orders.checked(order, 5)

    assert outcome.result == "fail" and outcome.defect and "pvp-check" in outcome.detail


def test_a_check_reading_a_file_that_a_reboot_removes_is_refused():
    for check in ("test -s /tmp/claude-1000/s/x/scratchpad/out.txt", "grep -q ok /tmp/run.log",
                  "test -f $TMPDIR/x", "cat /run/user/1000/x"):
        outcome = orders.checked(orders.Order("1", "demo", "끝남", check, True, ""), 5)
        assert outcome.result == "fail" and outcome.defect and "재부팅" in outcome.detail, check
    kept = orders.checked(orders.Order("1", "demo", "끝남", "git grep -q tmpfs origin/dev -- README.md || true", True,
                                       ""), 5)
    assert "재부팅" not in (kept.detail or "")


STATE = """# State

## Where things stand

- Not backlog: anything here.

## Next steps, in order

1. **External learners** (the user, 2026-11-25: "마지막 작업"): open the ports.
2. **Gate 2**: a review round.

## Known gaps

What is left:

- Kibana is English. 사용자 11-30: "나중에"
- The jump key changes on every rebuild.

## Tried and thrown away

- Django.
"""


def test_a_backlog_item_without_a_quoted_user_deferral_is_listed():
    items = release.backlog_items(STATE)

    assert [item.splitlines()[0][:12] for item in release.undeferred(items)] == ["2. **Gate 2*", "- The jump k"]
    assert len(items) == 4


def test_the_state_file_s_backlog_holds_no_standing_pointer_that_refuses_every_tag():
    items = release.backlog_items(release.at("", release.STATE))

    assert [item for item in items if "`release` skill" in item] == [], (
        "the pointer to the release skill sat under Next steps, so the gate counted it as open work and "
        "refused every tag")


def test_a_release_record_names_its_tag_its_commit_and_every_step():
    commit = "a" * 40
    record = f"tag: v1.2.3\ncommit: {commit}\n" + "".join(f"- [x] {step}: done\n" for step in release.STEPS)

    assert release.record_problems(record, "v1.2.3", commit) == []
    assert release.record_problems(record, "v1.2.4", commit) == ["the record has no line 'tag: v1.2.4'"]
    assert release.record_problems(record, "v1.2.3", "b" * 40) == [
        "the record names another commit than the one the tag points at"]
    assert release.record_problems(record.replace("- [x] docs-review: done\n", "- [ ] docs-review:\n"), "v1.2.3",
                                   commit) == ["the record has no '- [x] docs-review: <evidence>' line"]


def test_an_open_order_row_blocks_a_tag_until_it_quotes_the_users_deferral():
    ledger = ORDERS + (
        '| 6 | not started | 12-06 | 남음 | 사용자 12-06 "이거 해줘" | | |\n'
        '| 7 | put off | 12-06 | 남음 | 미룸: 사용자 12-06 "이건 다음 버전에" | | |\n'
        '| 8 | put off, curly | 12-06 | 진행 | 미룸: 사용자 12-06 “나중에 해” | | |\n'
        '| 9 | blocked | 12-06 | 막힘 | x | | |\n')
    checker = release.orders_check()

    assert release.open_orders_undeferred(checker, ledger) == [("5", "still going"), ("6", "not started")]
    problems = release.problems_of("v1.0.0", Path("/nonexistent"), "", ledger, "")
    assert [p for p in problems if p.startswith("user-orders")] == [
        "user-orders #5 is open without '미룸: 사용자 MM-DD \"<quote>\"': still going",
        "user-orders #6 is open without '미룸: 사용자 MM-DD \"<quote>\"': not started"]


def test_a_version_tag_push_without_its_release_record_is_refused(tmp_path):
    (tmp_path / "user-orders.md").write_text(ORDERS, encoding="utf-8")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    done = subprocess.run([str(ROOT / ".githooks/pre-push"), "origin", "unused"], cwd=ROOT, text=True,
                          input=f"refs/tags/v9.9.9 {head} refs/tags/v9.9.9 {'0' * 40}\n", capture_output=True,
                          timeout=60, env={**os.environ, "CR_WORK_DIR": str(tmp_path)})

    assert done.returncode == 1 and "no release record" in done.stdout


def full_record(tag, commit):
    return f"tag: {tag}\ncommit: {commit}\n" + "".join(f"- [x] {step}: done\n" for step in release.STEPS)


def test_a_tag_checked_where_no_ledger_exists_still_reads_the_backlog_and_says_the_open_rows_were_not_checked(
        tmp_path, monkeypatch, capsys):
    record = tmp_path / "release-v1.2.3.md"
    record.write_text(full_record("v1.2.3", "a" * 40), encoding="utf-8")
    argv = ["v1.2.3", "--record", str(record), "--orders", str(tmp_path / "no-ledger" / "user-orders.md")]
    monkeypatch.setattr(release, "at", lambda rev, path: '## Known gaps\n\n- Kibana is English. 사용자 11-30: "나중에"\n')

    assert release.main(argv) == 0, (
        "an operator who took over the repo without the building session's ~/.cache/fsl-work could not tag")
    assert "were not checked" in capsys.readouterr().out
    monkeypatch.setattr(release, "at", lambda rev, path: "## Known gaps\n\n- The jump key changes on every rebuild.\n")
    assert release.main(argv) == 1, "the backlog the repo holds is read with or without the ledger"


def test_a_version_tag_push_finds_its_release_record_in_the_repository_s_git_directory_not_the_home(tmp_path):
    work, home = tmp_path / "work", tmp_path / "home"
    work.mkdir()
    home.mkdir()

    def git(*arguments):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *arguments], cwd=work,
                              check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    for path in (".githooks/pre-push", "bin/release-check", "bin/orders-check"):
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        (work / path).write_bytes((ROOT / path).read_bytes())
        (work / path).chmod(0o755)
    (work / "docs").mkdir()
    (work / "docs/STATE.md").write_text('# State\n\n## Known gaps\n\n- Kibana is English. 사용자 11-30: "나중에"\n',
                                        encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "one")
    commit = git("rev-parse", "HEAD")
    git("tag", "-a", "v1.0.0", "-m", "v1.0.0")
    tagged = git("rev-parse", "v1.0.0")
    common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir"))
    (common / "release-v1.0.0.md").write_text(full_record("v1.0.0", commit), encoding="utf-8")
    environment = {name: value for name, value in os.environ.items() if not name.startswith("CR_")}

    done = subprocess.run([str(work / ".githooks/pre-push"), "origin", "unused"], cwd=work, text=True,
                          input=f"refs/tags/v1.0.0 {tagged} refs/tags/v1.0.0 {'0' * 40}\n", capture_output=True,
                          timeout=60, env={**environment, "HOME": str(home)})

    assert done.returncode == 0, done.stdout + done.stderr
    assert not (home / ".cache").exists() or not any((home / ".cache").rglob("release-*"))


def test_a_dev_push_whose_verified_tree_list_is_missing_runs_bin_verify(tmp_path):
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    work.mkdir()

    def git(*arguments):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *arguments], cwd=work,
                              check=True, capture_output=True, text=True).stdout.strip()

    ran = tmp_path / "verify-ran"
    git("init", "-q")
    (work / ".githooks").mkdir()
    (work / ".githooks/pre-push").write_bytes((ROOT / ".githooks/pre-push").read_bytes())
    (work / "bin").mkdir()
    (work / "bin/verify").write_text(f'#!/bin/sh\ntouch "{ran}"\n')
    for path in (".githooks/pre-push", "bin/verify"):
        (work / path).chmod(0o755)
    git("add", "-A")
    git("commit", "-qm", "one")
    git("remote", "add", "origin", str(origin))
    git("push", "-q", "origin", "HEAD:refs/heads/dev")
    base = git("rev-parse", "HEAD")
    git("commit", "-qm", "two", "--allow-empty")
    pushed = git("rev-parse", "HEAD")
    environment = {name: value for name, value in os.environ.items() if not name.startswith("CR_")}

    done = subprocess.run([str(work / ".githooks/pre-push"), "origin", str(origin)], cwd=work, text=True,
                          input=f"refs/heads/dev {pushed} refs/heads/dev {base}\n", capture_output=True, timeout=60,
                          env={**environment, "HOME": str(tmp_path / "home"),
                               "CR_VERIFIED_TREES": str(tmp_path / "no-cache" / "verified-trees.txt")})

    assert done.returncode == 0, done.stdout + done.stderr
    assert ran.exists(), "with no list of verified trees the hook runs bin/verify"


def test_facts_lists_the_rows_not_done(tmp_path):
    written = tmp_path / "user-orders.md"
    written.write_text(ORDERS, encoding="utf-8")

    assert facts.open_orders(written) == ["#5 [진행] still going"]


def test_facts_tells_a_running_acceptance_from_a_stale_lock(tmp_path):
    lock = tmp_path / "acceptance.lock"
    assert facts.acceptance_state(lock) == "not running"
    lock.write_text(json.dumps({"pid": os.getpid(), "started": time.time(), "modules": "test_x"}))
    assert facts.acceptance_state(lock).startswith("running since") and "test_x" in facts.acceptance_state(lock)
    lock.write_text(json.dumps({"pid": 2 ** 22 + 12345, "started": time.time(), "modules": "all"}))
    assert facts.acceptance_state(lock).startswith("not running (stale lock")


def test_facts_never_reads_a_setting_it_does_not_name():
    assert facts.SETTING_LINE.match("/opt/cr/openstack.env:CR_STORE_PASSWORD=x")["key"] not in facts.SETTINGS


def vm_answering(tmp_path, monkeypatch, sudo):
    tools = tmp_path / "tools"
    tools.mkdir()
    for name, script in {"git": "echo 'abc1234 deployed'\n", "sudo": sudo}.items():
        (tools / name).write_text("#!/bin/sh\n" + script)
        (tools / name).chmod(0o755)

    def ran(argv, cwd=facts.ROOT):
        assert argv[0] == "ssh"
        done = subprocess.run(["sh", "-c", argv[-1]], capture_output=True, text=True,
                              env={**os.environ, "PATH": f"{tools}:{os.environ['PATH']}"})
        return done.returncode, (done.stdout or done.stderr).strip()

    monkeypatch.setattr(facts, "run", ran)
    return facts.vm_state()


CONTAINER_ENV = ('case "$*" in *"docker inspect"*cr-platform*) '
                 'printf "PATH=/usr/bin\\nCR_READ_IN_BACKGROUND=1\\nCR_STORE_PASSWORD=x\\n" ;; *) exit 1 ;; esac\n')


def test_facts_reads_the_settings_from_the_running_platform_container_where_compose_sets_them(tmp_path, monkeypatch):
    state = vm_answering(tmp_path, monkeypatch, CONTAINER_ENV)

    assert state["commit"] == "abc1234 deployed"
    assert state["settings"] == ["CR_READ_IN_BACKGROUND=1 (cr-platform)"], (
        "compose.yaml sets CR_READ_IN_BACKGROUND in the container's environment, and facts read only the env files")


def test_facts_says_the_settings_are_unknown_when_the_platform_container_cannot_be_read(tmp_path, monkeypatch):
    state = vm_answering(tmp_path, monkeypatch, "exit 1\n")

    assert state["settings"] == ["unknown (the cr-platform container's environment was not read)"]


def test_more_than_three_questions_at_once_are_sent_back():
    context = "질문: 무엇을 할지. 영향: x. 추천: y(`bin/facts`: free)."

    assert "3개까지" in reply.verdict(context + " A 할까요? B 할까요? C 할까요? D 할까요?", [])
    assert reply.verdict(context + " A 할까요? B 할까요? C 할까요?", []) == ""


def test_a_word_the_user_asked_about_needs_its_meaning_in_the_same_reply():
    assert "대본" in reply.verdict("대본를 다시 만들었습니다.", ["대본"])
    assert reply.verdict("대본(룰 테스트가 다시 보내는 요청)를 다시 만들었습니다.", ["대본"]) == ""


def test_a_sentence_that_says_what_an_asked_word_was_called_explains_it():
    words = ["증거", "시간표"]
    defined = ('"증거"는 발표 안내에 있는 "테스트 검증 결과(탐지율·성능 등 정량 지표 포함)" 장을 제가 임의로 바꿔 부른 '
               '말입니다. "시간표"는 한 판에서 일어난 일을 시각 순서대로 그린 그림을 가리키려고 제가 지어낸 말입니다. '
               '둘 다 잘못 썼습니다.')
    assert reply.verdict(defined, words) == ""
    used = ("3. 증거는 비율 대신 한 판으로 보여 줍니다. 공격이 들어온 시각, 첫 알림, 공격을 막은 reload, "
            "목표마다 탈취와 탐지·대응 O/X를 시간표 하나로 그립니다.")
    assert "'증거', '시간표'" in reply.verdict(used, words)


def hook(script, payload, **environment):
    return subprocess.run([str(ROOT / script)], input=payload, capture_output=True, text=True, timeout=20,
                          env={**os.environ, **environment})


def test_a_delegation_without_fresh_facts_is_denied(tmp_path):
    def decision(prompt):
        said = hook(".claude/hooks/before-delegate.sh", json.dumps({"tool_input": {"prompt": prompt}}),
                    CR_WORK_DIR=str(tmp_path)).stdout
        return json.loads(said)["hookSpecificOutput"]["permissionDecision"] if said.strip() else "allow"

    assert decision("see facts.txt") == "deny"
    (tmp_path / "facts.txt").write_text("facts")
    assert decision("do the thing") == "deny"
    assert decision("from ~/.cache/fsl-work/facts.txt: dev is at x") == "allow"
    old = time.time() - 31 * 60
    os.utime(tmp_path / "facts.txt", (old, old))
    assert decision("see facts.txt") == "deny"


def test_facts_warns_when_a_secret_on_the_vm_is_not_the_platform_users():
    expected = [f"owner 10001 {path}" for path in facts.VM_SECRETS]

    assert facts.owner_warnings(expected) == []
    warnings = facts.owner_warnings([f"owner 1000 {facts.VM_SECRETS[0]}", *expected[1:3]])
    assert len(warnings) == 2
    assert warnings[0].startswith(f"WARNING: {facts.VM_SECRETS[0]} owned by uid 1000, not 10001")
    assert warnings[1] == f"WARNING: {facts.VM_SECRETS[3]} missing"


def test_a_push_to_a_branch_other_than_dev_passes_the_hook():
    done = subprocess.run([str(ROOT / ".githooks/pre-push"), "origin", "unused"], cwd=ROOT, text=True,
                          input="refs/heads/x 1111111111111111111111111111111111111111 refs/heads/work "
                                "0000000000000000000000000000000000000000\n",
                          capture_output=True, timeout=20)

    assert done.returncode == 0 and done.stdout == ""


def pushed_to(repository, line):
    return subprocess.run([str(repository / ".githooks/pre-push"), "origin", "unused"], cwd=repository, text=True,
                          input=line + "\n", capture_output=True, timeout=60)


def test_main_takes_only_a_released_tag_and_dev_and_main_only_fast_forwards(tmp_path):
    def git(*arguments):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *arguments], cwd=tmp_path,
                              check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    (tmp_path / ".githooks").mkdir()
    (tmp_path / ".githooks/pre-push").write_bytes((ROOT / ".githooks/pre-push").read_bytes())
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/release-check").write_text('#!/bin/sh\n[ "$1" = v1.0.0 ]\n')
    for path in (".githooks/pre-push", "bin/release-check"):
        (tmp_path / path).chmod(0o755)
    git("add", "-A")
    git("commit", "-qm", "one")
    first = git("rev-parse", "HEAD")
    git("commit", "-qm", "two", "--allow-empty")
    second = git("rev-parse", "HEAD")
    zero = "0" * 40

    refused = pushed_to(tmp_path, f"refs/heads/x {second} refs/heads/main {zero}")
    assert refused.returncode == 1 and "release skill" in refused.stdout
    git("tag", "v0.9.0", second)
    assert pushed_to(tmp_path, f"refs/heads/x {second} refs/heads/main {zero}").returncode == 1
    git("tag", "-a", "v1.0.0", second, "-m", "v1.0.0")
    assert pushed_to(tmp_path, f"refs/heads/x {second} refs/heads/main {first}").returncode == 0
    git("checkout", "-q", "-b", "on-main", second)
    git("commit", "-qm", "v1.0.0 on main", "--allow-empty")
    merged = git("rev-parse", "HEAD")
    assert pushed_to(tmp_path, f"refs/heads/x {merged} refs/heads/main {second}").returncode == 0
    for branch in ("main", "dev"):
        forced = pushed_to(tmp_path, f"refs/heads/x {first} refs/heads/{branch} {second}")
        assert forced.returncode == 1 and "fast-forward" in forced.stdout, branch
        deleted = pushed_to(tmp_path, f"(delete) {zero} refs/heads/{branch} {second}")
        assert deleted.returncode == 1 and "never deleted" in deleted.stdout, branch
    assert pushed_to(tmp_path, f"(delete) {zero} refs/heads/work {second}").returncode == 0


def test_pre_push_skips_bin_verify_only_for_a_tree_recorded_against_the_fetched_origin_dev(tmp_path):
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    work.mkdir()

    def git(*arguments):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *arguments], cwd=work,
                              check=True, capture_output=True, text=True).stdout.strip()

    ran = tmp_path / "verify-ran"
    git("init", "-q")
    (work / ".githooks").mkdir()
    (work / ".githooks/pre-push").write_bytes((ROOT / ".githooks/pre-push").read_bytes())
    (work / "bin").mkdir()
    (work / "bin/verify").write_text(f'#!/bin/sh\ntouch "{ran}"\n')
    for path in (".githooks/pre-push", "bin/verify"):
        (work / path).chmod(0o755)
    git("add", "-A")
    git("commit", "-qm", "one")
    git("remote", "add", "origin", str(origin))
    git("push", "-q", "origin", "HEAD:refs/heads/dev")
    base = git("rev-parse", "HEAD")
    git("commit", "-qm", "two", "--allow-empty")
    pushed, tree = git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}")
    record = tmp_path / "verified-trees.txt"

    def pushes(recorded):
        record.write_text(recorded + "\n")
        ran.unlink(missing_ok=True)
        done = subprocess.run([str(work / ".githooks/pre-push"), "origin", str(origin)], cwd=work, text=True,
                              input=f"refs/heads/dev {pushed} refs/heads/dev {base}\n", capture_output=True,
                              timeout=60, env={**os.environ, "CR_VERIFIED_TREES": str(record)})
        assert done.returncode == 0, done.stdout + done.stderr
        return ran.exists()

    assert pushes(f"{'1' * 40} {tree}"), "a tree verified against another base is not this push's change"
    assert pushes(tree), "a record without its base says nothing of the change it ran"
    assert not pushes(f"{base} {tree}")


def test_a_refused_dev_push_keeps_the_whole_verify_output_in_a_file_and_names_the_failing_tests(tmp_path):
    origin, work, cache = tmp_path / "origin.git", tmp_path / "work", tmp_path / "cache"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    work.mkdir()

    def git(*arguments):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *arguments], cwd=work,
                              check=True, capture_output=True, text=True).stdout.strip()

    verdict = tmp_path / "verdict"
    git("init", "-q")
    (work / ".githooks").mkdir()
    (work / ".githooks/pre-push").write_bytes((ROOT / ".githooks/pre-push").read_bytes())
    (work / "bin").mkdir()
    (work / "bin/verify").write_text(
        "#!/bin/sh\n"
        "echo first line of the run\n"
        "seq 1 500\n"
        "echo 'FAILED tests/test_x.py::test_y - assert 1 == 2'\n"
        "printf ' FAIL  src/wording.test.ts > one name each\\n'\n"
        "printf '\\033[31mFAIL\\033[0m front/ vitest\\n'\n"
        "seq 501 900\n"
        f'exit "$(cat "{verdict}")"\n')
    for path in (".githooks/pre-push", "bin/verify"):
        (work / path).chmod(0o755)
    git("add", "-A")
    git("commit", "-qm", "one")
    git("remote", "add", "origin", str(origin))
    git("push", "-q", "origin", "HEAD:refs/heads/dev")
    base = git("rev-parse", "HEAD")
    git("commit", "-qm", "two", "--allow-empty")
    pushed = git("rev-parse", "HEAD")

    def pushes(code):
        verdict.write_text(code)
        return subprocess.run([str(work / ".githooks/pre-push"), "origin", str(origin)], cwd=work, text=True,
                              input=f"refs/heads/dev {pushed} refs/heads/dev {base}\n", capture_output=True,
                              timeout=60, env={**os.environ, "CR_WORK_DIR": str(cache),
                                               "CR_VERIFIED_TREES": str(tmp_path / "none")})

    refused = pushes("1")
    assert refused.returncode == 1, refused.stdout + refused.stderr
    kept = list((cache / "pre-push").glob("verify-*.log"))
    assert len(kept) == 1
    assert f"the whole output of bin/verify is in {kept[0]}" in refused.stdout
    whole = kept[0].read_text()
    assert whole.splitlines()[0] == "first line of the run" and whole.splitlines()[-1] == "900"
    named = refused.stdout.split("what failed:", 1)[1]
    assert "FAILED tests/test_x.py::test_y - assert 1 == 2" in named
    assert "FAIL  src/wording.test.ts > one name each" in named
    assert "FAIL front/ vitest" in named
    assert refused.stdout.splitlines()[-1] == f"pre-push: the whole output of bin/verify is in {kept[0]}"

    kept[0].unlink()
    passed = pushes("0")
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert list((cache / "pre-push").glob("verify-*.log")) == []

def dev_push_with(tmp_path, orders_check):
    origin, work, cache = tmp_path / "origin.git", tmp_path / "work", tmp_path / "cache"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    work.mkdir()
    cache.mkdir()

    def git(*arguments):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *arguments], cwd=work,
                              check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    (work / ".githooks").mkdir()
    (work / ".githooks/pre-push").write_bytes((ROOT / ".githooks/pre-push").read_bytes())
    (work / "bin").mkdir()
    (work / "bin/verify").write_text("#!/bin/sh\n")
    (work / "bin/orders-check").write_bytes(orders_check)
    (work / "marker").write_text("kept\n")
    for path in (".githooks/pre-push", "bin/verify", "bin/orders-check"):
        (work / path).chmod(0o755)
    git("add", "-A")
    git("commit", "-qm", "one")
    git("remote", "add", "origin", str(origin))
    git("push", "-q", "origin", "HEAD:refs/heads/dev")
    base = git("rev-parse", "HEAD")
    (work / "marker").write_text("gone\n")
    git("commit", "-qam", "two")
    pushed = git("rev-parse", "HEAD")
    header = ORDERS.splitlines()[0] + "\n|---|\n"

    def pushes(rows):
        if rows is not None:
            (cache / "user-orders.md").write_text(header + rows, encoding="utf-8")
        return subprocess.run([str(work / ".githooks/pre-push"), "origin", str(origin)], cwd=work, text=True,
                              input=f"refs/heads/dev {pushed} refs/heads/dev {base}\n", capture_output=True,
                              timeout=60, env={**os.environ, "CR_WORK_DIR": str(cache),
                                               "CR_VERIFIED_TREES": str(tmp_path / "none")})

    return pushes, cache


def test_a_dev_push_is_refused_only_for_a_done_row_it_breaks(tmp_path):
    pushes, cache = dev_push_with(tmp_path, (ROOT / "bin/orders-check").read_bytes())

    broken = pushes("| 13 | marker kept | 12-01 | 끝남 | c | fast `git show origin/dev:marker \\| grep -q kept` | d |\n")
    assert broken.returncode == 1 and "| 13 " in broken.stdout, broken.stdout + broken.stderr
    assert pushes("| 14 | never held | 12-01 | 끝남 | c | fast `false` | d |\n").returncode == 0
    assert pushes("| 15 | still held | 12-01 | 끝남 | c | fast `git show origin/dev:marker \\| grep -q gone` | d |\n"
                  ).returncode == 0
    (cache / "user-orders-archive.md").mkdir()
    unread = pushes("| 13 | marker kept | 12-01 | 끝남 | c | fast `git show origin/dev:marker \\| grep -q kept` | d |\n")
    assert unread.returncode == 0 and "were not checked" in unread.stdout, unread.stdout
    (cache / "user-orders-archive.md").rmdir()
    (cache / "user-orders.md").unlink()
    no_ledger = pushes(None)
    assert no_ledger.returncode == 0 and "were not checked" in no_ledger.stdout, no_ledger.stdout


def test_a_dev_push_whose_done_rows_did_not_finish_in_time_goes_through_and_names_them(tmp_path):
    pushes, _ = dev_push_with(tmp_path, b"import sys\nprint('| 9 | slow | fast | x |')\n"
                                        b"print('last line: rows not compared - #9')\nsys.exit(3)\n")

    said = pushes("| 9 | slow | 12-01 | 끝남 | c | fast `sleep 30` | d |\n")
    assert said.returncode == 0, said.stdout + said.stderr
    assert "were not compared" in said.stdout and "last line: rows not compared - #9" in said.stdout


def test_a_commit_message_with_an_attribution_line_is_refused(tmp_path):
    def refused(message):
        (tmp_path / "message").write_text(message)
        return subprocess.run([str(ROOT / ".githooks/commit-msg"), str(tmp_path / "message")],
                              capture_output=True, timeout=20).returncode != 0

    assert [refused(message) for message in (
        "Fix the thing\n",
        "Fix the thing\n\nClaude-Session: https://example.invalid/x\n",
        "Fix the thing\n\nCo-authored-by: someone <a@b>\n",
        "Fix the thing\n\nsee https://claude.ai/code/session_x\n",
    )] == [False, True, True, True]


def test_ci_runs_the_commit_message_check_over_the_pushed_commits():
    workflow = (ROOT / ".github/workflows/tests.yml").read_text()

    assert ".githooks/commit-msg" in workflow and "github.event.before" in workflow


def test_ci_pulls_the_pinned_suricata_image_before_the_fast_check():
    steps = yaml.safe_load((ROOT / ".github/workflows/tests.yml").read_text())["jobs"]["unit"]["steps"]
    runs = [step.get("run", "") for step in steps]
    pulls = [at for at, run in enumerate(runs) if "docker pull" in run and "config.SURICATA_IMAGE" in run]
    checks = [at for at, run in enumerate(runs) if "bin/verify --fast" in run]

    assert pulls and checks and pulls[0] < checks[0], (
        "without the pinned image tests/seams/test_suricata_replay.py skips itself, so CI never ran it")


def test_a_cited_file_must_have_been_opened_in_the_same_turn():
    reply_text = "근거는 `platform/sandbox/attacker.py:96` 입니다."
    assert "열어 보지 않은" in reply.verdict(reply_text, [], opened='{"command": "git status"}')
    assert reply.verdict(reply_text, [], opened='{"file_path": "/repo/platform/sandbox/attacker.py"}') == ""
    assert reply.verdict(reply_text, [], opened=None) == ""


def test_the_turn_ends_at_the_last_user_text(tmp_path):
    lines = [
        {"type": "user", "message": {"role": "user", "content": "이전 질문"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "input": {"file_path": "/old/seen.py"}}]}},
        {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "새 질문"}]}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "input": {"command": "grep -n x new.py"}}]}},
        {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]}},
    ]
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("\n".join(json.dumps(line) for line in lines))
    opened = reply.turn_tool_inputs({"transcript_path": str(transcript)})
    assert "new.py" in opened and "seen.py" not in opened


def test_a_read_the_transcript_stores_as_a_request_blob_counts_as_opened(tmp_path):
    lines = [
        {"type": "user", "message": {"role": "user", "content": "새 질문"}},
        {"type": "api-request-blob", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "input": {"command": "grep -n x blob.py"}}]}},
        {"type": "api-request-blob", "message": {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]}},
    ]
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("\n".join(json.dumps(line) for line in lines))
    assert "blob.py" in reply.turn_tool_inputs({"transcript_path": str(transcript)})


def test_a_task_notification_or_a_system_reminder_does_not_end_the_turn(tmp_path):
    lines = [
        {"type": "user", "message": {"role": "user", "content": "새 질문"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "input": {"file_path": "/repo/before.py"}}]}},
        {"type": "user", "message": {"role": "user", "content": "<task-notification>\n<task-id>w1</task-id>"}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "text", "text": "<system-reminder>note</system-reminder>"}]}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "input": {"command": "grep -n x after.py"}}]}},
    ]
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("\n".join(json.dumps(line) for line in lines))
    opened = reply.turn_tool_inputs({"transcript_path": str(transcript)})
    assert "before.py" in opened and "after.py" in opened


def test_the_probe_names_the_server_that_answered_instead_of_assuming_the_waf():
    probe = load("cr_probe", ROOT / ".claude/bin/probe")
    answers = [{"status": 200, "headers": {"server": "Apache"}}, {"status": 403, "headers": {}}]
    assert probe.who_answered(answers, []) == "origin, Server: Apache, no Server header"
    assert probe.who_answered([{"status": 403, "headers": {"server": "cloudflare", "cf-mitigated": "challenge"}}],
                              []) == "cloudflare"


PLAIN_QUESTION = {"header": "고객 재시도", "question": "고객이 다시 보낸 요청도 실수로 셀까요?",
                  "options": [{"label": "세지 않음 (추천)", "description": "한 번만 셉니다"}, {"label": "셈"}]}


def asked(*questions):
    said = hook(".claude/hooks/before-question.py", json.dumps({"tool_input": {"questions": list(questions)}},
                                                                ensure_ascii=False))
    return json.loads(said.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if said.stdout.strip() else ""


def test_a_question_call_holds_three_questions_at_most_each_with_its_recommendation_first():
    assert "3개까지" in asked(*[PLAIN_QUESTION] * 4)
    assert asked(*[PLAIN_QUESTION] * 3) == ""
    unranked = {**PLAIN_QUESTION, "options": list(reversed(PLAIN_QUESTION["options"]))}
    assert "첫 선택지" in asked(unranked)
    assert asked({**unranked, "multiSelect": True}) == ""


def test_a_question_calling_a_problem_by_its_database_number_is_denied():
    for where in ("question", "header"):
        named = {**PLAIN_QUESTION, where: "16, 17번 문제에서 " + PLAIN_QUESTION[where]}
        assert "'16, 17번 문제'" in asked(named) and "제목으로" in asked(named), where
    in_option = {**PLAIN_QUESTION, "options": [{"label": "문제 #43만 (추천)"}, {"label": "셈"}]}
    assert "'문제 #43'" in asked(in_option)
    assert asked({**PLAIN_QUESTION, "question": "1번 문제점은 봇 안내문입니다. 고칠까요?"}) == ""


before_publish = load("cr_before_publish", ROOT / ".claude/hooks/before-publish.py")


RADIX = {"slate1": "#fcfcfd", "slate3": "#f0f0f3", "slate6": "#d9d9e0", "slate9": "#8b8d98", "slate11": "#60646c",
         "slate12": "#1c2024", "blue3": "#e6f4fe", "blue11": "#0d74ce", "red11": "#ce2c31", "green11": "#218358"}
TOL = {"blue": "#4477BB", "red": "#CC4466", "green": "#228833", "sapphire": "#2255AA", "maroon": "#993366",
       "pine": "#006644", "teal": "#117788", "grey": "#444444"}
SLOP_WORDS = "너의 색감은 슬롭이니까 따로 뭐 레퍼런스를 가져다가 하라고"


def palettes_in(work):
    (work / "palettes").mkdir(parents=True, exist_ok=True)
    for slug, colours in (("radix-light", RADIX), ("tol-dark", TOL)):
        (work / "palettes" / f"{slug}.json").write_text(json.dumps(
            {"source": "https://example.org/palette", "quote": "Steps 6, 7, and 8 are designed for borders.",
             "colors": colours}), encoding="utf-8")
    (work / "palettes" / "unquoted.json").write_text(json.dumps(
        {"source": "https://example.org/palette", "colors": {"x": "#123456"}}), encoding="utf-8")
    return work


def coloured_page(style, body="<p>본문</p>", palette="radix-light"):
    meta = f'<meta name="palette" content="{palette}">' if palette else ""
    return f"<!DOCTYPE html><html><head>{meta}<style>{style}</style></head><body>{body}</body></html>"


def colour_refusal(work, page):
    said = hook(".claude/hooks/before-publish.py", json.dumps({"tool_input": {"content": page}}), CR_WORK_DIR=str(work))
    return json.loads(said.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if said.stdout.strip() else ""


TREE_STYLE = (":root{--bg:#fcfcfd;--ink:#1c2024;--line:#d9d9e0;--accent:#0d74ce}"
              "body{background:var(--bg);color:var(--ink)}.panel{background:#f0f0f3;border:1px solid var(--line)}"
              "a{color:var(--accent)}.picked{background:#e6f4fe;color:#1c2024}.error{color:#ce2c31}.ok{color:#218358}")
TREE_BODY = ('<div class="panel"><a class="picked">platform/</a><span style="color:#1c2024">bin/</span></div>'
             '<svg><line stroke="#8b8d98"/><text fill="#1c2024">cr/</text><rect fill="none" stroke="currentColor"/></svg>'
             '<script>const pick = "#0d74ce"; document.querySelector("#tree");</script>')


def test_a_page_in_colours_the_session_picked_itself_is_not_published(tmp_path):
    work = palettes_in(tmp_path)
    own = "body{background:#ffffff;color:#1c2024}.cta{background:#6366f1;color:#fcfcfd}"

    undeclared = colour_refusal(work, coloured_page(own, palette=""))
    assert "C1 팔레트 선언 없음" in undeclared and SLOP_WORDS in undeclared and "palettes/<slug>.json" in undeclared
    declared = colour_refusal(work, coloured_page(own))
    assert "C2" in declared and "#6366f1" in declared and "#ffffff" in declared and "#1c2024" not in declared.split("C2")[1]
    assert "C2" in colour_refusal(work, coloured_page("p{color:white}"))
    assert "C2" in colour_refusal(work, coloured_page("p{color:rgb(99 102 241 / .5)}"))
    assert "C2" in colour_refusal(work, coloured_page("", body='<svg><rect fill="#7c3aed"/></svg>'))
    assert "C2" in colour_refusal(work, coloured_page("", body='<script>el.style.color = "#8b5cf6";</script>'))
    assert "unquoted (quote 빠짐)" in colour_refusal(work, coloured_page("p{color:#123456}", palette="unquoted"))
    assert "missing" in colour_refusal(work, coloured_page("p{color:#1c2024}", palette="missing"))


def test_a_page_that_declares_a_palette_and_uses_only_its_colours_is_published(tmp_path):
    work = palettes_in(tmp_path)

    assert colour_refusal(work, coloured_page(TREE_STYLE, TREE_BODY)) == ""
    assert colour_refusal(work, coloured_page(TREE_STYLE.replace("#0d74ce", "rgb(13, 116, 206)"), TREE_BODY)) == ""
    assert colour_refusal(work, coloured_page(".x{border-color:rgba(28,32,36,.4)}")) == ""
    assert colour_refusal(work, "<!DOCTYPE html><html><body><p>색 없는 페이지</p></body></html>") == ""


def test_the_publish_hook_lets_the_page_through_when_its_own_checks_break(tmp_path):
    assert hook(".claude/hooks/before-publish.py", json.dumps({"tool_input": []})).stdout == ""
    assert hook(".claude/hooks/before-publish.py", json.dumps({"tool_input": {"files": [{"as": "index.html",
                "path": str(tmp_path)}]}})).stdout == ""


KOREAN_LINE = "<p>플랫폼 VM에서 컨테이너가 돌아갑니다. 학습자가 누르면 range를 새로 만듭니다.</p>"


def plain_page(body):
    return f"<!DOCTYPE html><html><head><title>코드베이스 지도</title></head><body>{KOREAN_LINE}{body}</body></html>"


def wording_refusal(work, **given):
    said = hook(".claude/hooks/before-publish.py", json.dumps({"tool_input": given}), CR_WORK_DIR=str(work))
    return json.loads(said.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if said.stdout.strip() else ""


def test_a_page_whose_text_breaks_the_reply_slop_rules_is_not_published(tmp_path):
    (tmp_path / "asked-words.txt").write_text("대본\n", encoding="utf-8")
    for body, hit, why in (
        ("<table><tr><th>바꾼 것</th><th>이유</th></tr></table>", "'바꾼 것'", "누가 지운것이라는"),
        ("<h3>고친 것</h3>", "'고친 것'", "누가 지운것이라는"),
        ("<script>const label = '<b>지운 것</b>';</script>", "'지운 것'", "누가 지운것이라는"),
        ("<p>대본을 다시 보냅니다.</p>", "'대본'", "asked-words.txt"),
        ("<p>탐지·차단 순서로 봅니다.</p>", "'탐지·차단'", "줄임말"),
        ("<p>기존 range는 유지하되 새 range를 만듭니다.</p>", "'유지하되'", "줄임말"),
        ("<p>The platform VM runs the control plane and every timer of the round.</p>", "The platform VM runs",
         "한국어도 아니고"),
        ("<svg><text>The judge waits for the logs to reach the end of the round</text></svg>", "The judge waits",
         "한국어도 아니고"),
    ):
        said = wording_refusal(tmp_path, content=plain_page(body))
        assert hit in said and why in said, body
    page = tmp_path / "index.html"
    page.write_text(plain_page("<h3>고친 것</h3>"), encoding="utf-8")
    assert "'고친 것'" in wording_refusal(tmp_path, files=[{"as": "index.html", "path": str(page)}])
    assert "'고친 것'" in wording_refusal(tmp_path, slug="x", edits=[{"old_text": "a", "new_text": "<h3>고친 것</h3>"}])


def test_a_page_in_plain_korean_with_code_paths_and_practitioner_terms_is_published(tmp_path):
    (tmp_path / "asked-words.txt").write_text("대본\n", encoding="utf-8")
    for body in (
        "<p>WAF, IDS, nginx, Suricata 로그는 Kibana에서 봅니다. <code>platform/sandbox/openstack.py</code>만 "
        "OpenStack API를 씁니다.</p>",
        "<pre>The platform VM runs the control plane and every timer of the round.</pre>",
        "<blockquote>Steps 6, 7, and 8 are designed for borders and focus rings.</blockquote>",
        "<p>그 줄을 <b>지운 것</b>은 어제입니다.</p>",
        "<p>대본(룰 테스트가 다시 보내는 요청)을 다시 보냅니다.</p>",
        "<p>사용자는 \"정리·원복\" 같은 줄임말을 싫어합니다.</p>",
        "<table><tr><th>삭제</th><th>변경</th></tr></table>",
        "<p>2026-12-19 · 지도</p>",
        "<p>kali → waf → target 순서로 요청이 갑니다.</p>",
    ):
        assert wording_refusal(tmp_path, content=plain_page(body)) == "", body
    english = "<!DOCTYPE html><html><body><p>The platform VM runs the control plane and every timer.</p></body></html>"
    assert wording_refusal(tmp_path, content=english) == ""
    assert wording_refusal(tmp_path, slug="x", edits=[{"old_text": "a", "new_text": "<h3>수정</h3>"}]) == ""


def test_the_publish_hook_is_wired_and_lets_the_call_through_when_its_file_is_missing(tmp_path):
    settings = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    wired = {entry["matcher"]: entry["hooks"][0]["command"] for entry in settings}
    publish = wired["mcp__claude-artifacts__publish_files|mcp__claude-artifacts__publish_version|mcp__claude-artifacts__edit_version"]
    missing = subprocess.run(["sh", "-c", publish], input="{}", capture_output=True, text=True, timeout=10,
                             env={**os.environ, "CLAUDE_PROJECT_DIR": str(tmp_path)})
    assert (missing.returncode, missing.stdout) == (0, "")


def test_every_hook_file_is_wired_and_every_wired_hook_file_exists():
    hooks = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))["hooks"]
    commands = " ".join(one["command"] for entries in hooks.values() for entry in entries for one in entry["hooks"])
    wired = set(re.findall(r"\.claude/hooks/([\w.-]+)", commands))
    present = {path.name for path in (ROOT / ".claude/hooks").iterdir() if path.suffix in (".py", ".sh")}

    assert wired == present - {"wording_rules.py"}


ENGLISH_REPLY_ASKED = (
    "I asked three things. All three are about how to build the management screens, and the screen layout itself doesn't depend on the answers.\n"
    '\n'
    '1. **방어 설정 페이지를 없앨지:** Today a problem\'s starting WAF and IDS settings are made on a separate page and the problem picks one by name. If a staff member moves a problem to another wargame and saves, they get a false "someone else changed it" error. The proposal is to write the settings directly inside each problem and remove the separate page. All 35 settings stored now are leftovers from automated tests, and no published problem uses one. The cost is that using the same settings in several problems means copying them.\n'
    '2. **점검 중에도 문제 초안을 저장할지:** Today the new-problem screen only shows a notice until the wargame passes its check, which takes 5–23 minutes. The proposal is to allow saving a draft while the check runs and block only publishing.\n'
    "3. **AI 초안 기능을 이번에 넣을지:** This would have AI write a new wargame's normal requests, attack requests and problem text. If the AI's normal requests differ from what real customers send, the rule test passes the wrong requests. The proposal is to leave it out of this plan, try it separately on w1, and ask you again.\n"
    '\n'
    "Results (O/X) don't change under any of them."
)

ENGLISH_REPLY_IN_FULL = (
    'The three questions in full.\n'
    '\n'
    '**1. Remove the WAF와 IDS 설정 page?**\n'
    '\n'
    "The WAF and IDS settings mean the WAF files (nginx and ModSecurity settings) and the Suricata rules the defender's range starts with when a round begins.\n"
    '\n'
    'How it works now:\n'
    '1. On the WAF와 IDS 설정 page in the top menu, you name a settings set and save it. Each set belongs to one wargame.\n'
    '2. In 문제 관리, the problem\'s "WAF와 IDS 설정" field picks one of those sets by name.\n'
    '3. If you change a problem\'s wargame and save, the server looks for a set with the same name under the new wargame. There isn\'t one, so the screen shows "그 사이에 다른 사람이 WAF와 IDS 설정을 고쳤습니다". Nobody actually changed anything, so the message is wrong.\n'
    '4. Two problems that use the same set by name share it, so editing it for one problem changes the other.\n'
    '\n'
    "Proposed change: delete the separate page and the shared sets, and write each problem's WAF files and IDS rules inside that problem's own edit screen. Leaving them empty starts with the wargame's own settings.\n"
    '\n'
    'Basis: there are 35 sets stored now, all left behind by automated tests, and none of the published problems uses one. The cost is that two problems wanting the same settings each need their own copy.\n'
    '\n'
    '**2. Allow saving a problem draft while its wargame is still being checked?**\n'
    '\n'
    'How it works now:\n'
    '1. Make a new wargame, or a new version of one, and press 점검.\n'
    '2. The check takes 5–23 minutes. Until it passes, the new-problem screen shows only "점검을 통과한 워게임이 있어야 문제를 만들 수 있습니다", so you can\'t even write the problem text.\n'
    '\n'
    "Proposed change: during the check, let staff write and save the problem as a draft, and block only publishing (opening it to learners) until the check passes. Learners see nothing different. Drafts that aren't published yet show up only in the staff list.\n"
    '\n'
    '**3. Include the AI draft feature in this plan?**\n'
    '\n'
    "This was suggested in the research and doesn't exist in the code yet. A wargame needs normal requests (what real customers do on the site) and attack requests. The feature would have AI write first drafts of those, and of the problem text.\n"
    '\n'
    "The risk: if the AI's normal requests don't match what real customers send, the test that checks the defender's rules don't block normal customers would check against the wrong requests. That makes a defender's mistake count wrong.\n"
    '\n'
    "Proposed: leave it out of this plan. Try it separately on w1, measure whether the AI's normal requests hold up, then ask you again."
)


SENTENCE_REPLY = (
    '"문제가 이름으로 골라 씀"을 화면에서 하는 일 순서대로 풀면 이렇습니다.\n'
    '\n'
    '1. 상단 메뉴 **WAF와 IDS 설정** 페이지에서 설정 묶음을 하나 만들고 이름을 붙입니다. 예: "w1 기본 차단". 묶음 하나에는 WAF 파일(nginx·ModSecurity 설정)과 IDS 룰이 들어 있습니다.\n'
    '2. **문제 관리**에서 문제를 열면 "WAF와 IDS 설정"이라는 선택 상자가 있습니다. 1번에서 만든 묶음들이 이름으로 나열되고, 그중 하나를 고릅니다(`front/src/panes/staff/ProblemEditor.tsx:148` 목록 값이 묶음 이름).\n'
    '3. 저장하면 문제에는 그 묶음의 내용이 아니라 **이름**이 연결됩니다. 서버는 저장할 때 "이 워게임 아래에 이 이름인 묶음"을 찾습니다(`platform/training/content/problems.py:304`).\n'
    '\n'
    '여기서 두 가지 문제가 생깁니다.\n'
    '- 문제의 워게임을 w1에서 w2로 바꾸면, w2 아래에는 "w1 기본 차단"이라는 이름이 없습니다. 서버가 묶음을 못 찾으면 "다른 사람이 고쳤습니다" 오류를 냅니다(`problems.py:307`). 실제로 고친 사람은 없습니다.\n'
    '- 두 문제가 같은 이름의 묶음을 고르면 한 묶음을 같이 씁니다. 한 문제에서 바꾸면 다른 문제도 바뀝니다.\n'
    '\n'
    '질문 1은 이 묶음 페이지를 없애고, WAF 파일과 IDS 룰을 문제 편집 화면 안에서 그 문제 것으로 직접 쓰게 할지 묻는 질문입니다.\n'
    '\n'
    '참고로 지금 다른 에이전트가 스태프 낱말 수정을 배포하는 중이라 플랫폼이 잠깐 멈춰 있습니다. 컨테이너를 다시 만드는 중이고, 끝나면 다시 접속되는지 확인하겠습니다.'
)


def test_a_reply_to_the_user_written_mostly_in_english_is_sent_back():
    for said in (ENGLISH_REPLY_ASKED, ENGLISH_REPLY_IN_FULL,
                 "Not pushed yet, so the check fails; set the row back to 진행 until the push."):
        assert "에이젼트는 영어로 해도되는데" in reply.verdict(said, []), said[:40]
    for fine in (
        "WAF, IDS, nginx, Suricata 로그는 Kibana에서 봅니다. `platform/sandbox/openstack.py`만 OpenStack API를 쓰고, "
        "dev push는 fast-forward로 끝났습니다.",
        "board pvp 확인이 끝났고, 지금 corp pvp 확인을 돌리고 있습니다.",
        "변경은 .claude/hooks/reply-check.py와 platform/tests/test_guardrails.py 두 파일입니다. 로그는 "
        "https://example.org/a/b 에 있습니다.\n\n```\nThe platform VM runs the control plane and every timer.\n```",
        "커밋 제목은 `A reply to the user written mostly in English is sent back` 입니다.",
        "No response requested.",
        SENTENCE_REPLY,
    ):
        assert reply.verdict(fine, []) == "", fine[:40]


def test_every_reply_the_stop_hook_sends_back_asks_for_the_corrected_sentences_only(tmp_path):
    for reply_text in (ENGLISH_REPLY_ASKED, "A 할까요? B 할까요? C 할까요? D 할까요?"):
        said = json.loads(hook(".claude/hooks/reply-check.py", json.dumps({"last_assistant_message": reply_text}),
                               CR_WORK_DIR=str(tmp_path)).stdout)
        assert said["decision"] == "block", reply_text[:20]
        assert "고친 문장만" in said["reason"] and "2번 말하는거" in said["reason"] and "draft-check" in said["reason"]
    assert hook(".claude/hooks/reply-check.py", json.dumps({"last_assistant_message": "dev에 올렸습니다."}),
                CR_WORK_DIR=str(tmp_path)).stdout == ""


def test_a_reply_the_stop_hook_already_sent_back_once_is_let_through(tmp_path):
    payload = {"last_assistant_message": ENGLISH_REPLY_ASKED}
    assert hook(".claude/hooks/reply-check.py", json.dumps(payload), CR_WORK_DIR=str(tmp_path)).stdout
    assert hook(".claude/hooks/reply-check.py", json.dumps({**payload, "stop_hook_active": True}),
                CR_WORK_DIR=str(tmp_path)).stdout == ""


def test_a_prompt_held_only_as_a_request_blob_ends_the_turn_and_briefs_and_drafts_are_not_reads(tmp_path):
    lines = [
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "name": "Read", "input": {"file_path": "/repo/earlier.py"}}]}},
        {"type": "api-request-blob", "message": {"role": "user", "content": [{"type": "text", "text": "새 질문"}]}},
        {"type": "api-request-blob", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": "grep -n x now.py"}}]}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "name": "Agent", "input": {"prompt": "read brief.py and report"}},
            {"type": "tool_use", "name": "Write", "input": {"file_path": "/s/draft.md", "content": "근거는 x.py:3"}}]}},
    ]
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("\n".join(json.dumps(line, ensure_ascii=False) for line in lines), encoding="utf-8")
    opened = reply.turn_tool_inputs({"transcript_path": str(transcript)})
    assert "now.py" in opened
    assert not [name for name in ("earlier.py", "brief.py", "x.py") if name in opened]


def test_draft_check_names_a_cited_file_the_turn_never_opened(tmp_path):
    draft = tmp_path / "draft.md"
    lines = [
        {"type": "user", "message": {"role": "user", "content": "새 질문"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "name": "Read", "input": {"file_path": "/repo/opened.py"}},
            {"type": "tool_use", "name": "Bash", "input": {"command": f"cat > {draft} <<'X'\nunread.py:4\nX"}}]}},
    ]
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("\n".join(json.dumps(line, ensure_ascii=False) for line in lines), encoding="utf-8")

    def checked(text):
        draft.write_text(text, encoding="utf-8")
        return subprocess.run([str(ROOT / ".claude/bin/draft-check"), str(draft), "--transcript", str(transcript)],
                              capture_output=True, text=True, timeout=20, env={**os.environ, "CR_WORK_DIR": str(tmp_path)})

    refused = checked("근거는 `opened.py:3`과 `unread.py:4`입니다.")
    assert refused.returncode == 1 and "unread.py" in refused.stdout and "opened.py" not in refused.stdout
    passed = checked("근거는 `opened.py:3`입니다.")
    assert passed.returncode == 0 and passed.stdout.startswith("통과")


ENTRY_HEADING = re.compile(r"^## (20\d\d-\d\d-\d\d) [^\n]*\n([\s\S]*?)(?=^## |\Z)", re.M)
USER_WORDS = re.compile(r"\"[^\"\n]*[가-힣][^\"\n]*\"")
REVERSAL_RULE_FROM = "2026-12-19"


def reversals_without_user_words(text, since=REVERSAL_RULE_FROM):
    return [day for day, body in ENTRY_HEADING.findall(text)
            if day >= since and re.search(r"^Reverses: ", body, re.M) and not USER_WORDS.search(body)]


def test_a_decisions_entry_that_reverses_a_ruling_quotes_the_users_words_approving_it():
    unquoted = "## 2026-12-20 — One step per problem\n\nThe editor keeps one step.\n\nReverses: 2026-11-24 learner picks\n"
    quoted = unquoted.replace("keeps one step.", "keeps one step. The user: \"난이도는 문제마다 하나로\".")
    older = unquoted.replace("2026-12-20", "2026-12-08")
    assert reversals_without_user_words(unquoted) == ["2026-12-20"]
    assert reversals_without_user_words(quoted) == [] and reversals_without_user_words(older) == []
    assert reversals_without_user_words((ROOT / "docs/DECISIONS.md").read_text(encoding="utf-8")) == []




MADE_UP_NAME = "Zelkova"


def masked_list(work, *lines):
    path = work / "masked-names.txt"
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return path


def holds_made_up_name(text):
    return MADE_UP_NAME.lower() in text.lower()


def test_a_reply_holding_a_masked_name_is_sent_back_without_echoing_it(tmp_path):
    assert "컨트롤러라 하고 마스킹 해라" in reply.verdict("zelkova에서 kolla-ansible을 돌립니다.", [], names=[MADE_UP_NAME])
    assert reply.verdict("컨트롤러에서 kolla-ansible을 돌립니다.", [], names=[MADE_UP_NAME]) == ""
    assert reply.verdict("컨트롤러에서 kolla-ansible을 돌립니다.", [], names=["", "  "]) == ""
    listed = masked_list(tmp_path, MADE_UP_NAME, "")
    said = hook(".claude/hooks/reply-check.py", json.dumps({"last_assistant_message": "ssh ZELKOVA@10.0.0.11 로 들어갑니다."}),
                CR_WORK_DIR=str(tmp_path), CR_MASKED_NAMES=str(listed)).stdout
    assert json.loads(said)["decision"] == "block" and not holds_made_up_name(said)
    blank = masked_list(tmp_path, "", "   ")
    assert hook(".claude/hooks/reply-check.py", json.dumps({"last_assistant_message": "dev에 올렸습니다."}),
                CR_WORK_DIR=str(tmp_path), CR_MASKED_NAMES=str(blank)).stdout == ""


def test_a_brief_holding_a_masked_name_is_denied_without_echoing_it(tmp_path):
    (tmp_path / "facts.txt").write_text("facts")
    listed = masked_list(tmp_path, MADE_UP_NAME)

    def said(prompt, names=listed):
        return hook(".claude/hooks/before-delegate.sh", json.dumps({"tool_input": {"prompt": prompt}}),
                    CR_WORK_DIR=str(tmp_path), CR_MASKED_NAMES=str(names)).stdout

    refused = said("from facts.txt: log in to zelkova and run kolla-ansible")
    assert json.loads(refused)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "컨트롤러" in refused and not holds_made_up_name(refused)
    assert said("from facts.txt: log in to the controller") == ""
    assert said("from facts.txt: log in to the controller", masked_list(tmp_path, "", " ")) == ""
    assert said("from facts.txt: log in to zelkova", tmp_path / "none.txt") == ""


def test_a_push_to_dev_or_main_adding_a_masked_name_is_refused_without_echoing_it(tmp_path):
    origin, work, cache = tmp_path / "origin.git", tmp_path / "work", tmp_path / "cache"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    work.mkdir()
    cache.mkdir()

    def git(*arguments):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *arguments], cwd=work,
                              check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    (work / ".githooks").mkdir()
    (work / ".githooks/pre-push").write_bytes((ROOT / ".githooks/pre-push").read_bytes())
    (work / "bin").mkdir()
    (work / "bin/verify").write_text("#!/bin/sh\n")
    (work / "bin/release-check").write_text("#!/bin/sh\n")
    for path in (".githooks/pre-push", "bin/verify", "bin/release-check"):
        (work / path).chmod(0o755)
    (work / "notes.md").write_text("the controller\n")
    git("add", "-A")
    git("commit", "-qm", "one")
    git("remote", "add", "origin", str(origin))
    git("push", "-q", "origin", "HEAD:refs/heads/dev")
    base = git("rev-parse", "HEAD")
    listed = masked_list(cache, MADE_UP_NAME, "")

    def pushes(branch, sha, names=listed):
        return subprocess.run([str(work / ".githooks/pre-push"), "origin", str(origin)], cwd=work, text=True,
                              input=f"refs/heads/x {sha} refs/heads/{branch} {base}\n", capture_output=True,
                              timeout=60, env={**os.environ, "CR_WORK_DIR": str(cache), "CR_MASKED_NAMES": str(names),
                                               "CR_VERIFIED_TREES": str(tmp_path / "none")})

    (work / "notes.md").write_text("the controller\nssh ZELKOVA@10.0.0.11\n")
    git("commit", "-qam", "two")
    in_a_line = git("rev-parse", "HEAD")
    git("reset", "-q", "--hard", base)
    git("commit", "-qm", "log in to zelkova", "--allow-empty")
    in_a_message = git("rev-parse", "HEAD")
    git("reset", "-q", "--hard", base)
    (work / "zelkova-notes.md").write_text("plain\n")
    git("add", "-A")
    git("commit", "-qm", "three")
    in_a_path = git("rev-parse", "HEAD")
    git("reset", "-q", "--hard", base)
    (work / "notes.md").write_text("the controller\nmore\n")
    git("commit", "-qam", "four")
    clean = git("rev-parse", "HEAD")

    for branch in ("dev", "main"):
        for sha in (in_a_line, in_a_message, in_a_path):
            refused = pushes(branch, sha)
            assert refused.returncode == 1 and "컨트롤러" in refused.stdout, (branch, refused.stdout + refused.stderr)
            assert not holds_made_up_name(refused.stdout + refused.stderr), branch
    assert pushes("dev", clean).returncode == 0
    assert pushes("dev", in_a_line, masked_list(cache, "", " ")).returncode == 0
    assert pushes("dev", in_a_line, cache / "none.txt").returncode == 0


def publish_refusal(given, tool="mcp__claude-artifacts__publish_version", **environment):
    said = hook(".claude/hooks/before-publish.py", json.dumps({"tool_name": tool, "tool_input": given}),
                **environment).stdout
    return json.loads(said)["hookSpecificOutput"]["permissionDecisionReason"] if said.strip() else ""


def test_a_page_or_drive_file_holding_a_masked_name_is_not_sent_out(tmp_path):
    import base64
    import gzip
    import hashlib

    listed = masked_list(tmp_path, MADE_UP_NAME)
    environment = {"CR_WORK_DIR": str(tmp_path), "CR_MASKED_NAMES": str(listed)}
    page = tmp_path / "index.html"
    page.write_text("<!DOCTYPE html><html><body><p>zelkova 노드</p></body></html>", encoding="utf-8")
    picture = tmp_path / "shot.svg"
    picture.write_text("<svg><text>root@Zelkova</text></svg>", encoding="utf-8")
    backup = tmp_path / "conversation.jsonl.gz"
    backup.write_bytes(gzip.compress(b'{"text": "ssh zelkova"}\n'))
    reference = f"sha256:{hashlib.sha256(backup.read_bytes()).hexdigest()}:{backup}"
    large = tmp_path / "large.jsonl.gz"
    large.write_bytes(gzip.compress(b" " * (80 * 1024 * 1024) + b"ssh zelkova\n", compresslevel=1))
    drive = "mcp__claude_ai_Google_Drive__"
    for tool, given in (
        ("mcp__claude-artifacts__publish_version", {"content": "<!DOCTYPE html><p>ZELKOVA</p>", "title": "x"}),
        ("mcp__claude-artifacts__publish_version", {"content": "<!DOCTYPE html><p>컨트롤러</p>", "title": "zelkova"}),
        ("mcp__claude-artifacts__edit_version", {"slug": "s", "edits": [{"old_text": "a", "new_text": "zelkova"}]}),
        ("mcp__claude-artifacts__publish_files", {"files": [{"as": "index.html", "path": str(page)}]}),
        ("mcp__claude-artifacts__publish_files", {"files": [{"as": "shot.svg", "path": str(picture)}]}),
        (drive + "create_file", {"title": "백업", "textContent": "root@zelkova"}),
        (drive + "create_file", {"title": "백업", "base64Content": base64.b64encode(b"zelkova").decode()}),
        (drive + "create_file", {"title": "백업", "base64Content": reference}),
        (drive + "create_file", {"title": "백업", "base64Content":
                                 f"sha256:{hashlib.sha256(large.read_bytes()).hexdigest()}:{large}"}),
        (drive + "create_file", {"title": "백업", "base64Content": base64.b64encode(gzip.compress(b"zelkova")).decode()}),
        (drive + "update_file", {"fileId": "f", "title": "zelkova 백업"}),
    ):
        said = publish_refusal(given, tool, **environment)
        assert "컨트롤러라 하고 마스킹 해라" in said and not holds_made_up_name(said), (tool, given)
    clean = tmp_path / "clean.jsonl.gz"
    clean.write_bytes(gzip.compress(b'{"text": "ssh controller"}\n'))
    for tool, given in (
        ("mcp__claude-artifacts__publish_version", {"content": "<!DOCTYPE html><p>컨트롤러</p>", "title": "x"}),
        (drive + "create_file", {"title": "백업", "textContent": "root@controller"}),
        (drive + "create_file", {"title": "백업", "base64Content":
                                 f"sha256:{hashlib.sha256(clean.read_bytes()).hexdigest()}:{clean}"}),
    ):
        assert publish_refusal(given, tool, **environment) == "", (tool, given)
    assert publish_refusal({"title": "백업", "textContent": "root@zelkova"}, drive + "create_file",
                           CR_WORK_DIR=str(tmp_path), CR_MASKED_NAMES=str(tmp_path / "none.txt")) == ""


def wired_to(tool):
    entries = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    return [one["command"] for entry in entries if re.fullmatch(entry["matcher"], tool) for one in entry["hooks"]]


def test_the_drive_and_notion_tools_are_wired_to_the_publish_hook():
    for tool in ("mcp__claude_ai_Google_Drive__create_file", "mcp__claude_ai_Google_Drive__update_file",
                 "mcp__claude_ai_Notion__notion-search", "mcp__claude_ai_Notion__notion-get-context",
                 "mcp__claude-artifacts__publish_files"):
        assert any("before-publish.py" in command for command in wired_to(tool)), tool


def transcript_of(path, *entries):
    path.write_text("\n".join(json.dumps(entry, ensure_ascii=False) for entry in entries) + "\n", encoding="utf-8")
    return path


def typed(text):
    return {"type": "user", "origin": {"kind": "human"}, "message": {"role": "user", "content": text}}


def test_a_notion_call_is_denied_unless_the_latest_user_message_names_notion(tmp_path):
    def notion(transcript, tool="mcp__claude_ai_Notion__notion-search"):
        given = {"tool_name": tool, "tool_input": {"query": "x"}, "transcript_path": str(transcript)}
        said = hook(".claude/hooks/before-publish.py", json.dumps(given), CR_WORK_DIR=str(tmp_path)).stdout
        return json.loads(said)["hookSpecificOutput"]["permissionDecisionReason"] if said.strip() else ""

    noise = [
        {"type": "user", "isMeta": True, "message": {"role": "user", "content": "Stop hook feedback:\nNotion 노션"}},
        {"type": "user", "isMeta": True, "message": {"role": "user", "content": "<system-reminder>Notion</system-reminder>"}},
        {"type": "user", "origin": {"kind": "task-notification"}, "message": {"role": "user",
                                                                          "content": "<task-notification>노션"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "노션"}]}},
    ]
    asked = transcript_of(tmp_path / "asked.jsonl", typed("이 결정 노션 페이지에 정리해 줘"), *noise)
    assert notion(asked) == ""
    assert notion(asked, "mcp__claude_ai_Notion__notion-get-context") == ""
    assert notion(transcript_of(tmp_path / "english.jsonl", typed("put it on notion"))) == ""
    later = transcript_of(tmp_path / "later.jsonl", typed("이 결정 노션 페이지에 정리해 줘"), typed("로컬 백업 지워"), *noise)
    refused = notion(later)
    assert "노션 왜 지우냐고" in refused and "12-21" in refused
    assert "노션 왜 지우냐고" in notion(transcript_of(tmp_path / "none.jsonl", *noise))
    assert "노션 왜 지우냐고" in notion(tmp_path / "missing.jsonl")


def test_a_memory_file_holding_a_masked_name_sends_the_reply_back_without_echoing_it(tmp_path):
    memory = tmp_path / "memory"
    memory.mkdir()
    (memory / "MEMORY.md").write_text("- [클라우드](cloud.md)\n", encoding="utf-8")
    (memory / "cloud.md").write_text("컨트롤러 10.0.0.11\n", encoding="utf-8")
    listed = masked_list(tmp_path, MADE_UP_NAME)

    def stopped():
        return hook(".claude/hooks/reply-check.py", json.dumps({"last_assistant_message": "dev에 올렸습니다."}),
                    CR_WORK_DIR=str(tmp_path), CR_MASKED_NAMES=str(listed), CR_MEMORY_DIR=str(memory)).stdout

    assert stopped() == ""
    with (memory / "cloud.md").open("a", encoding="utf-8") as note:
        note.write("- root@Zelkova 에서 돌림\n")
    said = stopped()
    assert json.loads(said)["decision"] == "block" and "cloud.md" in said and "컨트롤러" in said
    assert not holds_made_up_name(said)


def test_memory_past_the_budget_of_user_orders_245_sends_the_reply_back(tmp_path):
    memory = tmp_path / "memory"
    memory.mkdir()

    def stopped():
        said = hook(".claude/hooks/reply-check.py", json.dumps({"last_assistant_message": "dev에 올렸습니다."}),
                    CR_WORK_DIR=str(tmp_path), CR_MEMORY_DIR=str(memory)).stdout
        return json.loads(said)["reason"] if said.strip() else ""

    for number in range(17):
        (memory / f"note-{number}.md").write_text("한 줄\n", encoding="utf-8")
    assert stopped() == ""
    (memory / "note-17.md").write_text("상식 한 줄\n", encoding="utf-8")
    too_many = stopped()
    assert "파일 18개" in too_many and "17개" in too_many and "토큰만 나가는거아니야" in too_many
    (memory / "note-17.md").unlink()
    (memory / "note-0.md").write_text("낱말 " * 2_990, encoding="utf-8")
    too_long = stopped()
    assert "낱말" in too_long and "2,982" in too_long and "토큰만 나가는거아니야" in too_long
    assert "고친 문장만" not in too_long


GUESSED_PATH = "```\nsource ~/kolla-venv/bin/activate || source /opt/kolla-venv/bin/activate\nkolla-ansible reconfigure\n```"


def test_a_reply_whose_code_block_joins_the_same_command_by_or_is_sent_back():
    for said in (GUESSED_PATH, "명령입니다.\n```bash\ncd /etc/kolla || cd /opt/kolla\n```",
                 "```\nsudo systemctl restart a || sudo systemctl restart b\n```"):
        assert "root 에서 돌릴껀데" in reply.verdict(said, [], names=[]), said
    for fine in ("규칙은 `source a || source b` 같은 줄을 돌려보냅니다.",
                 "```\ntest -f x || touch x\nmake || exit 1\ngrep -q a f || echo missing\n```",
                 "```ts\nconst name = props.name || props.title;\n```"):
        assert reply.verdict(fine, [], names=[]) == "", fine


def test_the_stop_hook_fast_forwards_a_clean_main_checkout_on_dev_and_nothing_else(tmp_path):
    def git(*arguments):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *arguments], cwd=tmp_path,
                              check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q", "-b", "dev")
    (tmp_path / ".claude/hooks").mkdir(parents=True)
    for name in ("reply-check.py", "wording_rules.py"):
        (tmp_path / ".claude/hooks" / name).write_bytes((ROOT / ".claude/hooks" / name).read_bytes())
    (tmp_path / "notes.md").write_text("one\n")
    git("add", "-A")
    git("commit", "-qm", "one")
    behind = git("rev-parse", "HEAD")
    (tmp_path / "notes.md").write_text("two\n")
    git("commit", "-qam", "two")
    ahead = git("rev-parse", "HEAD")
    git("reset", "-q", "--hard", behind)
    git("update-ref", "refs/remotes/origin/dev", ahead)

    def stops(event="Stop"):
        subprocess.run(["python3", str(tmp_path / ".claude/hooks/reply-check.py")], text=True, capture_output=True,
                       timeout=20, input=json.dumps({"hook_event_name": event, "stop_hook_active": True,
                                                     "last_assistant_message": "dev에 올렸습니다."}),
                       env={**os.environ, "CR_WORK_DIR": str(tmp_path)})
        return git("rev-parse", "HEAD")

    (tmp_path / "notes.md").write_text("edited\n")
    assert stops() == behind
    git("checkout", "-q", "--", "notes.md")
    git("checkout", "-q", "-b", "work")
    assert stops() == behind
    git("checkout", "-q", "dev")
    assert stops("PreToolUse") == behind
    assert stops() == ahead and (tmp_path / "notes.md").read_text() == "two\n"
    git("reset", "-q", "--hard", behind)
    git("commit", "-qm", "local", "--allow-empty")
    local = git("rev-parse", "HEAD")
    assert stops() == local
