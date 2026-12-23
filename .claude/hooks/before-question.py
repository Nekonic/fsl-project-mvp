#!/usr/bin/env python3

import json
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import user_words
from wording_rules import PROBLEM_ID, WORK

MOST_QUESTIONS = 3
SHOWN = WORK / "question-shown.json"
SHOWN_FOR = 3600
SAME = 0.5
READ_FIRST = (
    "질문을 보내기 전에 아래를 읽으세요. 여기에 답이 있거나 설정, 코드, 읽기 명령으로 알 수 있으면 묻지 말고 그대로 한 뒤 "
    "보고합니다. 에이전트 보고나 요약이 사용자에게 물으라고 적은 항목이면 그 사실을 직접 연 뒤에만 묻습니다. 여기에 답이 "
    "없으면 같은 질문을 다시 보내면 나갑니다(사용자 12-23 \"야 내가 안줬냐? … 너 안찾아봐?\").\n{words}"
)
TOO_MANY = (
    "질문이 {count}개입니다. 한 번에 {most}개까지 묻습니다. 기록된 규칙으로 정할 수 있는 것은 정해서 보고하고, 지금 막히는 "
    "{most}개만 물으세요."
)
NO_RECOMMENDATION = (
    "첫 선택지 이름에 '(추천)'이 없습니다: 추천안을 맨 앞에 두고 그 근거를 질문 글에 씁니다."
)
BY_ID = (
    "'{found}': 문제를 데이터베이스 번호로 부릅니다. 사용자는 문제를 제목으로 압니다(사용자 12-19 \"저거 ID로 내부에서만 "
    "쓰는거 맞지?\")."
)


def shown_text(question: dict) -> str:
    options = question.get("options") or []
    parts = [str(question.get("question") or ""), str(question.get("header") or "")]
    parts += [str(option.get(key) or "") for option in options if isinstance(option, dict)
              for key in ("label", "description")]
    return "\n".join(parts)


def question_problems(question: dict) -> list[str]:
    problems = []
    options = [option for option in question.get("options") or [] if isinstance(option, dict)]
    if options and not question.get("multiSelect") and "추천" not in str(options[0].get("label") or ""):
        problems.append(NO_RECOMMENDATION)
    by_id = PROBLEM_ID.search(shown_text(question))
    if by_id:
        problems.append(BY_ID.format(found=by_id.group(0)))
    return problems


def asked_terms(question: dict) -> set[str]:
    return set(user_words.terms(str(question.get("question") or "")))


def shown_before(question: dict, now: float) -> bool:
    try:
        shown = json.loads(SHOWN.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    asked = asked_terms(question)
    return any(now - one["at"] < SHOWN_FOR and len(asked & set(one["terms"])) >= SAME * len(asked) for one in shown)


def words_first(questions: list[dict], folder: Path, now: float) -> str:
    fresh = [question for question in questions if not shown_before(question, now)]
    if not fresh:
        return ""
    words = user_words.shown_for([(str(question.get("header")), shown_text(question)) for question in fresh],
                                 user_words.typed(folder))
    SHOWN.write_text(json.dumps([{"at": now, "terms": sorted(asked_terms(question))} for question in questions],
                                ensure_ascii=False), encoding="utf-8")
    return READ_FIRST.format(words=words)


def verdict(payload: dict) -> str:
    questions = [question for question in (payload.get("tool_input") or {}).get("questions") or []
                 if isinstance(question, dict)]
    if len(questions) > MOST_QUESTIONS:
        return TOO_MANY.format(count=len(questions), most=MOST_QUESTIONS)
    found = [f"[{question.get('header')}] " + " ".join(problems)
             for question in questions if (problems := question_problems(question))]
    if found:
        return "질문을 보내기 전에 고칠 것: " + " / ".join(found)
    transcript = payload.get("transcript_path")
    return words_first(questions, Path(transcript).parent, time.time()) if transcript else ""


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        reason = verdict(payload)
    except Exception:
        return 0
    if reason:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": reason}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
