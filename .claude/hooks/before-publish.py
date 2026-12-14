#!/usr/bin/env python3

import html
import json
import re
import sys
from pathlib import Path

LONG_BLOCK = 200
MOST_LONG_BLOCKS = 60
BLOCK = re.compile(r"<(p|li|td|dd|blockquote)\b[^>]*>([\s\S]*?)</\1>", re.I)
HIDDEN = re.compile(r"<(script|style|svg|template)\b[\s\S]*?</\1>", re.I)
TAG = re.compile(r"<[^>]+>")
PAGE = (".html", ".htm")
WALL_OF_PROSE = (
    "발행하려는 페이지 {name}에 {count}자가 넘는 글 덩어리(문단, 목록 줄, 표 칸)가 {long}개입니다({most}개까지). 사용자가 "
    "읽는 페이지는 글을 줄이고, 흐름은 눌러 보는 그림이나 표로 보여 주세요: 누르면 하는 일 한 줄과 코드 위치가 나오게 하고, "
    "긴 설명은 짧은 줄로 쪼갭니다. 2026-12-15 사용자가 문단 709개짜리 코드베이스 지도를 보고 \"이거 왜 개판이냐 / 말을 "
    "못알아먹겠어 / 글을 못쓰면 인터렉트브하게 뭐 시각화를 잘 하라니까\"라고 했습니다(user-orders #212, #214). 이 검사는 "
    "글 덩어리 수만 셉니다."
)


def long_blocks(page: str) -> int:
    shown = HIDDEN.sub("", page)
    texts = (" ".join(html.unescape(TAG.sub(" ", body)).split()) for _, body in BLOCK.findall(shown))
    return sum(1 for text in texts if len(text) > LONG_BLOCK)


def pages(tool_input: dict) -> list[tuple[str, str]]:
    found = []
    if isinstance(tool_input.get("content"), str):
        found.append(("index.html", tool_input["content"]))
    for given in tool_input.get("files") or []:
        if not isinstance(given, dict) or not str(given.get("as") or "").lower().endswith(PAGE):
            continue
        path = Path(str(given.get("path") or ""))
        if path.is_file():
            found.append((str(given.get("as")), path.read_text(encoding="utf-8", errors="replace")))
    return found


def verdict(payload: dict) -> str:
    for name, page in pages(payload.get("tool_input") or {}):
        count = long_blocks(page)
        if count > MOST_LONG_BLOCKS:
            return WALL_OF_PROSE.format(name=name, count=LONG_BLOCK, long=count, most=MOST_LONG_BLOCKS)
    return ""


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
