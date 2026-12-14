#!/usr/bin/env python3

import json
import sys

ROOT_ALLOWED = {"FSL"}
AT_ROOT = (
    "Drive 맨 위(루트)에 '{title}'을(를) 만들려고 합니다. 이 프로젝트의 백업은 모두 FSL 폴더 아래에 둡니다: "
    "https://drive.google.com/drive/folders/1bBA0ibQ4YlOMv8wNss38UVKVOp0FVGZi (대화 기록은 'FSL/대화 기록' 아래 날짜별 "
    "폴더, 라운드 기록은 'FSL/라운드 기록 백업 …'). parentId에 그 아래 폴더를 주세요. 2026-12-12 사용자: \"FSL 폴더 안에 뭐 "
    "따로 분리를 하던가 왜 루트에다가 따로놔? 들어가기도 힘들고\" (12-01 대화 기록 폴더와 12-11 라운드 기록 폴더를 루트에 "
    "만들었음, 메모리 drive-backups-under-fsl, user-orders #214)."
)


def verdict(payload: dict) -> str:
    given = payload.get("tool_input") or {}
    parent = str(given.get("parentId") or "").strip()
    title = str(given.get("title") or "").strip()
    if parent and parent != "root":
        return ""
    if title in ROOT_ALLOWED:
        return ""
    return AT_ROOT.format(title=title)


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
