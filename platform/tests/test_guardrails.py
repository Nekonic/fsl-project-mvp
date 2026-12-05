import importlib.util
import json
import os
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path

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

ORDERS = """| # | 지시 (사용자 말) | 날짜 | 상태 | 근거 / 남은 것 | 검사 | 안 본 것 |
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
    order = orders.Order("1", "demo", "끝남", "test -s ~/.cache/fsl-work/pvp-check/board/checks.json", True, "")
    outcome = orders.checked(order, 5)

    assert outcome.result == "fail" and outcome.defect and "pvp-check" in outcome.detail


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
    assert reply.verdict("질문: 배포할지. 영향: VM이 20분 멈춤. 추천: 지금(`bin/facts`: slot 4개 free). "
                         "답이 없으면 10분 뒤 배포합니다. 할까요?", []) == ""
    assert reply.verdict("dev에 올렸습니다.", []) == ""
    assert reply.verdict("`ls?` 를 돌렸습니다.", []) == ""


def test_more_than_three_questions_at_once_are_sent_back():
    context = "질문: 무엇을 할지. 영향: x. 추천: y(`bin/facts`: free). 답이 없으면 y로 합니다."

    assert "3개까지" in reply.verdict(context + " A 할까요? B 할까요? C 할까요? D 할까요?", [])
    assert reply.verdict(context + " A 할까요? B 할까요? C 할까요?", []) == ""


def test_a_recommendation_in_a_question_needs_a_basis_on_its_line():
    asked = "질문: 배포할지. 영향: VM 20분 멈춤. 답이 없으면 기다립니다. 할까요?\n추천: 지금{basis}"

    assert "근거가 없습니다" in reply.verdict(asked.format(basis=""), [])
    for basis in ("(bin/verify:31)", "(`bin/facts` 결과: slot 1 free)", '("pvp 15분" 사용자 11-28)',
                  "(https://docs.suricata.io/)"):
        assert reply.verdict(asked.format(basis=basis), []) == "", basis


def test_a_command_for_the_user_to_run_says_what_was_checked_and_what_was_not():
    assert "확인한 것" in reply.verdict("`bin/cloud up` 을 실행해 주세요.", [])
    assert reply.verdict("`bin/cloud up` 을 실행해 주세요. 확인한 것: 템플릿 렌더링. 확인하지 않은 것: Heat 쪽 쿼터.",
                         []) == ""


def test_a_word_the_user_asked_about_needs_its_meaning_in_the_same_reply():
    assert "대본" in reply.verdict("대본를 다시 만들었습니다.", ["대본"])
    assert reply.verdict("대본(룰 테스트가 다시 보내는 요청)를 다시 만들었습니다.", ["대본"]) == ""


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
