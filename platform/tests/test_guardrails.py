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
    no_rulings = tmp_path / "DECISIONS.md"
    no_rulings.write_text("# Decisions\n", encoding="utf-8")
    argv = ["--fast", "--orders", str(written), "--decisions", str(no_rulings)]

    assert orders.main(argv) == 1
    written.write_text(ORDERS.splitlines()[0] + "\n|---|\n| 1 | a | b | 끝남 | c | fast `true` | d |\n", encoding="utf-8")
    assert orders.main(argv) == 0


DECISIONS = """# Decisions

## 2026-11-19 — Too old to count

The user: "옛날 판정".

## 2026-11-27 — A pvp round is not a problem

The user: "pvp는 문제가 아니잖아".

## 2026-11-28 — Kali's web proxy is `web-proxy.py`

A rename with no quote.

## 2026-11-29 — External access: WireGuard only

The 2026-11-25 ruling
("그냥 와이어가드로 하면 되는거아니야?") stands.
"""


def test_a_ruling_that_quotes_the_user_needs_an_orders_row_naming_its_date_and_subject(tmp_path):
    rulings = orders.rulings_in(DECISIONS)
    covered = ORDERS + "| 9 | 포트 | 11-29 | 남음 | DECISIONS 11-29 「External access: WireGuard only」 | | |\n"

    assert [(ruling.date, ruling.quote) for ruling in rulings] == [
        ("2026-11-27", "pvp는 문제가 아니잖아"), ("2026-11-29", "그냥 와이어가드로 하면 되는거아니야?")]
    assert [ruling.subject for ruling in orders.uncovered(rulings, covered)] == ["A pvp round is not a problem"]
    written, decisions = tmp_path / "user-orders.md", tmp_path / "DECISIONS.md"
    written.write_text(ORDERS.splitlines()[0] + "\n|---|\n| 1 | a | b | 끝남 | c | fast `true` | d |\n", encoding="utf-8")
    decisions.write_text(DECISIONS, encoding="utf-8")
    assert orders.main(["--fast", "--orders", str(written), "--decisions", str(decisions)]) == 1


def test_a_check_reading_the_pvp_check_files_is_refused():
    order = orders.Order("1", "demo", "끝남", "test -s ~/.cache/fsl-work/pvp-check/w1/checks.json", True, "")
    outcome = orders.checked(order, 5)

    assert outcome.result == "fail" and outcome.defect and "pvp-check" in outcome.detail



def test_the_stop_check_says_so_when_the_ledger_cannot_be_read(tmp_path):
    said = hook(".claude/hooks/orders-stop.sh", "{}", CR_WORK_DIR=str(tmp_path), CLAUDE_PROJECT_DIR=str(ROOT))
    told = json.loads(said.stdout)
    assert "decision" not in told and "user-orders.md" in told["systemMessage"] and "읽지 못했" in told["systemMessage"]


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
    problems = release.problems_of("v1.0.0", Path("/nonexistent"), "", "", ledger, "")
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


def test_a_question_without_its_context_is_sent_back_and_one_with_it_passes():
    assert "빠졌습니다" in reply.verdict("배포할까요?", [])
    assert reply.verdict("질문: 배포할지. 영향: VM이 20분 멈춤. 추천: 지금(`bin/facts`: slot 4개 free). 할까요?",
                         []) == ""
    assert "답이 없으면" not in reply.verdict("배포할까요?", [])
    assert "AskUserQuestion" in reply.verdict("배포할까요?", [])
    assert reply.verdict("dev에 올렸습니다.", []) == ""
    assert reply.verdict("`ls?` 를 돌렸습니다.", []) == ""


def test_more_than_three_questions_at_once_are_sent_back():
    context = "질문: 무엇을 할지. 영향: x. 추천: y(`bin/facts`: free)."

    assert "3개까지" in reply.verdict(context + " A 할까요? B 할까요? C 할까요? D 할까요?", [])
    assert reply.verdict(context + " A 할까요? B 할까요? C 할까요?", []) == ""


def test_a_recommendation_in_a_question_needs_a_basis_on_its_line():
    asked = "질문: 배포할지. 영향: VM 20분 멈춤. 할까요?\n추천: 지금{basis}"

    assert "근거가 없습니다" in reply.verdict(asked.format(basis=""), [])
    for basis in ("(bin/verify:31)", "(`bin/facts` 결과: slot 1 free)", '("pvp 15분" 사용자 11-28)',
                  "(https://docs.suricata.io/)"):
        assert reply.verdict(asked.format(basis=basis), []) == "", basis


def test_a_command_for_the_user_to_run_says_what_was_checked_and_what_was_not():
    assert "확인, 미확인이(가) 없습니다" in reply.verdict("`bin/cloud up` 을 실행해 주세요.", [])
    assert "확인이(가) 없습니다" in reply.verdict("`bin/cloud up` 을 실행해 주세요. 미확인: Heat 쪽 쿼터.", [])
    assert reply.verdict("`bin/cloud up` 을 실행해 주세요. 확인: 템플릿 렌더링. 미확인: Heat 쪽 쿼터.",
                         []) == ""
    assert reply.verdict("`bin/cloud up` 을 실행해 주세요.\n\n| 확인 | 미확인 |\n|---|---|\n| 템플릿 | 쿼터 |", []) == ""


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
        return json.loads(said)["hookSpecificOutput"].get("permissionDecision", "allow")

    assert decision("see facts.txt") == "deny"
    (tmp_path / "facts.txt").write_text("facts")
    assert decision("do the thing") == "deny"
    assert decision("from ~/.cache/fsl-work/facts.txt: dev is at x") == "allow"
    old = time.time() - 31 * 60
    os.utime(tmp_path / "facts.txt", (old, old))
    assert decision("see facts.txt") == "deny"


def test_a_brief_reaching_the_platform_vm_must_forbid_chown_under_opt_cr(tmp_path):
    (tmp_path / "facts.txt").write_text("facts")

    def decision(prompt):
        said = hook(".claude/hooks/before-delegate.sh", json.dumps({"tool_input": {"prompt": prompt}}),
                    CR_WORK_DIR=str(tmp_path)).stdout
        return json.loads(said)["hookSpecificOutput"].get("permissionDecision", "allow")

    assert decision("facts.txt: run ssh ubuntu@192.168.2.247 'ls /opt/cr'") == "deny"
    assert decision("facts.txt: edit /opt/cr/.env") == "deny"
    assert decision("facts.txt: run ssh ubuntu@192.168.2.247 ls\nNever chown anything under /opt/cr.") == "allow"
    assert decision("facts.txt: slots (http://192.168.2.247:8000) are free") == "allow"


def test_a_message_to_a_running_agent_is_held_only_to_the_chown_line(tmp_path):
    def decision(message):
        said = hook(".claude/hooks/before-delegate.sh",
                    json.dumps({"tool_name": "SendMessage", "tool_input": {"to": "a", "message": message}}),
                    CR_WORK_DIR=str(tmp_path)).stdout
        return json.loads(said)["hookSpecificOutput"]["permissionDecision"] if said.strip() else "allow"

    assert decision("also restart the platform: ssh ubuntu@192.168.2.247 'cd /opt/cr'") == "deny"
    assert decision("ssh ubuntu@192.168.2.247 ls. Never chown anything under /opt/cr.") == "allow"
    assert decision("stop after the unit tests") == "allow"
    matcher = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"][0]["matcher"]
    assert "SendMessage" in matcher.split("|")


def test_an_allowed_brief_carries_the_words_the_user_asked_about(tmp_path):
    (tmp_path / "facts.txt").write_text("facts")
    (tmp_path / "asked-words.txt").write_text("대본\n\n그룹\n", encoding="utf-8")
    said = json.loads(hook(".claude/hooks/before-delegate.sh",
                           json.dumps({"tool_input": {"prompt": "see facts.txt", "description": "x"}}),
                           CR_WORK_DIR=str(tmp_path)).stdout)["hookSpecificOutput"]

    assert said["permissionDecision"] == "allow"
    assert said["updatedInput"]["description"] == "x"
    assert said["updatedInput"]["prompt"].startswith("see facts.txt\n\n")
    assert "대본, 그룹" in said["updatedInput"]["prompt"]


def test_pgrep_and_pkill_by_command_line_are_denied():
    def denied(command):
        said = hook(".claude/hooks/before-bash.sh", json.dumps({"tool_input": {"command": command}})).stdout
        return bool(said) and json.loads(said)["hookSpecificOutput"]["permissionDecision"] == "deny"

    assert [denied(command) for command in (
        "pkill -f bin/acceptance", "pgrep -af verify", "sudo pkill -9 -f x", "ls && pgrep -x sshd", "grep -f list x",
        "echo pkill",
    )] == [True, True, True, False, False, False]
    assert [denied(command) for command in (
        "pgrep -u ubuntu -f bin/acceptance", "pkill --full acceptance", "ssh h 'sudo pkill -f x'",
        'bash -c "pkill -f x"', "x=$(timeout 5 pgrep -f y)", "A=1 /usr/bin/pkill -f y",
        "sudo -u root pkill -f x", "timeout -s KILL 5 pgrep -f y",
    )] == [True] * 8
    assert [denied(command) for command in (
        "grep -n 'pkill -f' CLAUDE.md", "git log --grep 'pgrep -f'", 'grep -nE "a|pgrep -f|b" CLAUDE.md',
        "git commit -m 'no pkill -f here'", "pgrep -x nginx", 'grep -c "pkill -f" CLAUDE.md',
        "git log -c 'pgrep -f'",
    )] == [False] * 7
    assert denied("sudo -u ubuntu bash -lc 'pkill -f x'") and denied("eval 'pkill -f x'")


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


open_checks = load("cr_open_checks", ROOT / ".claude/hooks/open-checks.py")
URLLIB_403 = {
    "session_id": "s1", "hook_event_name": "PostToolUseFailure", "tool_name": "Bash", "tool_use_id": "toolu_1",
    "tool_input": {"command": "PW=$(~/.cache/fsl-work/pw r49-joiner) timeout 90 python3 - <<'EOF'\n"
                              "import urllib.request\nB=\"https://fsl.aps.or.kr\"\n"
                              "urllib.request.urlopen(B+\"/api/auth/csrf/\")\nEOF"},
    "error": "Exit code 1\nTraceback (most recent call last):\n  File \"<stdin>\", line 13, in <module>\n"
             "urllib.error.HTTPError: HTTP Error 403: Forbidden",
    "is_interrupt": False,
}
VM_CURL = {
    "session_id": "s1", "hook_event_name": "PostToolUse", "tool_name": "Bash",
    "tool_input": {"command": "timeout 15 curl -sS -i http://192.168.2.247:8000/api/auth/csrf/ | head -15"},
    "tool_response": {"stdout": "HTTP/1.1 200 OK\nServer: nginx\n", "stderr": "", "interrupted": False,
                      "isImage": False, "noOutputExpected": False},
}
CLOUDFLARE_REPLY = ("시험은 플랫폼 VM 주소(192.168.2.247:8000)로 직접 했습니다. 공개 주소로 Python 스크립트를 보내면 "
                    "Cloudflare가 403으로 거부했기 때문입니다.")
DOCS_TABLE = """문서 네 개는 다시 쓰고 코드와 대조하는 것까지 끝났습니다.

| 문서 | 바뀐 것 | 확인하지 못한 것 |
|---|---|---|
| README | 맨 앞에 제품 소개를 넣음 | quota 수치, 사이트 창 CSP 문자열 |
| docs/state/now.md | 12-05 배포 기준으로 새로 씀 | 공유기 포트 포워딩 |
| docs/STATE.md | 배포 기록을 표로 정리 | 12-02~12-04 배포 시각 |
| docs/ARCHITECTURE.md | 용어 표를 넣음 | OPENSTACK.md 각 절 내용 |
"""


def open_check(payload, work):
    said = hook(".claude/hooks/open-checks.py", json.dumps(payload, ensure_ascii=False), CR_WORK_DIR=str(work))
    return json.loads(said.stdout) if said.stdout.strip() else None


def stop(work, reply, session="s1"):
    return open_check({"session_id": session, "hook_event_name": "Stop", "stop_hook_active": False,
                       "last_assistant_message": reply}, work)


def notification(tmp_path, report):
    output = tmp_path / "task.output"
    output.write_text(json.dumps({"result": [{"doc": "README.md", "check": report}]}, ensure_ascii=False))
    return {"session_id": "s1", "hook_event_name": "UserPromptSubmit",
            "prompt": f"<task-notification>\n<task-id>wtnek5jq7</task-id>\n<output-file>{output}</output-file>\n"
                      "<status>completed</status>\n</task-notification>"}


def test_a_failed_request_holds_the_reply_until_someone_looks_at_who_answered(tmp_path):
    said = open_check(URLLIB_403, tmp_path)
    assert said["hookSpecificOutput"]["hookEventName"] == "PostToolUseFailure"
    assert ".claude/bin/probe https://fsl.aps.or.kr" in said["hookSpecificOutput"]["additionalContext"]
    assert open_check(VM_CURL, tmp_path) is None
    held = stop(tmp_path, CLOUDFLARE_REPLY)
    assert held["decision"] == "block" and "fsl.aps.or.kr" in held["reason"]


def test_the_same_open_items_hold_the_stop_once_in_a_row_and_stay_for_the_next_reply(tmp_path):
    open_check(URLLIB_403, tmp_path)
    assert stop(tmp_path, CLOUDFLARE_REPLY)["decision"] == "block"
    again = {"session_id": "s1", "hook_event_name": "Stop", "stop_hook_active": True,
             "last_assistant_message": CLOUDFLARE_REPLY}
    assert open_check(again, tmp_path) is None
    assert open_check(again, tmp_path) is None
    assert stop(tmp_path, CLOUDFLARE_REPLY)["decision"] == "block"
    open_check({**URLLIB_403, "tool_input": {"command": "curl -fsS https://other.example.org/x"}}, tmp_path)
    held = open_check(again, tmp_path)
    assert held["decision"] == "block" and "other.example.org" in held["reason"]


def test_a_probe_or_a_later_success_from_the_same_host_clears_the_request(tmp_path):
    open_check(URLLIB_403, tmp_path)
    open_check({**VM_CURL, "tool_input": {"command": ".claude/bin/probe https://fsl.aps.or.kr/api/auth/csrf/"},
                "tool_response": {"stdout": "urllib 1: 403 server=cloudflare\nanswered: cloudflare"}}, tmp_path)
    assert stop(tmp_path, CLOUDFLARE_REPLY) is None
    open_check({**URLLIB_403, "session_id": "s2"}, tmp_path)
    open_check({**VM_CURL, "session_id": "s2",
                "tool_input": {"command": "curl -sS -i https://fsl.aps.or.kr/api/auth/csrf/"},
                "tool_response": {"stdout": "HTTP/2 200\nserver: cloudflare\n"}}, tmp_path)
    assert stop(tmp_path, CLOUDFLARE_REPLY, session="s2") is None


def test_an_entry_older_than_two_hours_no_longer_holds_the_reply(tmp_path, monkeypatch):
    monkeypatch.setenv("CR_WORK_DIR", str(tmp_path))
    now = time.time()
    open_checks.handle(URLLIB_403, now - open_checks.EXPIRE_SECONDS - 1)
    stopping = {"session_id": "s1", "hook_event_name": "Stop", "last_assistant_message": CLOUDFLARE_REPLY}
    assert open_checks.handle(stopping, now) is None
    open_checks.handle(URLLIB_403, now - 60)
    assert open_checks.handle(stopping, now)["decision"] == "block"


def test_a_curl_that_prints_a_refusal_code_without_failing_opens_an_entry(tmp_path):
    said = open_check({**VM_CURL, "tool_input": {
        "command": "curl -s -o /dev/null -w '%{http_code}\\n' https://fsl.aps.or.kr/api/auth/register/"},
        "tool_response": {"stdout": "403\n", "stderr": ""}}, tmp_path)
    assert "probe https://fsl.aps.or.kr/api/auth/register/" in said["hookSpecificOutput"]["additionalContext"]
    assert stop(tmp_path, "등록 화면을 고쳤습니다.")["decision"] == "block"
    assert open_check({**VM_CURL, "tool_input": {"command": "cd platform && uv run pytest -q tests/test_x.py"},
                       "tool_response": {"stdout": "HTTP/1.1 503 Service Unavailable"}}, tmp_path / "other") is None


def test_unchecked_items_in_an_agent_report_hold_the_reply_that_relays_them(tmp_path):
    report = ("**확인 못 한 것**\n- WAF `sed -i` 실패가 레포에서 고쳐졌는지\n- 12-05 배포를 어떤 방식으로 했는지\n"
              "- 공유기 포트 포워딩\n\n확인하지 못한 것: quota 수치(인스턴스 17개, 보안 그룹 9개), 사이트 창 CSP 문자열")
    said = open_check(notification(tmp_path, report), tmp_path)
    assert "quota" in said["hookSpecificOutput"]["additionalContext"]
    ledger = json.loads((tmp_path / "open-checks/s1.json").read_text(encoding="utf-8"))
    assert len(ledger["entries"]) == 5
    held = stop(tmp_path, DOCS_TABLE)
    assert held["decision"] == "block" and "quota" in held["reason"]
    open_check({**VM_CURL, "tool_input": {"command": "~/.cache/fsl-work/osc/bin/openstack quota show"},
                "tool_response": {"stdout": "instances 17"}}, tmp_path)
    ledger = json.loads((tmp_path / "open-checks/s1.json").read_text(encoding="utf-8"))
    assert len(ledger["entries"]) == 4
    assert open_checks.unverified_items(DOCS_TABLE) == [
        "quota 수치", "사이트 창 CSP 문자열", "공유기 포트 포워딩", "12-02~12-04 배포 시각", "OPENSTACK.md 각 절 내용"]


def test_when_the_user_said_to_stop_each_item_may_carry_its_command_instead(tmp_path):
    open_check(notification(tmp_path, "확인 못 한 것: 공유기 포트 포워딩"), tmp_path)
    open_check({"session_id": "s1", "hook_event_name": "UserPromptSubmit",
                "prompt": "지금 하지 말고 일단 묻는말이나 대답해"}, tmp_path)
    assert stop(tmp_path, "공유기 포트 포워딩은 확인하지 않았습니다.")["decision"] == "block"
    assert stop(tmp_path, "공유기 포트 포워딩은 `ssh ubuntu@192.168.2.247 sudo iptables -t nat -S | grep 포트` "
                          "로 확인할 수 있습니다.") is None


def test_an_agent_report_with_unchecked_items_goes_back_unless_each_names_a_command_it_ran_and_why(tmp_path):
    transcript = tmp_path / "agent.jsonl"
    transcript.write_text(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "name": "Bash", "id": "t1",
         "input": {"command": "~/.cache/fsl-work/osc/bin/openstack quota show -f json"}}]}}))
    payload = {"session_id": "s1", "hook_event_name": "SubagentStop", "stop_hook_active": False,
               "agent_id": "a1", "agent_type": "workflow-subagent", "agent_transcript_path": str(transcript),
               "last_assistant_message": "README를 점검했습니다.\n\n**확인하지 못한 것:** quota 수치(인스턴스 17개, "
                                         "보안 그룹 9개)는 기존 문장을 그대로 두었습니다."}
    held = open_check(payload, tmp_path)
    assert held["decision"] == "block" and "quota" in held["reason"]
    payload["last_assistant_message"] = (
        "**확인하지 못한 것:**\n- quota 수치: `~/.cache/fsl-work/osc/bin/openstack quota show -f json` 가 403을 "
        "돌려줌, 관리자 권한은 사용자 PC에만 있음")
    assert open_check(payload, tmp_path) is None
    payload["last_assistant_message"] = "**확인하지 못한 것:**\n- quota 수치: `openstack limits show --absolute` 사용자 PC에만 있음"
    assert open_check(payload, tmp_path)["decision"] == "block"


def test_tool_calls_inside_an_agent_never_touch_the_main_ledger(tmp_path):
    assert open_check({**URLLIB_403, "agent_id": "a1", "agent_type": "workflow-subagent"}, tmp_path) is None
    assert not (tmp_path / "open-checks/s1.json").exists()
    assert stop(tmp_path, CLOUDFLARE_REPLY) is None


def ran(work, command, output, event="PostToolUse", session="s1", **extra):
    payload = {"session_id": session, "hook_event_name": event, "tool_name": "Bash", "tool_input": {"command": command}}
    if event == "PostToolUseFailure":
        payload["error"] = output
    else:
        payload["tool_response"] = {"stdout": output, "stderr": "", **extra}
    return open_check(payload, work)


def open_keys(work, session="s1"):
    path = work / f"open-checks/{session}.json"
    return [entry["key"] for entry in json.loads(path.read_text(encoding="utf-8"))["entries"]] if path.exists() else []


def test_a_failure_with_no_address_in_the_command_still_opens_by_command_or_ssh_host(tmp_path):
    said = ran(tmp_path, "python3 fetch.py", "Traceback\nurllib.error.HTTPError: HTTP Error 403: Forbidden",
               "PostToolUseFailure")
    assert "HTTP Error 403" in said["hookSpecificOutput"]["additionalContext"]
    assert open_keys(tmp_path) == ["command: python3 fetch.py"]
    ran(tmp_path, "ssh ubuntu@192.168.2.247 uptime",
        "ssh: connect to host 192.168.2.247 port 22: Connection timed out", "PostToolUseFailure")
    assert "ssh 192.168.2.247" in open_keys(tmp_path)
    ran(tmp_path, ".claude/bin/probe http://192.168.2.247/", "curl 1: 200\nanswered: origin, Server: nginx")
    assert open_keys(tmp_path) == ["ssh 192.168.2.247"]
    ran(tmp_path, "ssh -o BatchMode=yes -o ConnectTimeout=10 192.168.2.247 true", "")
    assert open_keys(tmp_path) == []


def test_an_ssh_failure_points_at_an_ssh_check_and_an_http_answer_does_not_clear_it(tmp_path):
    said = ran(tmp_path, "ssh ubuntu@10.0.0.99 uptime", "ssh: connect to host 10.0.0.99 port 22: Connection timed out",
               "PostToolUseFailure")
    told = said["hookSpecificOutput"]["additionalContext"]
    assert "ssh -o BatchMode=yes -o ConnectTimeout=10 10.0.0.99 true" in told and "bin/probe" not in told
    ran(tmp_path, ".claude/bin/probe http://10.0.0.99/", "curl 1: 200\nanswered: origin, Server: Apache")
    assert open_keys(tmp_path) == ["ssh 10.0.0.99"]


def test_the_probe_names_the_server_that_answered_instead_of_assuming_the_waf():
    probe = load("cr_probe", ROOT / ".claude/bin/probe")
    answers = [{"status": 200, "headers": {"server": "Apache"}}, {"status": 403, "headers": {}}]
    assert probe.who_answered(answers, []) == "origin, Server: Apache, no Server header"
    assert probe.who_answered([{"status": 403, "headers": {"server": "cloudflare", "cf-mitigated": "challenge"}}],
                              []) == "cloudflare"


def test_a_failed_workflow_holds_the_reply_until_the_reply_names_it(tmp_path):
    prompt = ("<task-notification>\n<task-id>w0rm9k23y</task-id>\n<status>completed</status>\n"
              "<failures>[rebake-replace] failed: API Error: Can't reach the API server (EAI_AGAIN)</failures>\n"
              "<agents_error>1</agents_error>\n</task-notification>")
    said = open_check({"session_id": "s1", "hook_event_name": "UserPromptSubmit", "prompt": prompt}, tmp_path)
    assert "w0rm9k23y" in said["hookSpecificOutput"]["additionalContext"]
    assert open_keys(tmp_path) == ["run w0rm9k23y"]
    assert stop(tmp_path, "다 끝났습니다.")["decision"] == "block"
    assert stop(tmp_path, "rebake-replace 에이전트가 DNS 오류로 죽어 다시 돌립니다.") is None
    assert open_keys(tmp_path) == []
    clean = prompt.replace("<failures>[rebake-replace] failed: API Error: Can't reach the API server (EAI_AGAIN)"
                           "</failures>", "").replace("<agents_error>1", "<agents_error>0")
    assert open_check({"session_id": "s1", "hook_event_name": "UserPromptSubmit", "prompt": clean}, tmp_path) is None
    assert open_keys(tmp_path) == []
    empty = prompt.replace("[rebake-replace] failed: API Error: Can't reach the API server (EAI_AGAIN)", "\n")
    empty = empty.replace("<agents_error>1", "<agents_error>0")
    assert open_check({"session_id": "s1", "hook_event_name": "UserPromptSubmit", "prompt": empty}, tmp_path) is None
    assert open_keys(tmp_path) == []


def test_a_dns_failure_is_a_network_failure():
    for said in ("getaddrinfo EAI_AGAIN fsl.aps.or.kr", "Temporary failure in name resolution",
                 "Can't reach the API server"):
        assert open_checks.NETWORK_FAILURE.search(said), said


def test_skipped_tools_count_only_as_the_program_that_runs(tmp_path):
    assert ran(tmp_path, "curl -i https://fsl.aps.or.kr/x; echo pytest", "HTTP/2 403\n") is not None
    assert ran(tmp_path / "b", "echo curl https://fsl.aps.or.kr/x; uv run bin/cloud up", "HTTP/2 403") is None


def test_only_a_probe_that_answered_on_the_same_address_clears_a_request(tmp_path):
    ran(tmp_path, "curl -i https://fsl.aps.or.kr/api/x", "HTTP/2 403\n")
    ran(tmp_path, "echo probe fsl.aps.or.kr", "probe fsl.aps.or.kr")
    ran(tmp_path, ".claude/bin/probe https://fsl.aps.or.kr/api/x", "usage")
    ran(tmp_path, ".claude/bin/probe https://fsl.aps.or.kr/", "curl 1: 200\nanswered: origin nginx-modsecurity")
    assert open_keys(tmp_path) == ["fsl.aps.or.kr/api/x"]
    ran(tmp_path, ".claude/bin/probe https://fsl.aps.or.kr/api/x", "curl 1: 403\nanswered: cloudflare")
    assert open_keys(tmp_path) == []


def test_a_success_on_another_path_of_the_same_host_does_not_clear_the_failed_one(tmp_path):
    ran(tmp_path, "curl -sI https://fsl.aps.or.kr/api/x", "HTTP/2 403\n")
    ran(tmp_path, "curl -sI https://fsl.aps.or.kr/", "HTTP/2 200\n")
    assert open_keys(tmp_path) == ["fsl.aps.or.kr/api/x"]
    ran(tmp_path, "curl -sI https://fsl.aps.or.kr/api/x/", "HTTP/2 200\n")
    assert open_keys(tmp_path) == []


def test_a_web_fetch_failure_opens_its_address_and_a_later_fetch_of_it_clears_it(tmp_path):
    fetch = {"session_id": "s1", "hook_event_name": "PostToolUseFailure", "tool_name": "WebFetch",
             "tool_input": {"url": "https://fsl.aps.or.kr/docs", "prompt": "read"},
             "error": "Request failed with status code 403"}
    said = open_check(fetch, tmp_path)
    assert ".claude/bin/probe https://fsl.aps.or.kr/docs" in said["hookSpecificOutput"]["additionalContext"]
    assert open_keys(tmp_path) == ["fsl.aps.or.kr/docs"]
    open_check({**fetch, "hook_event_name": "PostToolUse", "tool_response": {"result": "ok"}}, tmp_path)
    assert open_keys(tmp_path) == []
    settings = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))["hooks"]
    assert all(settings[event][0]["matcher"] == "Bash|WebFetch" for event in ("PostToolUse", "PostToolUseFailure"))


def test_a_background_command_is_checked_when_its_notification_arrives(tmp_path):
    assert ran(tmp_path, "curl -i https://fsl.aps.or.kr/api/x", "", backgroundTaskId="b123") is None
    assert open_keys(tmp_path) == []
    output = tmp_path / "b123.output"
    output.write_text("HTTP/2 403\nserver: cloudflare\n")
    said = open_check({"session_id": "s1", "hook_event_name": "UserPromptSubmit",
                       "prompt": f"<task-notification>\n<task-id>b123</task-id>\n<output-file>{output}</output-file>\n"
                                 "<status>completed</status>\n<summary>Background command \"x\" completed (exit code 0)"
                                 "</summary>\n</task-notification>"}, tmp_path)
    assert "fsl.aps.or.kr/api/x" in said["hookSpecificOutput"]["additionalContext"]
    assert open_keys(tmp_path) == ["fsl.aps.or.kr/api/x"]


def test_wget_openstack_and_a_bare_cloudflare_body_are_failures(tmp_path):
    assert ran(tmp_path, "wget -q https://fsl.aps.or.kr/a", "ERROR 403: Forbidden.", "PostToolUseFailure")
    assert ran(tmp_path, "~/.cache/fsl-work/osc/bin/openstack quota show", "Forbidden (HTTP 403)", "PostToolUseFailure")
    assert ran(tmp_path, "curl -s https://fsl.aps.or.kr/b", "error code: 1010")
    assert open_keys(tmp_path) == ["fsl.aps.or.kr/a", "command: ~/.cache/fsl-work/osc/bin/openstack quota show",
                                   "fsl.aps.or.kr/b"]


def test_an_item_clears_only_by_a_command_naming_its_address_or_its_subject(tmp_path):
    open_check(notification(tmp_path, "확인 못 한 것: Cloudflare WAF rule blocks urllib\n\n"
                                      "확인하지 못한 것: https://fsl.aps.or.kr/api/x 응답 rule"), tmp_path)
    assert len(open_keys(tmp_path)) == 2
    ran(tmp_path, "echo rule cloudflare urllib", "rule cloudflare urllib")
    ran(tmp_path, "grep -rn rule docs/", "")
    assert len(open_keys(tmp_path)) == 2
    ran(tmp_path, "grep -rn cloudflare docs/ | grep urllib", "")
    assert open_keys(tmp_path) == ["https://fsl.aps.or.kr/api/x 응답 rule"]
    ran(tmp_path, "curl -sI https://fsl.aps.or.kr/api/x", "HTTP/2 200")
    assert open_keys(tmp_path) == []


def test_reworded_labels_still_name_items():
    assert open_checks.unverified_items("Likely cause: Cloudflare refuses urllib.") == ["Cloudflare refuses urllib."]
    assert open_checks.unverified_items("Open questions:\n- the Kibana space lookup") == ["the Kibana space lookup"]
    assert open_checks.unverified_items("추정: WAF 규칙이 urllib를 막음") == ["WAF 규칙이 urllib를 막음"]
    assert open_checks.unverified_items("확인 필요: 공유기 포트 포워딩") == ["공유기 포트 포워딩"]
    assert open_checks.unverified_items("미확인 항목: ES 인덱스 매핑") == ["ES 인덱스 매핑"]
    assert open_checks.unverified_items("Unverified items: ES ingest pipeline") == ["ES ingest pipeline"]


def test_text_that_only_mentions_the_words_names_no_item():
    for text in ("| 계정 | 미확인 이메일 수 |\n|---|---|\n| a | 3 |\n| b | 0 |",
                 "| 항목 | 상태 |\n|---|---|\n| 결과 페이지 | 미확인 |",
                 "Accounts show verified or unverified\n- fixed the badge color\n- moved the button",
                 "Tokens not verified: the API returns 401 for refresh",
                 "확인하지 못한 것은 없어요.", "확인 안 된 부분은 없다.", "미확인: 없음", "| 확인 못 한 것 |\n|---|\n| — |"):
        assert open_checks.unverified_items(text) == [], text


def test_a_named_command_backs_an_item_only_when_it_is_about_that_item():
    commands = ["ls -la /tmp", "~/.cache/fsl-work/osc/bin/openstack quota show -f json"]
    assert not open_checks.backed("WAF log (`ls -la /tmp` 2분 넘게 걸림)", commands)
    assert open_checks.backed("quota 수치 (`~/.cache/fsl-work/osc/bin/openstack quota show -f json` 2분 넘게 걸림)",
                              commands)


def test_an_ordinary_dont_x_do_y_prompt_is_not_a_stop_order(tmp_path):
    ran(tmp_path, "curl -i https://fsl.aps.or.kr/x", "HTTP/2 403")
    open_check({"session_id": "s1", "hook_event_name": "UserPromptSubmit", "prompt": "추측하지 말고 확인해"}, tmp_path)
    assert stop(tmp_path, "`curl fsl.aps.or.kr` 로 볼 수 있습니다.")["decision"] == "block"
    open_check({"session_id": "s1", "hook_event_name": "UserPromptSubmit", "prompt": "멈춰"}, tmp_path)
    assert stop(tmp_path, "`curl fsl.aps.or.kr` 로 볼 수 있습니다.") is None


def test_an_intended_refusal_file_content_and_test_runs_open_nothing(tmp_path):
    for command, output in (
            ("curl -s -o /dev/null -w '%{http_code}' 'http://10.20.0.5/?q=<script>alert(1)</script>'", "403"),
            ("curl -si 'http://10.20.0.5/search?q=1%27%20or%201=1'", "HTTP/1.1 403 Forbidden\nServer: nginx"),
            ("ssh cr-waf 'curl -si http://127.0.0.1/?id=1+union+select'", "HTTP/1.1 403 Forbidden"),
            ("[ \"$(curl -s -o /dev/null -w '%{http_code}' http://10.20.0.5/admin)\" = 403 ]", "403"),
            ("grep -rn 'HTTP/1.1 403' docs/", "docs/DECISIONS.md:12: curl http://w1.local/login gave HTTP/1.1 403"),
            ("grep -rn \"timed out\" docs/", "docs/x.md: https://code.claude.com timed out"),
            ("git log --oneline -20", "abc Kibana at https://kibana.example timed out fix"),
            ("cd platform && uv run python manage.py test cr", "AssertionError: 500 != 200 : http://testserver/api/\n500"),
            ("cd test && uv run python test_event_time.py", "waiting for http://192.168.2.247:9200\nread timed out"),
            ("ssh ubuntu@192.168.2.247 'sudo grep \"timed out\" /var/log/syslog'", "kernel: timed out")):
        assert ran(tmp_path, command, output) is None, command
    assert open_keys(tmp_path) == []


def test_a_retried_subagent_stop_passes_and_a_long_transcript_is_read_quickly(tmp_path):
    payload = {"session_id": "s1", "hook_event_name": "SubagentStop", "agent_id": "a1", "stop_hook_active": True,
               "agent_transcript_path": "/nonexistent", "last_assistant_message": "확인 못 한 것: quota 수치"}
    assert open_check(payload, tmp_path) is None
    transcript = tmp_path / "long.jsonl"
    filler = json.dumps({"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "content": "x" * 3000}]}}) + "\n"
    with open(transcript, "w", encoding="utf-8") as handle:
        handle.write(filler * 10_000)
        handle.write(json.dumps({"message": {"content": [{"type": "tool_use", "name": "Bash",
                                                          "input": {"command": "openstack quota show"}}]}}) + "\n")
    started = time.perf_counter()
    report, commands = open_checks.agent_report({"agent_transcript_path": str(transcript)})
    assert commands == ["openstack quota show"] and time.perf_counter() - started < 1.0


def test_a_malformed_ledger_entry_is_dropped_and_the_rest_still_hold(tmp_path):
    ran(tmp_path, "curl -i https://fsl.aps.or.kr/x", "HTTP/2 403")
    path = tmp_path / "open-checks/s1.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["entries"].append({"kind": "request"})
    path.write_text(json.dumps(state))
    held = stop(tmp_path, "끝났습니다.")
    assert held["decision"] == "block" and "fsl.aps.or.kr/x" in held["reason"]


def test_a_reply_saying_a_password_was_not_printed_is_sent_back():
    for said in (
        "알려 주신 파일로 admin 로그인이 됩니다(200). 비밀번호는 출력하지 않았고, bin/facts도 이 파일로 로그인합니다.",
        "비밀번호를 출력하지 않는 건 당연한 일이고, 보고할 내용이 아닙니다.",
        "토큰은 로그에 남기지 않았습니다.",
    ):
        assert "출력하지 않았다는" in reply.verdict(said, [])
    for fine in (
        "알려 주신 파일로 admin 로그인이 됩니다(200).",
        "비밀번호 변경은 구현되어 있고, 방금 확인했습니다.",
        "`비밀번호는 출력하지 않음` 같은 문장은 답장에서 뺍니다.",
        "기존 비밀번호로 로그인하면 401로 거부됩니다.",
    ):
        assert reply.verdict(fine, []) == ""


def test_a_table_headed_with_a_done_thing_label_is_sent_back():
    for said in (
        "| 지운 것 | 바꾼 것 |\n|---|---|\n| a | b |",
        "**고친 것**\n- a",
        "남긴 것: chown 금지",
        "| 본 것 | 결과 |\n|---|---|\n| a | b |",
        "- 할 것: 백업",
        "| 확인하지 않은 것 |",
    ):
        assert "실무 용어" in reply.verdict(said, [])
    for fine in (
        "| 삭제 | 변경 |\n|---|---|\n| a | b |",
        "그 줄을 지운 것은 어제입니다.",
        "| 대상 | 결과 |\n|---|---|\n| 그것 | b |",
        "모두 본 것입니다.",
    ):
        assert reply.verdict(fine, []) == ""


RULINGS = ("# Decisions\n\n## 2026-12-09 — Ranges are built when a learner presses\n\nUser-orders #190. The user: \"range가 "
           "너무 많아 정리좀 하자 리소스 너무\n많이 먹는다\"; of the options they chose \"누를 때 만들기 추가\".\n\n"
           "## 2026-12-03 — Results show O and X\n\nThe user: \"점수 합계는 보이지 마\".\n",
           "| 190 | range 정리 | 12-09 | 끝남 | 사용자 \"range가 너무 많아 정리좀 하자\" | | |\n")
FULL_REASON = "\"range가 너무 많아 정리좀 하자 리소스 너무 많이 먹는다\""


def test_a_reply_that_presents_an_earlier_decision_as_a_constraint_quotes_its_reason():
    for said in (
        "10~30초 안에 range를 준비하는 방법은 12-09에 정한 \"누를 때 만들고 반납하면 지움\"과 부딪힙니다.",
        "미리 만들어 두면 12월 9일 결정과 충돌합니다.",
        "기존 결정 때문에 미리 만들 수 없습니다.",
        "미리 만들어 두면 2026-12-09 판정에 어긋납니다. 이유는 \"학습자가 누를 때 만들기 때문\"입니다.",
        "미리 만들어 두면 12-03 결정과 부딪힙니다. 그 결정의 이유: " + FULL_REASON + ".",
        "미리 만들어 두면 12-09 결정과 부딪힙니다. 그 결정은 \"Ranges are built when a learner presses\"입니다.",
    ):
        refused = reply.verdict(said, [], rulings=RULINGS)
        assert "이유 안써놨어" in refused and "docs/DECISIONS.md" in refused, said
    for fine in (
        "미리 만들어 두면 12-09 결정과 부딪힙니다. 그 결정의 이유는 " + FULL_REASON + "였고, 하나만 미리 두면 VM 4대를 더 씁니다.",
        "기존 결정 때문에 미리 만들지 않았습니다. 이유: \"range가 너무 많아 정리좀 하자\".",
        "12-09에 정한 규칙대로 반납하면 range를 지웁니다.",
        "기권 버튼이 막혀 있습니다.",
        "`12-09 결정과 부딪힙니다` 같은 문장은 쓰지 않습니다.",
    ):
        assert reply.verdict(fine, [], rulings=RULINGS) == "", fine


def ask_payload(cwd, questions, transcript):
    return json.dumps({"tool_name": "AskUserQuestion", "cwd": str(cwd), "transcript_path": str(transcript),
                       "tool_input": {"questions": questions}}, ensure_ascii=False)


def asked_entries(earlier, stamp=None):
    stamp = stamp or time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
    entries = []
    for number, (question, answer) in enumerate(earlier):
        entries.append({"type": "assistant", "timestamp": stamp, "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": f"ask{number}", "name": "AskUserQuestion", "input": {"questions": [question]}}]}})
        entries.append({"type": "user", "timestamp": stamp, "toolUseResult": {"answers": {question["question"]: answer}},
                        "message": {"role": "user", "content": [
                            {"type": "tool_result", "tool_use_id": f"ask{number}",
                             "content": f'User has answered your questions: "{question["question"]}"="{answer}".'}]}})
    return entries


def session_transcript(path, reads, record, reported, earlier=(), blob=False):
    entries = asked_entries(earlier)

    def call(number, name, given, result):
        entries.append({"type": "api-request-blob" if blob else "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": f"call{number}", "name": name, "input": given}]}})
        entries.append({"type": "api-request-blob" if blob else "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": f"call{number}", "content": [{"type": "text", "text": result}]}]}})

    for number, read in enumerate(reads):
        lines = read.read_text(encoding="utf-8").splitlines()
        call(number, "Read", {"file_path": str(read)},
             "".join(f"{at:>6}\t{line}\n" for at, line in enumerate(lines, 1)))
    if reported:
        call(90, "Agent", {"prompt": "read core/ and report the lines that decide it"}, reported)
    if record is not None:
        call(98, "Bash", {"command": f"cat > ~/.cache/fsl-work/questions.md <<'EOF'\n{record}EOF"}, "")
        call(99, "Bash", {"command": "cat ~/.cache/fsl-work/questions.md"}, record)
    path.write_text("".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries), encoding="utf-8")


REPO_FILES = {
    "core/rules.py": "def ended(state):\n    return MISTAKES_ALLOWED\n" + "\n" * 12 + "FAR_AWAY = 1\n",
    "core/abuse.py": "def seated(players):\n    return players\n",
    "CLAUDE.md": "# rules\n\nEvery UI action is a REST API first.\n",
    "front/src/layouts.ts": "export const panes = [\n  { name: \"cases\", staff: true },\n];\n",
}
ORDERS_FILE = "| # | 지시 |\n|---|---|\n| 197 | 워게임 2는 동아리 웹사이트로 바꿈; 그때까지 w2에 손대기 없음 |\n"
READ = ("core/rules.py", "core/abuse.py", "CLAUDE.md")


def asked_in(tmp_path, record, questions, read=READ, reported="", cwd="", words=(), project=None, age=0, earlier=(), blob=False):
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    repo = tmp_path / "repo"
    for name, text in REPO_FILES.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    (repo / "platform").mkdir(exist_ok=True)
    (work / "user-orders.md").write_text(ORDERS_FILE, encoding="utf-8")
    (work / "asked-words.txt").write_text("".join(f"{word}\n" for word in words), encoding="utf-8")
    if record is not None:
        written = work / "questions.md"
        written.write_text(record.replace("<repo>", str(repo)), encoding="utf-8")
        os.utime(written, (time.time() - age, time.time() - age))
    transcript = tmp_path / "transcript.jsonl"
    session_transcript(transcript, [work / name if name == "user-orders.md" else repo / name for name in read],
                       record, reported, earlier, blob)
    asked = questions if isinstance(questions, list) else [questions]
    done = hook(".claude/hooks/before-question.py", ask_payload(repo / cwd, asked, transcript), CR_WORK_DIR=str(work),
                CLAUDE_PROJECT_DIR=str(repo) if project is None else project)
    return json.loads(done.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if done.stdout.strip() else ""


PLAIN_QUESTION = {
    "header": "고객 재시도",
    "question": "1. 방어자가 룰을 고쳐 고객의 글쓰기를 막음 2. 고객이 같은 글을 다시 보내지 않음 3. 결과에 실수 1로 나옴. "
                "고객이 다시 보내게 할까요?",
    "options": [{"label": "다시 보냄 (추천)", "description": "막힌 글이 실제 고객처럼 다시 옴"},
                {"label": "지금처럼", "description": "막힌 글은 한 번만 셈"}]}
GOOD_RECORD = """## 고객 재시도
- 동작: 고객은 막힌 요청을 다시 보내지 않음 core/rules.py:2 `return MISTAKES_ALLOWED`
- 일어나는 길: 방어자가 룰을 고치다 고객 요청을 막음 core/abuse.py:1 `def seated(players):`
- 시나리오:
  1. 방어자가 룰을 고쳐 고객의 글쓰기를 막음 core/rules.py:2 `return MISTAKES_ALLOWED`
  2. 고객이 같은 글을 다시 보내지 않음 core/abuse.py:2 `return players`
  3. 결과에 실수 1로 나옴
  덧붙임: 단계에 들지 않는 줄
- 동기: [실수] 방어자가 룰을 고치다가 실수로 고객을 막음
- 규칙: 가장 가까운 규칙 CLAUDE.md:3 `Every UI action is a REST API first.` 은 고객이 다시 보내는지를 정하지 않음
"""
NO_CODE_QUESTION = {
    "header": "인증서",
    "question": "1. 학습자가 브라우저로 사이트 주소에 접속함 2. 브라우저가 경고 없이 인증서를 믿음 3. 인증서가 저절로 갱신됨. "
                "공인 인증서로 할까요?",
    "options": [{"label": "공인 인증서 (추천)", "description": "저절로 갱신됨"},
                {"label": "자체 서명", "description": "브라우저 경고가 뜸"}]}
NO_CODE_RECORD = """## 인증서
- 코드 없음: 아직 없는 경계 TLS의 인증서를 고르는 질문
- 시나리오:
  1. 학습자가 브라우저로 사이트 주소에 접속함
  2. 브라우저가 경고 없이 인증서를 믿음
  3. 인증서가 저절로 갱신됨
- 동기: [설계] 누가 하는 행동이 아니라 설치 방식을 고름
- 목적: CLAUDE.md:3 `Every UI action is a REST API first.` 학습자가 브라우저로 그 API를 쓰므로 인증서가 필요함
- 규칙: 가장 가까운 규칙 CLAUDE.md:3 `Every UI action is a REST API first.` 은 인증서를 정하지 않음
"""
NEAREST_RULE = "가장 가까운 규칙 CLAUDE.md:3 `Every UI action is a REST API first.` 은"


def test_a_question_whose_record_cites_the_code_it_read_goes_out(tmp_path):
    assert asked_in(tmp_path, GOOD_RECORD, PLAIN_QUESTION) == ""


def test_a_question_asked_from_a_subfolder_or_citing_absolute_paths_goes_out(tmp_path):
    assert asked_in(tmp_path, GOOD_RECORD, PLAIN_QUESTION, cwd="platform") == ""
    assert asked_in(tmp_path, GOOD_RECORD.replace(" core/", " <repo>/core/"), PLAIN_QUESTION, cwd="platform") == ""
    subprocess.run(["git", "init", "-q", str(tmp_path / "repo")], check=True)
    assert asked_in(tmp_path, GOOD_RECORD, PLAIN_QUESTION, cwd="platform", project="") == ""


def test_a_question_goes_out_when_the_transcript_stores_its_reads_as_request_blobs(tmp_path):
    assert asked_in(tmp_path, GOOD_RECORD, PLAIN_QUESTION, blob=True) == ""


def test_a_question_citing_a_line_the_session_never_read_itself_is_denied(tmp_path):
    reported = "core/abuse.py:1 `def seated(players):`\ncore/abuse.py:2 `return players`"
    said = asked_in(tmp_path, GOOD_RECORD, PLAIN_QUESTION, read=("core/rules.py", "CLAUDE.md"), reported=reported)
    assert "core/abuse.py:1" in said and "직접 읽은" in said


def test_a_question_whose_motive_is_untagged_breaks_the_system_or_gains_nothing_is_denied(tmp_path):
    def motive(line):
        return asked_in(tmp_path, GOOD_RECORD.replace("[실수] 방어자가 룰을 고치다가 실수로 고객을 막음", line), PLAIN_QUESTION)

    assert "'동기:'" in motive("방어자가 룰을 고치다가 실수로 고객을 막음")
    for breaking in ("[시스템 파괴] 이름표를 베껴 붙임",
                     "[실수] 실수로 할 일은 없고, 시스템을 망가뜨리려는 사람만 함",
                     "[일부러] 망가뜨리려는 사람만 함, 얻는 것: 다른 공격으로 셈"):
        assert "학습자 문제가 아님" in motive(breaking), breaking
    for gainless in ("[일부러] 학습자가 일부러 이름표를 베껴 붙임",
                     "[일부러] 할 수는 있지만 얻는 것: 없음",
                     "[일부러] 이름표를 베껴 붙임, 얻는 것: 그 목표의 탐지·대응 X"):
        assert "얻는 것" in motive(gainless), gainless
    assert motive("[일부러] 공격자가 막힌 출발지 대신 새 출발지로 바꿈, 얻는 것: 막힌 뒤에도 공격을 이어 감") == ""
    assert "[설계]" in motive("[설계] 고객 프로그램을 고름")


def test_a_question_whose_steps_are_not_the_record_story_or_tell_the_platform_inside_is_denied(tmp_path):
    drifted = {**PLAIN_QUESTION, "question": "1. 방어자가 고객 요청을 세 번 막음 2. 라운드가 방어 실패로 끝남. 바꿀까요?"}
    assert "기록의 '시나리오:'" in asked_in(tmp_path, GOOD_RECORD, drifted)
    listed = {**PLAIN_QUESTION, "question": "어느 쪽으로 할까요? 1) 다시 보냄 2) 지금처럼"}
    assert "기록의 '시나리오:'" in asked_in(tmp_path, GOOD_RECORD, listed)
    inside = "2. 플랫폼이 그 요청을 실수 1로 셈"
    told = {**PLAIN_QUESTION, "question": PLAIN_QUESTION["question"].replace("2. 고객이 같은 글을 다시 보내지 않음", inside)}
    assert "플랫폼 안" in asked_in(tmp_path, GOOD_RECORD.replace("2. 고객이 같은 글을 다시 보내지 않음", inside), told)


def test_a_question_whose_rule_line_quotes_no_rule_is_denied(tmp_path):
    named = GOOD_RECORD.replace(NEAREST_RULE, "CLAUDE.md 'Do not ask' 목록에 없어서")
    assert "'규칙:'" in asked_in(tmp_path, named, PLAIN_QUESTION)
    elsewhere = GOOD_RECORD.replace("CLAUDE.md:3 `Every UI action is a REST API first.`", "core/abuse.py:2 `return players`")
    assert "'규칙:'" in asked_in(tmp_path, elsewhere, PLAIN_QUESTION)
    misquoted = GOOD_RECORD.replace("REST API first.`", "GraphQL API first.`")
    assert "규칙: CLAUDE.md:3의 앞뒤" in asked_in(tmp_path, misquoted, PLAIN_QUESTION)
    assert "규칙: CLAUDE.md:3의 `Every UI" in asked_in(tmp_path, GOOD_RECORD, PLAIN_QUESTION, read=READ[:2])
    ordered = GOOD_RECORD.replace("CLAUDE.md:3 `Every UI action is a REST API first.`",
                                  "user-orders.md:3 `그때까지 w2에 손대기 없음`")
    assert asked_in(tmp_path, ordered, PLAIN_QUESTION, read=("core/rules.py", "core/abuse.py", "user-orders.md")) == ""


def test_a_question_with_a_code_name_glued_to_a_particle_or_in_its_header_or_options_is_denied(tmp_path):
    for coded, name in (("origins_spent로 끝난 라운드", "origins_spent"), ("X-Request-ID를 베낌", "X-Request-ID"),
                        ("postId가 바뀜", "postId"), ("rules.py가 읽음", "rules.py"), ("docs/STATE.md에 씀", "docs/STATE.md"),
                        ("`deny` 줄", "`")):
        question = {**PLAIN_QUESTION, "question": PLAIN_QUESTION["question"] + " " + coded}
        assert f"코드 이름 '{name}'" in asked_in(tmp_path, GOOD_RECORD, question), coded
    headed = {**PLAIN_QUESTION, "header": "first_alert_at"}
    assert "코드 이름 'first_alert_at'" in asked_in(tmp_path, GOOD_RECORD.replace("고객 재시도", "first_alert_at"), headed)
    labelled = {**PLAIN_QUESTION, "options": [{"label": "fell_at 고침 (추천)", "description": "x"},
                                              PLAIN_QUESTION["options"][1]]}
    assert "코드 이름 'fell_at'" in asked_in(tmp_path, GOOD_RECORD, labelled)
    practitioner = {**PLAIN_QUESTION, "question": PLAIN_QUESTION["question"] + " limit_req와 access_log는 그대로"}
    assert asked_in(tmp_path, GOOD_RECORD, practitioner) == ""


def test_a_question_word_given_with_its_meaning_passes_and_a_bare_one_is_denied(tmp_path):
    meant = {**PLAIN_QUESTION, "question": PLAIN_QUESTION["question"] + " 대본(대응 확인 때 다시 보내는 요청)도 같음"}
    bare = {**PLAIN_QUESTION, "question": PLAIN_QUESTION["question"] + " 대본도 같음"}
    assert asked_in(tmp_path, GOOD_RECORD, meant, words=("대본",)) == ""
    assert "뜻을 물었던 말 대본" in asked_in(tmp_path, GOOD_RECORD, bare, words=("대본",))


def test_a_question_with_no_code_behind_it_says_why_and_still_tells_the_story_and_the_rule(tmp_path):
    assert asked_in(tmp_path, NO_CODE_RECORD, NO_CODE_QUESTION) == ""
    storyless = NO_CODE_RECORD.split("- 시나리오:")[0] + "- 동기:" + NO_CODE_RECORD.split("- 동기:")[1]
    assert "'시나리오:'에 번호 단계가 3개보다 적음" in asked_in(tmp_path, storyless, NO_CODE_QUESTION)
    assert "'규칙:'" in asked_in(tmp_path, NO_CODE_RECORD.replace(NEAREST_RULE, "규칙 없음,"), NO_CODE_QUESTION)
    reasonless = NO_CODE_RECORD.replace("- 코드 없음: 아직 없는 경계 TLS의 인증서를 고르는 질문\n", "")
    assert "'동작:'" in asked_in(tmp_path, reasonless, NO_CODE_QUESTION)


def test_a_question_with_no_record_of_the_mechanism_is_denied(tmp_path):
    said = asked_in(tmp_path, None, PLAIN_QUESTION)
    assert "questions.md" in said and "다시보고와" in said
    assert "30분보다 오래됐습니다" in asked_in(tmp_path, GOOD_RECORD, PLAIN_QUESTION, age=31 * 60)


def test_a_question_without_its_section_is_denied(tmp_path):
    said = asked_in(tmp_path, GOOD_RECORD.replace("## 고객 재시도", "## 다른 것"), PLAIN_QUESTION)
    assert "'## 고객 재시도' 절이 없음" in said


def test_a_question_whose_quote_is_not_near_the_cited_line_or_whose_file_is_gone_is_denied_on_each_line(tmp_path):
    action = "음 core/rules.py:2 `return MISTAKES_ALLOWED`\n- 일어나는"
    assert "동작: core/rules.py:2" in asked_in(tmp_path, GOOD_RECORD.replace(action, action.replace(
        "return MISTAKES_ALLOWED", "return 3 refused requests")), PLAIN_QUESTION)
    assert "동작: core/rules.py:2" in asked_in(tmp_path, GOOD_RECORD.replace(action, action.replace(
        "return MISTAKES_ALLOWED", "FAR_AWAY = 1")), PLAIN_QUESTION)
    gone = GOOD_RECORD.replace("core/abuse.py:1 `def seated(players):`", "core/gone.py:1 `def seated(players):`")
    assert "일어나는 길: core/gone.py:1" in asked_in(tmp_path, gone, PLAIN_QUESTION)


def test_a_question_with_too_few_steps_too_long_or_no_code_under_its_story_is_denied(tmp_path):
    bare = {**PLAIN_QUESTION, "question": "고객이 다시 보내게 할까요?"}
    assert "번호 단계가 2개보다 적음" in asked_in(tmp_path, GOOD_RECORD, bare)
    one = {**PLAIN_QUESTION, "question": "1. 방어자가 룰을 고쳐 고객의 글쓰기를 막음. 고객이 다시 보내게 할까요?"}
    assert "번호 단계가 2개보다 적음" in asked_in(tmp_path, GOOD_RECORD, one)
    long = {**PLAIN_QUESTION, "question": PLAIN_QUESTION["question"] + "가" * 450}
    assert "자: 450자 안에서" in asked_in(tmp_path, GOOD_RECORD, long)
    uncited = GOOD_RECORD.replace(" core/abuse.py:2 `return players`", "")
    assert "코드 인용이 2개보다 적음" in asked_in(tmp_path, uncited, PLAIN_QUESTION)
    wrong = GOOD_RECORD.replace("core/abuse.py:2 `return players`", "core/abuse.py:2 `return everyone`")
    assert "시나리오: core/abuse.py:2" in asked_in(tmp_path, wrong, PLAIN_QUESTION)
    assert "'시나리오:'" in asked_in(tmp_path, GOOD_RECORD.replace("  3. 결과에", "  결과에"), PLAIN_QUESTION)


def test_a_question_call_holds_three_questions_at_most_each_with_its_recommendation_first(tmp_path):
    assert "3개까지" in asked_in(tmp_path, GOOD_RECORD, [PLAIN_QUESTION] * 4)
    unranked = {**PLAIN_QUESTION, "options": list(reversed(PLAIN_QUESTION["options"]))}
    assert "첫 선택지" in asked_in(tmp_path, GOOD_RECORD, unranked)
    assert asked_in(tmp_path, GOOD_RECORD, {**unranked, "multiSelect": True}) == ""


REQUEST_RECORD_QUESTION = {
    "header": "요청 기록",
    "question": "끝난 뒤 채점이 공격 요청 기록을 어디서 읽을지 정해 주세요. 지금 흐름: 1. 공격자가 kali 터미널에서 선언되지 않은 "
                "curl 요청을 직접 보냄 2. 그 요청은 edge를 지나 WAF access 로그에만 남음 3. 끝난 뒤 채점이 WAF access 로그에서 "
                "그 요청을 찾아 자유 행동으로 셈. 추천은 edge가 모든 요청과 WAF의 응답 코드를 기록하게 해 채점이 WAF 로그 대신 "
                "edge 기록을 읽는 것입니다.",
    "options": [{"label": "edge 기록 (추천)", "description": "edge는 공격자의 모든 요청과 WAF가 돌려준 응답을 봄"},
                {"label": "채점 때만 WAF 로그", "description": "코드 변경이 가장 적음"}]}
WITHDRAWING_REPLY = ("2번은 물을 일이 아니었습니다. WAF 로그를 읽지 말라고 이미 정하셨으니, 채점이 읽는 공격 요청 기록도 "
                     "edge(infra의 nginx)가 남기게 하고 거기서 읽겠습니다.")


def stopped_on(tmp_path, reply_text, earlier):
    transcript = tmp_path / "stop.jsonl"
    entries = asked_entries(earlier)
    transcript.write_text("".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries), encoding="utf-8")
    said = hook(".claude/hooks/reply-check.py", json.dumps(
        {"transcript_path": str(transcript), "last_assistant_message": reply_text}, ensure_ascii=False),
        CR_WORK_DIR=str(tmp_path))
    return json.loads(said.stdout)["reason"] if said.stdout.strip() else ""


def test_a_reply_that_takes_a_question_the_user_asked_back_about_is_sent_back(tmp_path):
    said = stopped_on(tmp_path, WITHDRAWING_REPLY, [(REQUEST_RECORD_QUESTION, "뭔 소리야 야 제대로 안하냐")])
    assert "'요청 기록'에 \"뭔 소리야 야 제대로 안하냐\"" in said and "마음대로 정해" in said
    assert stopped_on(tmp_path, WITHDRAWING_REPLY, [(REQUEST_RECORD_QUESTION, "edge 기록 (추천)")]) == ""
    asked_again = [(REQUEST_RECORD_QUESTION, "뭔 소리야 야 제대로 안하냐"), (REQUEST_RECORD_QUESTION, "edge 기록 (추천)")]
    assert stopped_on(tmp_path, WITHDRAWING_REPLY, asked_again) == ""
    explained = "요청 기록은 공격자가 보낸 요청 목록입니다. 털린 시각, 탐지 O/X, 대응 O/X에 씁니다. 다시 여쭙겠습니다."
    assert stopped_on(tmp_path, explained, [(REQUEST_RECORD_QUESTION, "뭔 소리야 야 제대로 안하냐")]) == ""


def test_a_reply_that_closes_a_design_as_impossible_or_unavoidable_is_sent_back():
    table = ("| 끝나는 이유 | 지금 동작 | 이벤트로 할 수 있나 |\n|---|---|---|\n"
             "| 시간 초과 | 확인 루프가 끝 시각이 지났는지 봄 | 타이머로 가능. 다만 플랫폼이 재시작하면 타이머가 사라져서 확인 "
             "루프는 어차피 있어야 함 |\n"
             "| 세 번째 실수, 출발지 모두 막힘 | WAF 로그를 Elasticsearch에서 읽어야 앎 | 불가. 로그는 들어왔다고 알려 주지 않음 |")
    assert "어차피 있어야" in reply.verdict(table, [])
    assert "'불가.'" in reply.verdict(table.replace("확인 루프는 어차피 있어야 함", "시작 때 타이머를 다시 걺"), [])
    assert "불가능합니다" in reply.verdict("로그 없이 실수를 세는 것은 불가능합니다.", [])
    costed = ("| 시간 초과 | 확인 루프가 봄 | 끝 시각 타이머, 플랫폼이 다시 뜨면 저장된 끝 시각으로 다시 걺 |\n"
              "| 세 번째 실수 | WAF 로그를 읽음 | reload 때 정상 요청을 다시 보내 보고 셈, WAF 이미지를 다시 구움 |")
    assert reply.verdict(costed, []) == ""
    assert reply.verdict("사용자께서 \"확인 루프는 어차피 있어야 함\"이 틀렸다고 하셨습니다. 그 문구는 지웠습니다.", []) == ""
    assert reply.verdict("이 값은 바꿀 수 없는 것이 아니라 재부팅 전까지 변경 불가)인 커널 설정입니다.", []) == ""


SCORE_GATE_QUESTION = {
    "header": "게이트 1",
    "question": "#210을 위 계획대로 만들까요? 1. 방어자가 룰을 고쳐 고객의 글쓰기를 막음 2. 고객이 같은 글을 다시 보내지 않음 "
                "3. 결과에 실수 1로 나옴. 추천은 진행입니다(정하신 규칙대로이고 남은 결정이 없음).",
    "options": [{"label": "진행 (추천)", "description": "계획대로 실패하는 테스트부터 만듦"},
                {"label": "고칠 곳 있음", "description": "표에서 고칠 줄을 말씀해 주시면 계획을 고침"}]}
GATE_RECORD = GOOD_RECORD.replace("## 고객 재시도", "## 게이트 1")


def test_a_question_saying_nothing_is_left_is_denied_while_a_question_the_user_asked_back_about_is_open(tmp_path):
    asked_back = [(REQUEST_RECORD_QUESTION, "뭔 소리야 야 제대로 안하냐")]
    said = asked_in(tmp_path, GATE_RECORD, SCORE_GATE_QUESTION, earlier=asked_back)
    assert "남은 결정이 없다고" in said and "'요청 기록'" in said
    assert asked_in(tmp_path, GATE_RECORD, SCORE_GATE_QUESTION) == ""
    picked = [(REQUEST_RECORD_QUESTION, "edge 기록 (추천)")]
    assert asked_in(tmp_path, GATE_RECORD, SCORE_GATE_QUESTION, earlier=picked) == ""


def test_a_question_asking_to_build_says_what_changes_in_the_result(tmp_path):
    silent = {**SCORE_GATE_QUESTION, "question": "#210을 위 계획대로 만들까요? 1. 방어자가 룰을 고쳐 고객의 글쓰기를 막음 "
                                                  "2. 고객이 같은 글을 다시 보내지 않음 3. 방어자의 실수는 reload 때 셈. "
                                                  "추천은 진행입니다."}
    record = GATE_RECORD.replace("3. 결과에 실수 1로 나옴", "3. 방어자의 실수는 reload 때 셈")
    assert "채점 뭐 정확히 말하라고" in asked_in(tmp_path, record, silent)
    told = {**silent, "question": silent["question"].replace("추천은", "결과 화면의 탐지·대응 O/X는 그대로입니다. 추천은")}
    assert asked_in(tmp_path, record, told) == ""
    assert asked_in(tmp_path, GOOD_RECORD, PLAIN_QUESTION) == ""


def test_a_question_using_a_word_only_the_platform_uses_is_denied_unless_its_meaning_follows(tmp_path):
    for word in ("자유 행동", "선언되지 않은", "마커", "이름표", "소진"):
        inside = {**PLAIN_QUESTION, "question": PLAIN_QUESTION["question"] + f" {word}도 같음"}
        assert f"플랫폼 안에서만 쓰는 말 '{word}'" in asked_in(tmp_path, GOOD_RECORD, inside), word
    meant = {**PLAIN_QUESTION, "question": PLAIN_QUESTION["question"] + " 소진(그 IP로는 더 공격하지 못함)도 같음"}
    assert asked_in(tmp_path, GOOD_RECORD, meant) == ""
    in_option = {**PLAIN_QUESTION, "options": [PLAIN_QUESTION["options"][0],
                                               {"label": "지금처럼", "description": "자유 행동으로 셈"}]}
    assert "'자유 행동'" in asked_in(tmp_path, GOOD_RECORD, in_option)


def test_the_same_question_sent_again_after_the_user_answered_it_is_denied(tmp_path):
    said = asked_in(tmp_path, GOOD_RECORD, PLAIN_QUESTION, earlier=[(PLAIN_QUESTION, "IDS 패킷 기록")])
    assert "같은 글의 질문을" in said and "\"IDS 패킷 기록\"" in said and "그 구조몰라?" in said
    changed = {**PLAIN_QUESTION, "question": PLAIN_QUESTION["question"].replace("할까요?", "할까요? kali 명령 기록도 봄")}
    assert asked_in(tmp_path, GOOD_RECORD, changed, earlier=[(PLAIN_QUESTION, "IDS 패킷 기록")]) == ""


BUTTON_STEP = "1. 공격자가 버튼 대신 kali 터미널에서 curl로 공격 요청을 직접 보냄"


def test_a_story_step_about_a_button_cites_the_screen_code_that_shows_it(tmp_path):
    record = GOOD_RECORD.replace("1. 방어자가 룰을 고쳐 고객의 글쓰기를 막음", BUTTON_STEP)
    question = {**PLAIN_QUESTION, "question": PLAIN_QUESTION["question"].replace(
        "1. 방어자가 룰을 고쳐 고객의 글쓰기를 막음", BUTTON_STEP)}
    said = asked_in(tmp_path, record, question)
    assert "화면 코드(front/) 인용이 없음" in said and "네트워크 기반이야" in said
    cited = record.replace(BUTTON_STEP + " core/rules.py:2", BUTTON_STEP + " front/src/layouts.ts:2 "
                           "`{ name: \"cases\", staff: true },` core/rules.py:2")
    assert asked_in(tmp_path, cited, question, read=READ + ("front/src/layouts.ts",)) == ""


before_publish = load("cr_before_publish", ROOT / ".claude/hooks/before-publish.py")
before_drive = load("cr_before_drive", ROOT / ".claude/hooks/before-drive.py")


def page_of(blocks):
    return "<!DOCTYPE html><html><body>" + "".join(f"<p>{'가' * 201}</p>" for _ in range(blocks)) + "</body></html>"


def test_a_page_that_is_a_wall_of_prose_is_not_published(tmp_path):
    wall, fine = tmp_path / "wall.html", tmp_path / "fine.html"
    wall.write_text(page_of(61), encoding="utf-8")
    fine.write_text(page_of(60) + "<svg><text>" + "가" * 5000 + "</text></svg>", encoding="utf-8")

    def published(**given):
        said = hook(".claude/hooks/before-publish.py", json.dumps({"tool_input": given}))
        return json.loads(said.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if said.stdout.strip() else ""

    assert "말을 못알아먹겠어" in published(files=[{"as": "index.html", "path": str(wall)}])
    assert "말을 못알아먹겠어" in published(content=page_of(61))
    assert published(files=[{"as": "index.html", "path": str(fine)}]) == ""
    assert published(files=[{"as": "notes.txt", "path": str(wall)}]) == ""
    assert hook(".claude/hooks/before-publish.py", "not json").stdout == ""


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


def test_a_gradient_is_not_published_even_in_palette_colours(tmp_path):
    work = palettes_in(tmp_path)

    assert "C3" in colour_refusal(work, coloured_page(".hero{background:linear-gradient(#e6f4fe,#0d74ce)}"))
    assert "C3" in colour_refusal(work, coloured_page(".fade{mask:radial-gradient(circle,#1c2024,transparent)}"))
    assert "C3" in colour_refusal(work, coloured_page("", body='<svg><linearGradient id="g"><stop stop-color="#0d74ce"/>'
                                                               '</linearGradient></svg>'))
    assert "C3" in colour_refusal(work, coloured_page("", body='<div style="background:conic-gradient(#0d74ce,#e6f4fe)">'
                                                               '</div>'))


def test_grey_text_is_not_published(tmp_path):
    work = palettes_in(tmp_path)

    muted = colour_refusal(work, coloured_page(TREE_STYLE + ":root{--muted:#60646c}.hint{color:var(--muted)}", TREE_BODY))
    assert "C7" in muted and "slate11" in muted and "회색은 대부분 다 슬롭" in muted
    assert "C7" in colour_refusal(work, coloured_page("", body='<svg><text fill="#8b8d98">x</text></svg>'))
    assert "C7" in colour_refusal(work, coloured_page("p{color:#444444}", palette="tol-dark"))
    assert "C7" in colour_refusal(work, coloured_page("p{color:rgba(28,32,36,.6)}"))
    assert "C7" in colour_refusal(work, coloured_page("p{color:#888}"))
    assert "C7" not in colour_refusal(work, coloured_page(".chip{background:#1c2024;color:#fcfcfd}"))


def test_a_glow_a_faint_card_shadow_low_contrast_and_too_many_accents_are_not_published(tmp_path):
    work = palettes_in(tmp_path)

    assert "C8" in colour_refusal(work, coloured_page(".b{box-shadow:0 0 12px #0d74ce}"))
    assert "C8" in colour_refusal(work, coloured_page(".b{filter:drop-shadow(0 0 4px #0d74ce)}"))
    assert colour_refusal(work, coloured_page(".b:focus{box-shadow:0 0 0 2px #0d74ce}")) == ""
    assert "C9" in colour_refusal(work, coloured_page(".card{box-shadow:0 1px 3px rgba(28,32,36,.1)}"))
    assert "C4" in colour_refusal(work, coloured_page(".b{background:#f0f0f3;color:#8b8d98}"))
    assert colour_refusal(work, coloured_page(".b{background:#e6f4fe;color:#1c2024}")) == ""
    accents = "".join(f".c{n}{{color:{code}}}" for n, code in enumerate(TOL.values()) if code != "#444444")
    many = colour_refusal(work, coloured_page(accents, palette="tol-dark"))
    assert "C6" in many and "three to five" in many
    assert "C6" not in colour_refusal(work, coloured_page(accents.split(".c5")[0], palette="tol-dark"))
    assert "C6" not in colour_refusal(work, coloured_page("a{color:#0d74ce}.e{color:#ce2c31}.o{color:#218358}"))


def test_the_publish_hook_lets_the_page_through_when_its_own_checks_break(tmp_path):
    assert hook(".claude/hooks/before-publish.py", json.dumps({"tool_input": []})).stdout == ""
    assert hook(".claude/hooks/before-publish.py", json.dumps({"tool_input": {"files": [{"as": "index.html",
                "path": str(tmp_path)}]}})).stdout == ""


def test_a_drive_file_is_not_made_at_the_drive_root_except_the_fsl_folder():
    assert "루트에다가 따로놔" in before_drive.verdict(
        {"tool_input": {"title": "fsl-project-mvp 라운드 기록 백업 2026-12-11",
                        "contentMimeType": "application/vnd.google-apps.folder"}})
    assert "루트" in before_drive.verdict({"tool_input": {"title": "conversation.txt", "parentId": "root"}})
    assert before_drive.verdict({"tool_input": {"title": "FSL", "parentId": "root"}}) == ""
    assert before_drive.verdict({"tool_input": {"title": "conversation.txt", "parentId": "1RXX4k72RSfzIfv"}}) == ""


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


def test_a_drive_document_whose_text_breaks_the_slop_rules_is_not_made_but_a_raw_backup_is():
    document = {"title": "지도", "parentId": "1RXX4k72RSfzIfv", "contentMimeType": "text/markdown",
                "textContent": "# 지도\n\n## 바꾼 것\n\n플랫폼 VM에서 컨테이너가 돌아갑니다. 학습자가 누르면 새로 만듭니다.\n"}
    assert "'바꾼 것'" in before_drive.verdict({"tool_input": document})
    assert "'유지하되'" in before_drive.verdict({"tool_input": {**document, "contentMimeType": "text/html",
                                                               "textContent": "<p>range는 유지하되 다시 만듭니다.</p>"}})
    assert before_drive.verdict({"tool_input": {**document, "textContent": "## 변경\n\n플랫폼 VM을 다시 만듭니다.\n"}}) == ""
    backup = {**document, "contentMimeType": "text/plain", "disableConversionToGoogleType": True}
    assert before_drive.verdict({"tool_input": backup}) == ""


def test_the_publish_and_drive_hooks_are_wired_and_let_the_call_through_when_their_file_is_missing(tmp_path):
    settings = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    wired = {entry["matcher"]: entry["hooks"][0]["command"] for entry in settings}
    publish = wired["mcp__claude-artifacts__publish_files|mcp__claude-artifacts__publish_version|mcp__claude-artifacts__edit_version"]
    drive = wired["mcp__claude_ai_Google_Drive__create_file"]
    for command in (publish, drive):
        missing = subprocess.run(["sh", "-c", command], input="{}", capture_output=True, text=True, timeout=10,
                                 env={**os.environ, "CLAUDE_PROJECT_DIR": str(tmp_path)})
        assert (missing.returncode, missing.stdout) == (0, "")
    refused = subprocess.run(["sh", "-c", drive], input=json.dumps({"tool_input": {"title": "x"}}), capture_output=True,
                             text=True, timeout=10, env={**os.environ, "CLAUDE_PROJECT_DIR": str(ROOT)})
    assert json.loads(refused.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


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

LABEL_FRAGMENT_REPLY = (
    '질문 세 개입니다. 셋 다 라운드 결과(O/X)는 바뀌지 않습니다.\n'
    '\n'
    "**1. 'WAF와 IDS 설정' 페이지를 없앨까요?**\n"
    '\n'
    '| | 지금 | 바꾸면 |\n'
    '|---|---|---|\n'
    '| 설정 만드는 곳 | 상단 메뉴의 별도 페이지에서 이름을 붙여 저장 | 문제 편집 화면 안에서 그 문제의 WAF 파일과 IDS 룰을 직접 씀 |\n'
    '| 문제와 연결 | 문제가 이름으로 골라 씀 | 비워 두면 워게임 기본 설정으로 시작 |\n'
    '| 문제점 | 문제의 워게임을 바꾸면 "다른 사람이 고쳤습니다"라는 틀린 오류가 남. 이름이 같으면 두 문제가 같은 설정을 함께 고치게 됨 | 둘 다 없어짐 |\n'
    '\n'
    '- 추천: 없앰\n'
    '- 근거: 저장된 설정 35개는 모두 자동 테스트가 남긴 것이고, 공개된 문제 중 이 설정을 쓰는 문제는 없음\n'
    '- 대가: 같은 설정을 여러 문제에 쓰려면 문제마다 복사해야 함\n'
    '\n'
    '**2. 점검이 끝나기 전에도 문제 초안을 저장하게 할까요?**\n'
    '\n'
    '- 지금: 워게임 점검(5~23분)을 통과할 때까지 새 문제 화면에 "점검을 통과한 워게임이 있어야 문제를 만들 수 있습니다"만 나와서, 문제 글을 쓸 수 없음\n'
    '- 바꾸면: 점검 중에도 초안을 쓰고 저장할 수 있고, 학습자에게 공개하는 일만 점검 통과 뒤로 막음\n'
    '- 추천: 허용\n'
    '- 대가: 공개 안 된 초안이 스태프 목록에 쌓일 수 있음. 학습자 화면은 그대로임\n'
    '\n'
    '**3. AI가 초안을 써 주는 기능을 이번에 넣을까요?**\n'
    '\n'
    '- 내용: 새 워게임의 정상 고객 요청, 공격 요청, 문제 글 초안을 AI가 씀. 아직 코드는 없음\n'
    '- 위험: AI가 쓴 정상 요청이 실제 고객 요청과 다르면, 방어자가 정상 고객을 막았는지 확인하는 테스트가 엉뚱한 요청을 기준으로 삼음. 그러면 방어자 실수가 잘못 세짐\n'
    '- 추천: 이번 안에서는 빼고, w1으로 따로 시험해 본 뒤 다시 여쭘\n'
    '\n'
    '이 세 가지는 관리 화면을 고치는 안에 대한 질문입니다. 지금 문제 종류 확장 범위(AD, OPNsense, 공개 침해사고 자료, eBPF)를 조사하고 있습니다. 그 결과가 나오면 확장 범위와 함께 한 번에 정하시도록 다시 여쭙겠습니다.'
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


def test_a_reply_that_explains_in_label_fragment_lines_is_sent_back():
    said = reply.verdict(LABEL_FRAGMENT_REPLY, [])
    assert "이상한 문체좀 그만 쓰라니까" in said and "'추천: 없앰'" in said
    for lines in (
        "- 내용: 새 워게임의 정상 고객 요청, 공격 요청, 문제 글 초안을 AI가 씀. 아직 코드는 없음\n"
        "- 위험: 테스트가 엉뚱한 요청을 기준으로 삼음\n- 추천: 이번 안에서는 빼고 다시 여쭘",
        "- **지금:** 새 문제 화면에 안내만 나와서 문제 글을 쓸 수 없음\n- **바꾸면:** 점검 중에도 초안을 저장함\n"
        "- **추천:** 허용\n- **대가:** 학습자 화면은 그대로임",
    ):
        assert "이상한 문체좀 그만 쓰라니까" in reply.verdict(lines, []), lines[:40]
    for fine in (
        "- 테스트: 31개 통과\n- 배포: 플랫폼 VM 반영\n- push: dev fast-forward",
        "- 배포: 반영됨\n- push: 끝남\n- 테스트: 통과함",
        "- 지금: 별도 페이지에서 설정을 만듭니다.\n- 문제점: 워게임을 바꾸면 틀린 오류가 납니다.\n"
        "- 근거: 저장된 설정 35개는 모두 자동 테스트가 남겼습니다.",
        "- 근거: 35개\n- 대가: 복사\n\n- 위험: 없음",
        SENTENCE_REPLY,
    ):
        assert reply.verdict(fine, []) == "", fine[:40]


asked_back_module = load("cr_asked_back", ROOT / ".claude/hooks/asked_back.py")
BOT_STEP_RULINGS = (
    "# Decisions\n\n## 2026-11-24 — Player vs AI rounds\n\n- **Difficulty is three steps**, chosen by the learner.\n\n"
    "## 2026-12-08 — A problem names one bot step\n\nUser-orders #184, gate 1 approved on 2026-12-08 with mockup 3. A "
    "published problem names exactly one (`one_bot_step` otherwise).\n",
    "| 184 | 문제 만들기 화면 | 12-08 | 끝남 | 사용자 \"시안 3으로 가자\" | | |\n")
APPROVAL_AS_RELAYED = ("12-08에 승인하신 문제 편집 화면 설계는 이와 다릅니다. 문제를 만드는 사람이 난이도를 하나 정하고, 학습자는 "
                       "고르지 않습니다.")


def test_every_reply_the_stop_hook_sends_back_asks_for_the_corrected_sentences_only(tmp_path):
    said = stopped_on(tmp_path, WITHDRAWING_REPLY, [(REQUEST_RECORD_QUESTION, "뭔 소리야 야 제대로 안하냐")])
    assert "마음대로 정해" in said and "고친 문장만" in said and "2번 말하는거" in said
    assert "draft-check" in said
    (tmp_path / "user-orders.md").write_text(
        ORDERS.splitlines()[0] + "\n|---|\n| 1 | a | 12-19 | 끝남 | c | fast `false` | d |\n", encoding="utf-8")
    ledger = json.loads(hook(".claude/hooks/orders-stop.sh", "{}", CR_WORK_DIR=str(tmp_path),
                             CLAUDE_PROJECT_DIR=str(ROOT)).stdout)
    assert ledger["decision"] == "block" and "다시 보내지 말고" in ledger["reason"]
    assert "다시 보내지 말고" in open_checks.STOP_HELD


def test_a_problem_called_by_its_database_number_is_sent_back_and_not_asked(tmp_path):
    for said in ("공개된 16, 17, 19, 20번 문제에는 봇 난이도가 세 개 저장돼 있습니다.",
                 "문제 #43(공개 안 됨)은 약 2,300자입니다.", "pvp 21번 문제는 공개돼 있습니다."):
        assert "문제 번호 저거좀 신경쓰인다" in reply.verdict(said, []), said
    for fine in ("문제 1~6번을 고쳐 클라우드에 배포했습니다.", "1번 문제점은 봇 안내문입니다.",
                 "#221 점검 표는 배포했습니다.", "\"방어 봇이 지키는 게시판에서 회원 계정 빼내기\" 문제의 글을 고쳤습니다.",
                 "문제 번호(16, 17, 19, 20)는 데이터베이스가 붙인 번호입니다."):
        assert reply.verdict(fine, []) == "", fine
    by_number = {**PLAIN_QUESTION, "question": PLAIN_QUESTION["question"].replace("고객이 다시", "16, 17번 문제에서 고객이 다시")}
    assert "데이터베이스 번호 '16, 17번 문제'" in asked_in(tmp_path, GOOD_RECORD, by_number)
    assert "데이터베이스 번호" not in asked_in(tmp_path, GOOD_RECORD, PLAIN_QUESTION)


def test_a_reply_saying_the_user_decided_something_on_a_date_quotes_the_users_words_from_that_day():
    for said in (APPROVAL_AS_RELAYED,
                 "그런데 12-08에 승인하신 문제 편집 화면 설계는 \"공개 문제 하나에는 봇 난이도를 하나만 정한다\"였습니다.",
                 "12월 8일에 고르신 시안대로 만들었습니다."):
        refused = reply.verdict(said, [], rulings=BOT_STEP_RULINGS)
        assert "내가 학습자가 고를 수 있도록 하라고 했는데?" in refused and "12-8" in refused, said
    for fine in (APPROVAL_AS_RELAYED + " 그날 하신 말은 \"시안 3으로 가자\"였습니다.",
                 "말씀하신 대로입니다. 학습자가 고르게 하라고 하신 게 맞습니다.",
                 "사용자 말 \"12-08에 승인하신 설계\"를 그대로 옮깁니다.",
                 "12-08 항목은 에이전트가 쓴 설계만 적었습니다."):
        assert reply.verdict(fine, [], rulings=BOT_STEP_RULINGS) == "", fine


def test_a_reply_that_closes_a_check_as_beyond_a_machine_names_the_source_it_looked_up():
    said = "색감이 슬롭이라는 지적: 취향은 기계로 셀 수 없어 검사가 없습니다."
    assert "인터넷 찾아보면 바로 나오잖아" in reply.verdict(said, [])
    assert reply.verdict(said.replace("없습니다.", "없다고 봤지만 https://example.org/palette 의 대비 기준으로 잽니다."), []) == ""
    assert reply.verdict("이유 인용 검사는 그 문장이 정말 이유를 말하는지는 판별하지 못합니다.", []) == ""


def test_an_asked_back_question_stays_open_while_the_transcript_holds_it_as_request_blobs_first(tmp_path):
    question = {"header": "봇 난이도", "question": "1. a 2. b 네 문제의 봇 난이도를 어떻게 할까요?",
                "options": [{"label": "하나로 (추천)"}, {"label": "그대로"}]}
    answer = "The user answered: \"1. a 2. b 네 문제의 봇 난이도를 어떻게 할까요?\"=\"난이도가 하나여야 한다는게 뭔소리야? 정확하게 말해\"."
    use = {"type": "tool_use", "id": "ask9", "name": "AskUserQuestion", "input": {"questions": [question]}}
    result = {"type": "tool_result", "tool_use_id": "ask9", "content": answer}
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
    blobs = [{"type": "api-request-blob", "message": {"role": "assistant", "content": [use]}},
             {"type": "api-request-blob", "message": {"role": "user", "content": [result]}}]
    flushed = [{"type": "assistant", "timestamp": stamp, "message": {"role": "assistant", "content": [use]}},
               {"type": "user", "timestamp": stamp, "message": {"role": "user", "content": [result]}}]
    for lines in (blobs, blobs + flushed):
        transcript = tmp_path / "t.jsonl"
        transcript.write_text("".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines), encoding="utf-8")
        assert [one["header"] for one in asked_back_module.open_questions(str(transcript), time.time())] == ["봇 난이도"]
    old = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - 13 * 3600))
    stale = blobs + [{**entry, "timestamp": old} for entry in flushed]
    transcript.write_text("".join(json.dumps(line, ensure_ascii=False) + "\n" for line in stale), encoding="utf-8")
    assert asked_back_module.open_questions(str(transcript), time.time()) == []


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


def test_a_question_about_a_player_breaking_their_own_rounds_judge_is_not_asked(tmp_path):
    for motive in ("[일부러] 공격 플레이어가 판정 파일을 고쳐 빼내지 않은 목표를 잃은 것으로 만듦, 얻는 것: 실제로 하지 않은 탈취가 "
                   "결과에 남음",
                   "[일부러] 공격자가 root로 들어가 결과를 바꿈, 얻는 것: 결과를 속임"):
        record = GOOD_RECORD.replace("[실수] 방어자가 룰을 고치다가 실수로 고객을 막음", motive)
        assert "파괘 하면 실패처리하면 끝인데?" in asked_in(tmp_path, record, PLAIN_QUESTION), motive
    tampering = GOOD_RECORD.replace("  3. 결과에 실수 1로 나옴", "  3. root를 얻은 플레이어가 판정 파일을 고쳐 결과에 실수 1로 나옴")
    tampering = tampering.replace("[실수] 방어자가 룰을 고치다가 실수로 고객을 막음",
                                  "[일부러] 공격자가 막힌 출발지 대신 새 출발지로 바꿈, 얻는 것: 막힌 뒤에도 공격을 이어 감")
    assert "파괘 하면 실패처리하면 끝인데?" in asked_in(tmp_path, tampering, PLAIN_QUESTION)
    kept = GOOD_RECORD.replace("[실수] 방어자가 룰을 고치다가 실수로 고객을 막음",
                               "[일부러] 공격자가 막힌 출발지 대신 새 출발지로 바꿈, 얻는 것: 막힌 뒤에도 공격을 이어 감")
    assert asked_in(tmp_path, kept, PLAIN_QUESTION) == ""


def test_a_design_question_quotes_the_products_purpose_and_says_why_the_option_fits(tmp_path):
    assert asked_in(tmp_path, NO_CODE_RECORD, NO_CODE_QUESTION) == ""
    without = NO_CODE_RECORD.replace("- 목적: CLAUDE.md:3 `Every UI action is a REST API first.` 학습자가 브라우저로 그 API를 쓰므로 "
                                     "인증서가 필요함\n", "")
    assert "질문하기전에 생각좀 해" in asked_in(tmp_path, without, NO_CODE_QUESTION)
    elsewhere = without.replace("- 규칙:", "- 목적: core/rules.py:2 `return MISTAKES_ALLOWED` 맞음\n- 규칙:")
    assert "질문하기전에 생각좀 해" in asked_in(tmp_path, elsewhere, NO_CODE_QUESTION)
