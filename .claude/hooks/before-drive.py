#!/usr/bin/env python3

import importlib.util
import json
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

ROOT_ALLOWED = {"FSL"}
READ_AS_DOCUMENT = ("text/html", "text/markdown")
AT_ROOT = (
    "Drive 맨 위(루트)에 '{title}'을(를) 만들려고 합니다. 이 프로젝트의 백업은 모두 FSL 폴더 아래에 둡니다: "
    "https://drive.google.com/drive/folders/1bBA0ibQ4YlOMv8wNss38UVKVOp0FVGZi (대화 기록은 'FSL/대화 기록' 아래 날짜별 "
    "폴더, 라운드 기록은 'FSL/라운드 기록 백업 …'). parentId에 그 아래 폴더를 주세요. 2026-12-12 사용자: \"FSL 폴더 안에 뭐 "
    "따로 분리를 하던가 왜 루트에다가 따로놔? 들어가기도 힘들고\" (12-01 대화 기록 폴더와 12-11 라운드 기록 폴더를 루트에 "
    "만들었음, 메모리 drive-backups-under-fsl, user-orders #214)."
)


def page_rules():
    loader = SourceFileLoader("cr_before_publish_for_drive", str(Path(__file__).with_name("before-publish.py")))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def wording(given: dict) -> str:
    kind = str(given.get("contentMimeType") or "").split(";")[0].strip().lower()
    text = given.get("textContent")
    if kind not in READ_AS_DOCUMENT or not isinstance(text, str) or given.get("disableConversionToGoogleType"):
        return ""
    rules = page_rules()
    problems = rules.wording_problems(text, rules.wording_rules.asked_words())
    if not problems:
        return ""
    return rules.WORDING.format(name=f"Drive 문서 '{given.get('title') or ''}'",
                                found="\n".join(f"- {problem}" for problem in problems))


def verdict(payload: dict) -> str:
    given = payload.get("tool_input") or {}
    parent = str(given.get("parentId") or "").strip()
    title = str(given.get("title") or "").strip()
    if (not parent or parent == "root") and title not in ROOT_ALLOWED:
        return AT_ROOT.format(title=title)
    return wording(given)


def main() -> int:
    try:
        reason = verdict(json.loads(sys.stdin.read() or "{}"))
    except Exception:
        return 0
    if reason:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": reason}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
