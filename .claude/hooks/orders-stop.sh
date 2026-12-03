#!/bin/sh

root="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
payload="$(cat)"
case "$payload" in
  *'"stop_hook_active":true'*|*'"stop_hook_active": true'*) exit 0 ;;
esac
python="$root/.venv/bin/python"
[ -x "$python" ] || python=python3
said="$(timeout 15 "$python" "$root/bin/orders-check" --fast 2>&1)"
code=$?
[ "$code" = 1 ] || exit 0
failing="$(printf '%s\n' "$said" | grep -E '\| (fail|검사 없음)|^빠진 지시' ; printf '%s\n' "$said" | tail -1)"
jq -cn --arg reason "user-orders.md가 실제와 맞지 않습니다. 끝남으로 적은 줄의 검사가 실패하면 고치거나 상태를 진행으로 되돌리고 이유를 보고하세요. 빠진 지시는 그 날짜와 DECISIONS 제목을 적은 줄을 추가하세요(상태 남음, 사용자 말 인용). 이 검사는 시킨 일이 정말 끝났는지 보려는 것입니다(사용자 11-28 \"내가 명령한걸 잘 수행하고 있는지 그걸해야지\"). 검사를 약하게 바꾸거나 줄을 지워 통과시키지 말고, 남은 일이면 바로 시작하세요(새 기능이면 게이트 1 계획부터):
$failing" '{decision:"block",reason:$reason}' 2>/dev/null || exit 0
