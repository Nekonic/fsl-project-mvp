#!/usr/bin/env python3

import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from wording_rules import PROBLEM_ID

MOST_QUESTIONS = 3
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


def verdict(payload: dict) -> str:
    questions = [question for question in (payload.get("tool_input") or {}).get("questions") or []
                 if isinstance(question, dict)]
    if len(questions) > MOST_QUESTIONS:
        return TOO_MANY.format(count=len(questions), most=MOST_QUESTIONS)
    found = [f"[{question.get('header')}] " + " ".join(problems)
             for question in questions if (problems := question_problems(question))]
    return "질문을 보내기 전에 고칠 것: " + " / ".join(found) if found else ""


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
