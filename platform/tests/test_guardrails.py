import base64
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
UNKNOWN = "1" * 40
MASKED = "Zelkova"

STATE = """# State

## Where things stand

- Not backlog: anything here.

## Known gaps

What is left:

- Kibana is English. 사용자 11-30: "나중에"
- The jump key changes
  on every rebuild (the user, 11-25: "마지막 작업").

## Tried and thrown away

- Django.

## Open points

1. Who runs it. 사용자 12-01: "나중에 정함"
"""
VERIFY = """#!/bin/sh
echo "$@" >> "{ran}"
echo first line of the run
seq 1 500
printf 'FAILED tests/test_x.py::test_y - assert 1 == 2\\n'
printf '\\033[31mFAIL\\033[0m front/ vitest\\n'
seq 501 900
test ! -e "{fails}"
"""


class Repository:
    def __init__(self, home):
        self.home, self.work, self.origin = home, home / "work", home / "origin.git"
        self.cache, self.ran, self.fails = home / ".cache/fsl-work", home / "verify-ran", home / "verify-fails"
        self.cache.mkdir(parents=True)
        self.work.mkdir()
        self.env = {name: value for name, value in os.environ.items() if not name.startswith(("CR_", "GIT_"))}
        self.env |= {"HOME": str(home)}
        self.git("init", "-q", "--bare", str(self.origin))
        self.git("init", "-q")
        for name, value in {"user.name": "t", "user.email": "t@localhost", "core.hooksPath": ".githooks",
                            "advice.detachedHead": "false"}.items():
            self.git("config", name, value)
        self.git("remote", "add", "origin", str(self.origin))
        in_two_seconds = (ROOT / "bin/orders-check").read_text().replace("FAST_BUDGET_SECONDS = 10.0",
                                                                        "FAST_BUDGET_SECONDS = 2.0")
        for path, text in {".githooks/pre-push": (ROOT / ".githooks/pre-push").read_text(),
                           "bin/release-check": (ROOT / "bin/release-check").read_text(),
                           "bin/orders-check": in_two_seconds,
                           "bin/verify": VERIFY.format(ran=self.ran, fails=self.fails)}.items():
            self.write(path, text)
            (self.work / path).chmod(0o755)
        self.write("docs/STATE.md", STATE)
        self.write("marker", "kept\n")
        self.first = self.commit("one")
        self.git("push", "-q", "--no-verify", "origin", "HEAD:refs/heads/dev")

    def git(self, *arguments, check=True):
        done = subprocess.run(["git", *arguments], cwd=self.work, env=self.env, capture_output=True, text=True,
                              timeout=60)
        assert done.returncode == 0 or not check, done.stdout + done.stderr
        return done.stdout.strip() if check else done

    def write(self, path, text):
        (self.work / path).parent.mkdir(parents=True, exist_ok=True)
        (self.work / path).write_text(text, encoding="utf-8")

    def commit(self, subject):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def release(self, tag, /, **changed):
        self.git("tag", "-a", tag, "-m", tag)
        steps = {step: "done" for step in ("orders", "defects", "final-check", "docs-review")}
        record = {"tag": tag, "commit": self.git("rev-parse", "HEAD"), **steps, **changed}
        text = f"tag: {record.pop('tag')}\ncommit: {record.pop('commit')}\n" + "".join(
            f"- [{'x' if evidence else ' '}] {step}: {evidence}\n" for step, evidence in record.items())
        (self.work / f".git/release-{tag}.md").write_text(text, encoding="utf-8")

    def orders(self, *rows, name="user-orders.md"):
        header = "| # | 지시 (사용자 말) | 날짜 | 상태 | 근거 / 남은 일 | 검사 | 미확인 |\n|---|---|---|---|---|---|---|\n"
        (self.cache / name).write_text(header + "".join(f"{row}\n" for row in rows), encoding="utf-8")

    def push(self, refspec):
        done = self.git("push", "origin", refspec, check=False)
        return done.returncode == 0, done.stdout + done.stderr


@pytest.fixture
def repository(tmp_path):
    return Repository(tmp_path)


def test_main_takes_a_released_version_alone_or_a_commit_that_carries_its_very_tree(repository):
    assert "release skill" in repository.push("HEAD:refs/heads/main")[1]
    repository.git("tag", "v0.9.0")
    assert not repository.push("HEAD:refs/heads/main")[0]
    repository.release("v1.0.0")
    assert repository.push("HEAD:refs/heads/main")[0]
    repository.write("marker", "changed after the release\n")
    repository.commit("two")
    assert not repository.push("HEAD:refs/heads/main")[0]
    repository.git("reset", "-q", "--hard", "v1.0.0")
    repository.commit("v1.0.0 on main")
    assert repository.push("HEAD:refs/heads/main")[0]


@pytest.mark.parametrize("branch", ["dev", "main"])
def test_dev_and_main_are_never_moved_back_replaced_or_deleted(repository, branch):
    repository.release("v1.0.0")
    repository.commit("somebody else's")
    repository.git("push", "-q", "--no-verify", "origin", f"HEAD:refs/heads/{branch}")
    repository.git("checkout", "-q", "v1.0.0")

    for refspec in (f"+v1.0.0^{{commit}}:refs/heads/{branch}", f":refs/heads/{branch}"):
        went, said = repository.push(refspec)
        assert not went and "pre-push: refused" in said, refspec


def test_other_branches_are_pushed_forced_and_deleted_without_a_check(repository):
    repository.commit("two")
    for refspec in ("HEAD:refs/heads/work", f"+{repository.first}:refs/heads/work", ":refs/heads/work"):
        assert repository.push(refspec)[0]
    assert not repository.ran.exists()


def test_a_released_version_is_not_pushed_over_a_commit_that_can_be_neither_found_nor_fetched(repository):
    repository.release("v1.0.0")
    done = subprocess.run([".githooks/pre-push", "unreachable", "unused"], cwd=repository.work, env=repository.env,
                          input=f"refs/heads/x {repository.first} refs/heads/main {UNKNOWN}\n", capture_output=True,
                          text=True, timeout=60)

    assert done.returncode == 1 and "only as a fast-forward" in done.stdout


OPEN_ROW = "| 6 | not started | 12-06 | 남음 | {why} | | |"


@pytest.mark.parametrize("record,backlog,row,refusal", [
    ({}, "", OPEN_ROW.format(why='미룸: 사용자 12-06 "이건 다음 버전에"'), None),
    (None, "", "", "no release record"),
    ({"tag": "v0.9.0"}, "", "", "no line 'tag: v1.0.0'"),
    ({"commit": UNKNOWN}, "", "", "another commit"),
    ({"docs-review": ""}, "", "", "docs-review"),
    ({}, "- The port is closed.\n", "", "The port is closed"),
    ({}, "", OPEN_ROW.format(why='사용자 12-06 "이거 해줘"'), "user-orders #6"),
])
def test_a_version_tag_goes_out_only_when_released_with_nothing_left_open(repository, record, backlog, row, refusal):
    repository.write("docs/STATE.md", STATE.replace("- Kibana", backlog + "- Kibana"))
    repository.commit("two")
    if record is None:
        repository.git("tag", "-a", "v1.0.0", "-m", "v1.0.0")
    else:
        repository.release("v1.0.0", **record)
    repository.orders(row)

    went, said = repository.push("v1.0.0")

    assert went is (refusal is None), said
    assert went or (refusal in said and said.count("release-check: ") == 2)


def test_a_version_tag_goes_out_where_the_order_list_is_not_kept_and_says_it_was_not_read(repository):
    repository.release("v1.0.0")

    went, said = repository.push("v1.0.0")

    assert went and "were not checked" in said


def test_dev_takes_only_what_bin_verify_passes_and_a_refusal_keeps_its_output(repository):
    repository.commit("two")
    repository.fails.touch()

    went, said = repository.push("HEAD:refs/heads/dev")

    [log] = (repository.cache / "pre-push").iterdir()
    assert not went and said.count(str(log)) == 2
    assert log.read_text().splitlines()[0] == "first line of the run" and log.read_text().splitlines()[-1] == "900"
    named = said.split("what failed:", 1)[1]
    assert "FAILED tests/test_x.py::test_y - assert 1 == 2" in named and "FAIL front/ vitest" in named
    log.unlink()
    repository.fails.unlink()
    assert repository.push("HEAD:refs/heads/dev")[0]
    assert list((repository.cache / "pre-push").iterdir()) == []


def test_bin_verify_is_skipped_only_for_a_tree_it_passed_against_the_same_dev(repository):
    repository.write("marker", "changed\n")
    repository.commit("two")
    tree = repository.git("rev-parse", "HEAD^{tree}")
    repository.fails.touch()

    for recorded, went in ((f"{UNKNOWN} {tree}", False), (tree, False), (f"{repository.first} {UNKNOWN}", False),
                           (f"{repository.first} {tree}", True)):
        (repository.cache / "verified-trees.txt").write_text(recorded + "\n")
        assert repository.push("HEAD:refs/heads/dev")[0] is went, recorded


MARKER = "git show origin/dev:marker \\| grep -q {}"


@pytest.mark.parametrize("check,ledger,went,said", [
    (MARKER.format("kept"), "user-orders.md", False, "| 13 "),
    (MARKER.format("kept"), "user-orders-archive.md", False, "| 13 "),
    (MARKER.format("gone"), "user-orders.md", True, ""),
    ("false", "user-orders.md", True, ""),
    ("sleep 30", "user-orders.md", True, "#13"),
    ("test -s /tmp/run.log", "user-orders.md", True, "#13"),
])
def test_a_dev_push_is_refused_for_a_done_row_that_held_before_it_and_no_other(repository, check, ledger, went, said):
    repository.write("marker", "gone\n")
    repository.commit("two")
    repository.orders()
    repository.orders(f"| 13 | marker | 12-01 | 끝남 | c | fast `{check}` | d |",
                      "| 14 | still open | 12-01 | 남음 | c | fast `false` | d |", name=ledger)

    passed, output = repository.push("HEAD:refs/heads/dev")

    assert passed is went and said in output, output


@pytest.mark.parametrize("branch", ["dev", "main"])
def test_a_masked_name_reaches_dev_or_main_in_no_line_message_or_path_and_is_not_echoed(repository, branch):
    (repository.cache / "masked-names.txt").write_text(f"{MASKED}\n\n")
    repository.git("push", "-q", "--no-verify", "origin", "HEAD:refs/heads/main")
    for path, text, subject in (("notes.md", f"ssh {MASKED.upper()}@host\n", "two"), ("notes.md", "x\n", f"to {MASKED}"),
                                (f"{MASKED.lower()}.md", "x\n", "two")):
        repository.write(path, text)
        repository.commit(subject)
        went, said = repository.push(f"HEAD:refs/heads/{branch}")
        assert not went and "컨트롤러" in said and MASKED.lower() not in said.lower(), said
        repository.git("reset", "-q", "--hard", repository.first)
    repository.write("notes.md", "the controller\n")
    repository.commit("two")
    repository.release("v1.0.0")

    assert repository.push(f"HEAD:refs/heads/{branch}")[0]


def test_a_commit_message_with_an_attribution_line_is_refused(tmp_path):
    def refused(line):
        (tmp_path / "message").write_text(f"Fix the thing\n\n{line}\n")
        return subprocess.run([str(ROOT / ".githooks/commit-msg"), str(tmp_path / "message")],
                              capture_output=True, timeout=20).returncode != 0

    assert [refused(line) for line in ("a body", "Claude-Session: https://example.invalid/x",
                                       "Co-authored-by: someone <a@b>", "see https://claude.ai/code/session_x")] == [
        False, True, True, True]


def sent_out(tmp_path, tool, given):
    wired = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    commands = [one["command"] for entry in wired if re.fullmatch(entry["matcher"], tool) for one in entry["hooks"]]
    said = "".join(subprocess.run(
        ["sh", "-c", command], input=json.dumps({"tool_name": tool, "tool_input": given}), capture_output=True,
        text=True, timeout=20, env={**os.environ, "CLAUDE_PROJECT_DIR": str(ROOT), "CR_WORK_DIR": str(tmp_path),
                                    "CR_MASKED_NAMES": str(tmp_path / "masked-names.txt")}).stdout
                   for command in commands)
    assert MASKED.lower() not in said.lower()
    return not said.strip() or json.loads(said)["hookSpecificOutput"]["permissionDecision"] != "deny"


@pytest.mark.parametrize("name,goes", [(MASKED.lower(), False), (MASKED.upper(), False), ("controller", True)])
def test_a_page_or_a_drive_file_holding_a_masked_name_is_not_sent_out(tmp_path, name, goes):
    (tmp_path / "masked-names.txt").write_text(f"{MASKED}\n\n")
    picture, packed = tmp_path / "shot.svg", tmp_path / "conversation.jsonl.gz"
    picture.write_text(f"<svg><text>root@{name}</text></svg>")
    packed.write_bytes(gzip.compress(b" " * (3 * 1024 * 1024) + f"ssh {name}\n".encode()))
    artifacts, drive = "mcp__claude-artifacts__", "mcp__claude_ai_Google_Drive__"

    for tool, given in (
        (artifacts + "publish_version", {"content": f"<!DOCTYPE html><p>{name}</p>", "title": "x"}),
        (artifacts + "publish_version", {"content": "<!DOCTYPE html><p>x</p>", "title": name}),
        (artifacts + "edit_version", {"slug": "s", "edits": [{"old_text": "a", "new_text": name}]}),
        (artifacts + "publish_files", {"files": [{"as": "shot.svg", "path": str(picture)}]}),
        (drive + "create_file", {"title": "x", "textContent": f"root@{name}"}),
        (drive + "create_file", {"title": "x", "base64Content": base64.b64encode(f"at {name}".encode()).decode()}),
        (drive + "create_file", {"title": "x", "base64Content": base64.b64encode(packed.read_bytes()).decode()}),
        (drive + "create_file", {"title": "x", "base64Content":
                                 f"sha256:{hashlib.sha256(packed.read_bytes()).hexdigest()}:{packed}"}),
        (drive + "update_file", {"fileId": "f", "title": f"{name} backup"}),
    ):
        assert sent_out(tmp_path, tool, given) is goes, (tool, list(given))


def asked(tmp_path, question):
    given = {"transcript_path": str(tmp_path / "talk.jsonl"), "tool_input": {"questions": [
        {"header": "Address", "question": question, "options": [{"label": "New name (추천)"}, {"label": "Leave it"}]}]}}
    hook = subprocess.run(["python3", ROOT / ".claude/hooks/before-question.py"], input=json.dumps(given), text=True,
                          capture_output=True, check=True, env={**os.environ, "CR_WORK_DIR": str(tmp_path)})
    assert hook.stderr == ""
    return json.loads(hook.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if hook.stdout else ""


def test_a_question_goes_out_only_after_the_users_own_words_on_it_were_shown(tmp_path):
    human, told = {"kind": "human"}, "The user answered: \"Which host serves the VPN?\"=\"the router\". Read the answers"
    talk = [{"type": "user", "origin": human, "message": {"content": "the VPN name is w1.range.example, use it"}},
            {"type": "attachment", "attachment": {"type": "queued_command", "origin": human, "prompt": "VPN port is open"}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "content": told}]}},
            {"type": "user", "origin": {"kind": "task-notification"}, "message": {"content": "VPN name: ask the owner"}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "content": "3 answered: VPN name"}]}},
            *({"type": "user", "origin": human, "message": {"content": f"unrelated remark {n}"}} for n in range(6))]
    (tmp_path / "talk.jsonl").write_text("".join(
        json.dumps({"timestamp": f"2026-01-01T00:{minute:02}:00.000Z", **entry}, separators=(",", ":")) + "\n"
        for minute, entry in enumerate(talk)))
    (tmp_path / "user-orders.md").write_text("| 7 | VPN name in the profile | 01-01 | done |\n| 8 | colours | 01-01 | done |\n")
    question = "Which DNS name should the VPN profile of a learner use?"
    shown = asked(tmp_path, question)
    for said in ("the VPN name is w1.range.example, use it", "VPN port is open", "the router", "#7 VPN name in the profile",
                 "unrelated remark 5"):
        assert said in shown
    assert "ask the owner" not in shown and "3 answered" not in shown
    assert asked(tmp_path, question + " Pick one.") == ""
    assert "w1.range.example" in asked(tmp_path, "Is a second VPN server worth building for ten people?")


def heard(tmp_path, event, **given):
    wired = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))["hooks"][event]
    sent = json.dumps({"hook_event_name": event, "session_id": "talk", "stop_hook_active": False, **given})
    return "".join(subprocess.run(
        ["sh", "-c", hook["command"]], input=sent, capture_output=True, text=True, timeout=20,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(tmp_path / "checkout"), "CR_WORK_DIR": str(tmp_path),
             "CR_MEMORY_DIR": str(tmp_path / "none")}).stdout for entry in wired for hook in entry["hooks"])


def test_a_wording_slip_in_a_shown_reply_is_told_with_the_next_prompt_and_a_wrong_line_at_once(tmp_path):
    (tmp_path / "checkout").mkdir()
    shutil.copytree(ROOT / ".claude", tmp_path / "checkout/.claude")
    (tmp_path / "talk.jsonl").write_text(json.dumps({"type": "user", "message": {"content": "go on"}}) + "\n")
    (tmp_path / "asked-words.txt").write_text("대본\n", encoding="utf-8")

    assert heard(tmp_path, "Stop", last_assistant_message="대본에서 이미지가 만들어지는 곳: `bin/bake`") == ""
    assert "대본" in heard(tmp_path, "UserPromptSubmit")
    assert heard(tmp_path, "UserPromptSubmit") == ""

    wrong = heard(tmp_path, "Stop", last_assistant_message="It is at views.py:12.", transcript_path=str(tmp_path / "talk.jsonl"))
    assert json.loads(wrong)["decision"] == "block" and "views.py" in wrong
