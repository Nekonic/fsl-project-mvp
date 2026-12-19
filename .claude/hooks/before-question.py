#!/usr/bin/env python3

import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from wording_rules import PROBLEM_ID

WORK = Path(os.environ.get("CR_WORK_DIR") or Path.home() / ".cache/fsl-work")
RECORD = "questions.md"
OLDEST_SECONDS = 30 * 60
TAIL_BYTES = 4_000_000
LONGEST_QUESTION = 450
MOST_QUESTIONS = 3
FEWEST_STEPS = 2
FEWEST_RECORD_STEPS = 3
FEWEST_STEP_CITATIONS = 2
NEAR_LINES = 3
LABELS = {"동작": "동작:", "길": "일어나는 길:", "코드 없음": "코드 없음:", "시나리오": "시나리오:", "동기": "동기:",
          "규칙": "규칙:", "목적": "목적:"}
READING_TOOLS = {"Read", "Grep", "Bash"}
RULE_FILES = {"CLAUDE.md", "DECISIONS.md", "user-orders.md"}
PRACTITIONER_WORDS = {"limit_req", "access_log", "error_log", "vCPU", "CLAUDE.md"}
KINDS = ("실수", "일부러", "시스템 파괴", "설계")
KIND = re.compile(r"\[([^\]]+)\]")
BREAKER = re.compile(r"(?:망가뜨리|파괴하|파괘하|부수|악용하)려는\s*(?:사람|사용자|이)"
                     r"|(?:시스템|플랫폼)[을를]?\s*(?:망가뜨리|파괴하|파괘하|부수|악용하)려")
GAIN = re.compile(r"얻는 것:\s*(.*)")
NO_GAIN = re.compile(r"^(?:없|아무|딱히|별로)|얻(?:는|을)\s*(?:것|게)[이은도]?\s*없")
MARK_ONLY = re.compile(r"(?:탐지|대응)\s*[·,/와과]?\s*(?:대응\s*)?[OX]|(?:탐지|대응|판정)\s*(?:표시|결과)|점수|복기")
PLATFORM_INSIDE = re.compile(r"^(?:플랫폼|판정|코드|함수)[이가은는]\s")
STEP = re.compile(r"(?:^|\s)\d{1,2}[.)]\s")
CITED_QUOTE = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w-]+\.[A-Za-z]{1,5}):(\d+)\s*`([^`\n]+)`")
ASCII_NAME_EDGE_BEFORE = r"(?<![A-Za-z0-9_-])"
ASCII_NAME_EDGE_AFTER = r"(?![A-Za-z0-9_])"
CODE_LIKE = re.compile(
    r"`"
    rf"|{ASCII_NAME_EDGE_BEFORE}[a-z][a-z0-9]*_[a-z0-9_]+{ASCII_NAME_EDGE_AFTER}"
    rf"|{ASCII_NAME_EDGE_BEFORE}[a-z]+[A-Z][A-Za-z]+{ASCII_NAME_EDGE_AFTER}"
    r"|(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_-]+\.[A-Za-z]{1,5}"
    rf"|{ASCII_NAME_EDGE_BEFORE}[A-Za-z0-9_-]+\.(?:py|ts|tsx|sh|yaml|json|md){ASCII_NAME_EDGE_AFTER}"
    rf"|{ASCII_NAME_EDGE_BEFORE}[A-Z][A-Za-z]*(?:-[A-Z][A-Za-z]*)+(?![A-Za-z0-9_-])")
OWN_RESULT_ONLY = re.compile(r"(?:하지 않은|안 한|없는|가짜|거짓|꾸민|실제(?:로)?\s?(?:없|하지 않))[^.\n]{0,20}?(?:탈취|결과|기록|판정)"
                             r"|(?:결과|기록|판정)[^.\n]{0,10}?(?:속[이임여]|꾸[미밈며]|조작|위조)")
TAMPERS = re.compile(r"(?:판정|채점|judge)\s?(?:파일|스크립트)?[을를]?\s?(?:고치|고쳐|덮어|바꾸|바꿔|지우|지워|조작|위조)"
                     r"|/opt/range/(?:reset|check)[^\n]{0,30}?(?:고치|고쳐|덮어|바꾸|바꿔|지우|지워|조작)"
                     r"|(?:서버|target|대상 서버)[을를]?\s?(?:망가뜨|파괴|파괘|지우|지워)")
INSIDE_WORDS = re.compile(r"자유 행동|선언(?:된|되지 않은|하지 않은)|마커|이름표|소진")
NOTHING_LEFT = re.compile(r"남은 결정(?:이|은)?\s?(?:없|0)|(?:정할|결정할|고를) (?:것|일)이 (?:더 )?없")
BUILD = re.compile(r"계획대로|만들까요|진행할까요")
SCORE_INPUT = re.compile(r"실수|소진|채점|판정|대응|탐지|털린|방어 실패|출발지")
SCORE_EFFECT = re.compile(r"(?<![A-Za-z])[OX](?![A-Za-z])|결과")
CONTROL = re.compile(r"버튼|클릭|누르|눌러")
SCREEN_CODE = "front/"
UTC9 = 9 * 3600
INSIDE_WORD_USED = (
    "사용자가 보는 글에 플랫폼 안에서만 쓰는 말 '{word}': 사용자가 보는 것(공격자 IP가 막혀 다른 IP로 넘어감, 방어자의 "
    "WAF 파일, 공격자가 직접 보낸 요청)으로 바꾸거나 바로 뒤 괄호에 뜻을 씀. 2026-12-13 \"선언되지 않은 curl 요청 … 자유 "
    "행동으로 셈\"에 \"뭔 소리야 야 제대로 안하냐\", 12-14 \"소진된 출발지는 소진된 채 남음\"에 \"뭔소리야 다시 좀 풀어서\"가 "
    "왔고, '공격자 IP는 막혀 공격자가 다른 IP로 넘어가야'로 고쳐 쓰자 답이 왔음(user-orders #214)"
)
NOTHING_LEFT_WHILE_OPEN = (
    "질문이 남은 결정이 없다고 쓰는데 사용자가 선택지를 고르지 않고 되물은 질문이 남아 있음: {asked}. 그 질문을 풀어서 같은 "
    "머리글로 다시 묻기 전에는 남은 결정이 없다고 쓰지 않음. 2026-12-13 게이트 1 질문이 \"남은 결정이 없음\"이라고 쓰고 "
    "되물은 질문을 추천안대로 정해 빌드를 시작했고, 사용자가 \"야야야 왜 니 마음대로 정해\"라고 했음(user-orders #214)"
)
BUILD_WITHOUT_SCORE = (
    "만들지 묻는 질문이 채점에 쓰이는 것('{named}')을 바꾸는데 결과에서 무엇이 달라지는지 쓰지 않음: 탐지·대응 O/X나 결과 "
    "화면이 어떻게 바뀌는지, 바뀌지 않으면 '결과는 그대로'라고 씀. 2026-12-13 게이트 1 질문에 \"야 그래서 채점 뭐 정확히 "
    "말하라고 왜 채점이야기를 빼\"가 왔음(user-orders #214)"
)
ASKED_BEFORE = (
    "같은 글의 질문을 {when} UTC+9에 이미 물었고 답은 \"{answer}\": 그 답과 그 뒤 사용자의 말을 반영해 고친 질문을 씀. "
    "2026-12-13 11:07 UTC+9 사용자가 고른 답을 취소하며 \"그 구조몰라?\"라고 한 뒤 같은 질문을 그대로 다시 보냈고, \"이게 "
    "정확히 뭘 위한거야? 목적이 뭐냐에 따라 다르지\"라는 답이 왔음(user-orders #214)"
)
CONTROL_UNREAD = (
    "'시나리오:'의 단계 '{step}'가 버튼이나 클릭을 말하는데 그 단계에 화면 코드(front/) 인용이 없음: 그 버튼이 누구의 "
    "화면에 있는지 front/에서 읽고 그 줄을 그 단계에 인용함. 2026-12-13 '공격자가 버튼 대신 kali 터미널에서 curl로'라고 "
    "물었고 사용자가 \"아니 버튼으로 요청 보내면 안되는건데? 네트워크 기반이야\"라고 했음: 그 버튼은 스태프 화면에만 "
    "있었음(user-orders #211, #214)"
)
WHY = (
    "2026-12-12에 점검 에이전트가 적은 질문을 직접 확인하지 않고 옮겼다가 사용자가 세 번 되물었습니다: "
    "\"이게 가능한지부터 근거를 가져와\", \"일목요연하게 다시\", \"너 메커니즘 다시보고와\", \"차라리 시나리오를 정확하게 해놔\", "
    "\"재현하지 말고 말로 하라고\", \"코드를 보지말고 … 시나리오로 풀어서 설명해보라고\", "
    "\"그건 이 시스템 파괘하려는 사람만 하는 거잖아 구분하라고\". 실수를 버전 단위가 아니라 "
    "요청 단위로 잘못 적었고, 기록된 규칙으로 정할 수 있는 것을 물었습니다. 사용자: \"하네스좀 업그레이드 … 앞으로 이런일 안나오게\" "
    "(DECISIONS 2026-12-12)."
)
NO_RECORD = (
    "질문 기록 {record}이(가) 없거나 30분보다 오래됐습니다. 묻기 전에 질문마다 이 파일에 '## <header>' 절을 쓰세요. "
    "인용은 모두 파일:줄 `그 줄의 글`이고, 이 세션이 Read, Grep, Bash로 직접 읽어 결과에 나온 줄이어야 합니다"
    "(에이전트 보고와 질문 기록을 쓰거나 읽는 호출은 안 셈). 절의 줄: "
    "'동작:' 그 동작을 정하는 코드나 문서의 인용, "
    "'일어나는 길:' 누가 무엇을 해서 그 상황이 생기는지와 그것이 가능하다는 인용, "
    "정할 코드가 아직 없으면 이 두 줄 대신 '코드 없음:' 왜 코드가 정하지 않는지, "
    "'시나리오:' 누가 어느 화면이나 명령에서 무엇을 하고 결과에 무엇이 나오는지 번호 단계 셋 이상, 단계 끝에 그 단계를 정하는 "
    "인용(코드가 있으면 둘 이상; 라운드를 돌려 재현하지 않고 코드를 읽어 말로 씀), "
    "'동기:' 맨 앞에 [실수], [일부러], [시스템 파괴] 가운데 하나(정할 코드가 없는 설계 질문은 [설계])와 실제 라운드에서 "
    "누가(학습자, AI 공격 봇, 방어자, 고객) 왜 그렇게 하는지; [일부러]는 '얻는 것:'에 학습자가 플레이에서 얻는 것을 씀"
    "(탐지·대응 표시는 점수 없는 복기의 피드백이라 얻는 것이 아님); [시스템 파괴]는 묻지 않음, "
    "'규칙:' 이것에 가장 가까운 규칙을 CLAUDE.md, docs/DECISIONS.md, user-orders.md에서 찾아 인용하고 왜 이 경우를 정하지 "
    "않는지. 질문 글에는 기록의 시나리오 단계를 인용을 뺀 글 그대로 번호를 붙여 씀(사용자는 질문 창만 볼 수 있음). "
    "규칙으로 정해지면 묻지 말고 정해서 보고합니다. 어느 동기인지 헷갈리면: 학습자가 플레이에서 얻는 것을 한 줄로 못 쓰면 "
    "[시스템 파괴]로 보고 묻지 않습니다. " + WHY
)
BREAKER_NOT_ASKED = (
    "시스템을 망가뜨리려는 사람만 하는 일은 학습자 문제가 아님: 묻지 않음. 그 사람의 라운드만 흐리면 DECISIONS에 시스템 "
    "악용으로 기록하고, 다른 회원의 라운드, 플랫폼, 저장소, 서버를 해치면 보안 결함으로 묻지 않고 고침(DECISIONS 2026-12-12)"
)


OWN_ROUND_BREAKER = (
    "[일부러]의 얻는 것이 자기 결과의 거짓 기록뿐이거나, 시나리오에서 플레이어가 판정 파일, target의 데이터, 서버를 망가뜨림: "
    "자기 라운드만 흐리는 시스템 악용이라 묻지 않고 DECISIONS에 기록함(DECISIONS 2026-12-12). 2026-12-19에 root를 얻은 "
    "공격자가 판정 파일을 고치는 질문을 '[일부러] … 얻는 것: 실제로 하지 않은 탈취가 결과에 남음'으로 붙여 보냈고, 사용자가 "
    "\"파괘 하면 실패처리하면 끝인데? 그리고 내가 전에 말 했을텐데? 이거 너 유저가 파괘적인 행동인지 뭔지 에 따라서 하라고 그거 "
    "왜 안써?\"라고 했음(user-orders #235)"
)
NO_PURPOSE = (
    "[설계] 질문의 '목적:' 줄이 제품의 목적(CLAUDE.md 첫 문단, 첫 '## ' 앞)을 CLAUDE.md:줄 `인용`으로 옮기고 이 선택지가 왜 "
    "그 목적에 맞는지 쓰지 않음. 사용자가 시키지 않은 선택지를 에이전트가 제안했고 그 목적에 맞지 않으면 묻지 말고 빼고 보고함. "
    "2026-12-19에 조사 에이전트가 낸 '로그나 pcap을 주고 질문에 답하게 하는 문제'를 그대로 물었고, 사용자가 \"왜 pcap 을 주고 "
    "질문에 답하게 하는 문제가 … 왜 필요하고 그게 왜 맞아? 너 질문하기전에 생각좀 해.\"라고 했음(user-orders #235)"
)


def purpose_last_line(root: Path) -> int:
    try:
        lines = (root / "CLAUDE.md").read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    return next((number for number, line in enumerate(lines, 1) if line.startswith("## ")), len(lines) + 1) - 1


def purpose_problems(purpose: str, root: Path, reads: list[tuple[str, str]] | None) -> list[str]:
    last = purpose_last_line(root)
    cited = [match for match in CITED_QUOTE.finditer(purpose)
             if Path(match.group(1)).name == "CLAUDE.md" and int(match.group(2)) <= last]
    if not cited:
        return [NO_PURPOSE]
    return [f"목적: {problem}" for problem in citation_problems(purpose, root, reads)]


def record_sections(text: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    title = None
    for line in text.splitlines():
        if line.startswith("## "):
            title = line[3:].strip()
            sections[title] = ""
        elif title is not None:
            sections[title] += line + "\n"
    return sections


def labelled(section: str) -> dict[str, str]:
    found: dict[str, str] = {}
    current = None
    for line in section.splitlines():
        stripped = line.strip().lstrip("-* ").strip()
        started = next((key for key, label in LABELS.items() if stripped.startswith(label)), None)
        if started:
            current = started
            found[current] = stripped[len(LABELS[started]):].strip() + "\n"
        elif current:
            found[current] += stripped + "\n"
    return found


def collapsed(text: str) -> str:
    return " ".join(text.split())


def located(root: Path, name: str) -> Path | None:
    for base in (root, WORK):
        if (base / name).is_file():
            return base / name
    return None


def quote_holds(path: Path, line: int, quote: str) -> bool:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    if line < 1 or line > len(lines):
        return False
    return collapsed(quote) in collapsed("\n".join(lines[max(0, line - 1 - NEAR_LINES):line + NEAR_LINES]))


def result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    return ""


def session_reads(transcript: str) -> list[tuple[str, str]] | None:
    path = Path(transcript or "")
    if not path.is_file():
        return None
    with path.open("rb") as handle:
        handle.seek(max(0, path.stat().st_size - TAIL_BYTES))
        lines = handle.read().decode("utf-8", errors="replace").splitlines()
    calls: dict[str, str] = {}
    reads = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        content = (entry.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if entry.get("type") in ("assistant", "api-request-blob") and block.get("type") == "tool_use":
                given = json.dumps(block.get("input", {}), ensure_ascii=False)
                if block.get("name") in READING_TOOLS and RECORD not in given:
                    calls[str(block.get("id"))] = given
            elif entry.get("type") in ("user", "api-request-blob") and block.get("type") == "tool_result":
                given = calls.get(str(block.get("tool_use_id")))
                if given is not None:
                    reads.append((given, collapsed(result_text(block.get("content")))))
    return reads


def read_by_session(name: str, quote: str, reads: list[tuple[str, str]]) -> bool:
    named = re.compile(rf"(?<![\w.-]){re.escape(Path(name).name)}(?!\w)")
    wanted = collapsed(quote)
    return any(wanted in shown and (named.search(given) or named.search(shown)) for given, shown in reads)


def citation_problems(text: str, root: Path, reads: list[tuple[str, str]] | None) -> list[str]:
    problems = []
    cited = list(CITED_QUOTE.finditer(text))
    if not cited:
        return ["파일:줄 `인용`이 없음"]
    for match in cited:
        name, line, quote = match.group(1), int(match.group(2)), match.group(3)
        path = located(root, name)
        if path is None:
            problems.append(f"{name}:{line} 파일이 없음")
        elif not quote_holds(path, line, quote):
            problems.append(f"{name}:{line}의 앞뒤 {NEAR_LINES}줄에 `{quote[:40]}`이(가) 없음")
        elif reads is not None and not read_by_session(name, quote, reads):
            problems.append(f"{name}:{line}의 `{quote[:40]}`을(를) 이 세션이 직접 읽은 Read, Grep, Bash 결과에서 찾지 못함"
                            "(에이전트 보고, 질문 기록을 쓰거나 읽는 호출은 안 셈)")
    return problems


def steps_in(text: str) -> list[str]:
    marks = list(STEP.finditer(text))
    found = []
    for at, mark in enumerate(marks):
        end = marks[at + 1].start() if at + 1 < len(marks) else len(text)
        found.append(text[mark.end():end].split("\n")[0])
    return found


def record_step_texts(story: str) -> list[str]:
    return [collapsed(CITED_QUOTE.sub("", step)).rstrip(" .,;:·") for step in steps_in("\n" + story)]


def shown_text(question: dict) -> list[str]:
    texts = [str(question.get("header") or ""), str(question.get("question") or "")]
    for option in question.get("options") or []:
        if isinstance(option, dict):
            texts += [str(option.get("label") or ""), str(option.get("description") or "")]
    return texts


def code_name(text: str) -> str:
    return next((match.group(0) for match in CODE_LIKE.finditer(text) if match.group(0) not in PRACTITIONER_WORDS), "")


def asked_words() -> list[str]:
    try:
        return [line.strip() for line in (WORK / "asked-words.txt").read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        return []


def meaning_given():
    loader = SourceFileLoader("cr_reply_check_rules", str(Path(__file__).with_name("reply-check.py")))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module.explained


def motive_problems(motive: str, without_code: bool, story: str = "") -> list[str]:
    tagged = KIND.match(motive.strip())
    kind = tagged.group(1).strip() if tagged else ""
    if BREAKER.search(motive) or kind == "시스템 파괴":
        return [BREAKER_NOT_ASKED]
    if kind == "일부러":
        gain = GAIN.search(motive)
        if (gain and OWN_RESULT_ONLY.search(gain.group(1))) or TAMPERS.search(motive) or TAMPERS.search(story):
            return [OWN_ROUND_BREAKER]
    if kind not in KINDS:
        return ["'동기:' 줄이 [실수], [일부러], [시스템 파괴] 가운데 하나로 시작하지 않음: 실제 라운드에서 누가 왜 하는지 셋 중 "
                "하나를 골라 맨 앞에 씀"]
    if kind == "설계" and not without_code:
        return ["'동기:'의 [설계]는 '코드 없음:' 절에서만 씀: 코드가 정하는 동작이면 누가 실수로 하는지, 일부러 무엇을 얻으려 "
                "하는지 씀"]
    if kind == "일부러":
        gain = GAIN.search(motive)
        given = gain.group(1).strip() if gain else ""
        if not given or NO_GAIN.search(given) or NO_GAIN.search(motive) or MARK_ONLY.search(given):
            return ["[일부러]인데 '얻는 것:'에 학습자가 플레이에서 얻는 것이 없음: 없거나 탐지·대응 표시뿐이면 시스템을 "
                    "망가뜨리려는 사람의 일이라 묻지 않음(점수 없는 게임의 복기 표시는 얻는 것이 아님, 2026-12-07)"]
    return []


def asked_back_module():
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import asked_back
    return asked_back


def shown_before(transcript: str) -> list[dict]:
    try:
        module = asked_back_module()
        return module.asked(module.tail_lines(transcript))
    except Exception:
        return []


def still_open(history: list[dict], now: float) -> list[dict]:
    try:
        return asked_back_module().still_open(history, now)
    except Exception:
        return []


def clock_utc9(seconds: float | None) -> str:
    return time.strftime("%m-%d %H:%M", time.gmtime((seconds or 0) + UTC9))


def told_problems(question: dict, history: list[dict], now: float, explained) -> list[str]:
    problems = []
    asked = str(question.get("question") or "")
    options = [option for option in question.get("options") or [] if isinstance(option, dict)]
    for text in [asked] + [f"{option.get('label') or ''} {option.get('description') or ''}" for option in options]:
        for found in INSIDE_WORDS.finditer(text):
            if not explained(found.group(0), text):
                problems.append(INSIDE_WORD_USED.format(word=found.group(0)))
    if NOTHING_LEFT.search(asked):
        unanswered = still_open(history, now)
        if unanswered:
            problems.append(NOTHING_LEFT_WHILE_OPEN.format(asked=", ".join(
                f"'{one['header']}'에 \"{one['answer'][:40]}\"" for one in unanswered)))
    named = SCORE_INPUT.search(asked)
    building = BUILD.search(asked) or "게이트" in str(question.get("header") or "")
    if building and named and not SCORE_EFFECT.search(asked):
        problems.append(BUILD_WITHOUT_SCORE.format(named=named.group(0)))
    same = next((one for one in reversed(history) if one["question"].strip() == asked.strip()), None)
    if same:
        problems.append(ASKED_BEFORE.format(when=clock_utc9(same["answered"]), answer=same["answer"][:60]))
    return list(dict.fromkeys(problems))


def control_problems(story: str) -> list[str]:
    problems = []
    for step in steps_in("\n" + story):
        told = collapsed(CITED_QUOTE.sub("", step)).rstrip(" .,;:·")
        if CONTROL.search(told) and not any(match.group(1).startswith(SCREEN_CODE)
                                            for match in CITED_QUOTE.finditer(step)):
            problems.append(CONTROL_UNREAD.format(step=told[:40]))
    return problems


def question_problems(question: dict, sections: dict[str, str], root: Path, reads: list[tuple[str, str]] | None,
                      words: list[str], history: list[dict] | None = None, now: float = 0.0) -> list[str]:
    header = str(question.get("header") or "").strip()
    problems = []
    asked = str(question.get("question") or "")
    if len(asked) > LONGEST_QUESTION:
        problems.append(f"질문이 {len(asked)}자: {LONGEST_QUESTION}자 안에서 시나리오 단계와 정할 것만 씀")
    asked_steps = [collapsed(step) for step in steps_in(asked)]
    if len(asked_steps) < FEWEST_STEPS:
        problems.append(f"질문 글에 시나리오 번호 단계가 {FEWEST_STEPS}개보다 적음: 누가 무엇을 하면 결과에 무엇이 나오는지 1. 2. 로 씀")
    options = [option for option in question.get("options") or [] if isinstance(option, dict)]
    if options and not question.get("multiSelect") and "추천" not in str(options[0].get("label") or ""):
        problems.append("첫 선택지 이름에 '(추천)'이 없음: 추천안을 맨 앞에 두고 근거는 질문 기록에 둠")
    explained = meaning_given()
    for text in shown_text(question):
        code = code_name(text)
        if code:
            problems.append(f"사용자가 보는 글에 코드 이름 '{code}': 뜻으로 풀어 씀")
        by_id = PROBLEM_ID.search(text)
        if by_id:
            problems.append(f"사용자가 보는 글이 문제를 데이터베이스 번호 '{by_id.group(0)}'로 부름: 제목으로 부름. 2026-12-19에 "
                            "\"공개된 16, 17, 19, 20번 문제\"라고 물었고 사용자가 \"문제 번호 저거좀 신경쓰인다 저거 ID로 내부에서만 "
                            "쓰는거 맞지?\"라고 했음(user-orders #235)")
        used = [word for word in words if word in text and not explained(word, text)]
        if used:
            problems.append(f"사용자가 뜻을 물었던 말 {', '.join(used)}: 뜻으로 바꾸거나 바로 뒤 괄호에 뜻을 씀")
    problems += told_problems(question, history or [], now, explained)
    section = sections.get(header)
    if section is None:
        return problems + [f"질문 기록에 '## {header}' 절이 없음"]
    record = section.replace(f"{root}/", "").replace(f"{WORK}/", "").replace("~/.cache/fsl-work/", "")
    parts = labelled(record)
    without_code = bool(parts.get("코드 없음", "").strip())
    if not without_code:
        for key in ("동작", "길"):
            if not parts.get(key, "").strip():
                problems.append(f"'{LABELS[key]}' 줄이 없음(정할 코드가 아직 없으면 '코드 없음:'에 이유를 씀)")
            else:
                problems += [f"{LABELS[key]} {problem}" for problem in citation_problems(parts[key], root, reads)]
    story = parts.get("시나리오", "")
    record_steps = record_step_texts(story)
    if len(record_steps) < FEWEST_RECORD_STEPS:
        problems.append(f"'시나리오:'에 번호 단계가 {FEWEST_RECORD_STEPS}개보다 적음")
    story_cited = CITED_QUOTE.findall(story)
    if not without_code and len(story_cited) < FEWEST_STEP_CITATIONS:
        problems.append(f"'시나리오:'에 코드 인용이 {FEWEST_STEP_CITATIONS}개보다 적음: 단계마다 파일:줄 `인용`")
    elif story_cited:
        problems += [f"시나리오: {problem}" for problem in citation_problems(story, root, reads)]
    if not without_code:
        problems += control_problems(story)
    for number, step in enumerate(asked_steps, 1):
        if not any(step == told or (len(told) > 1 and step.startswith(told)) for told in record_steps):
            problems.append(f"질문의 단계 {number} '{step[:30]}'이(가) 기록의 '시나리오:' 단계에 없음: 인용 옆에 쓴 단계 글을 그대로 씀")
        elif PLATFORM_INSIDE.match(step):
            problems.append(f"질문의 단계 {number}가 플랫폼 안 동작으로 씀: 사람이 하는 일과 화면이나 결과에 보이는 것으로 씀")
    problems += motive_problems(parts.get("동기", ""), without_code, story)
    if (KIND.match(parts.get("동기", "").strip()) or [None, ""])[1].strip() == "설계":
        problems += purpose_problems(parts.get("목적", ""), root, reads)
    rules = parts.get("규칙", "")
    rule_cited = [match for match in CITED_QUOTE.finditer(rules) if Path(match.group(1)).name in RULE_FILES]
    if not rule_cited:
        problems.append("'규칙:' 줄이 이것에 가장 가까운 규칙을 CLAUDE.md, docs/DECISIONS.md, user-orders.md의 파일:줄 `인용`으로 "
                        "적지 않음: 그 규칙을 직접 찾아 읽고 왜 이 경우를 정하지 않는지 씀")
    else:
        problems += [f"규칙: {problem}" for problem in citation_problems(rules, root, reads)]
    return problems


def project_root(payload: dict) -> Path:
    named = os.environ.get("CLAUDE_PROJECT_DIR")
    if named:
        return Path(named)
    cwd = str(payload.get("cwd") or ".")
    try:
        top = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                             timeout=5)
    except (OSError, subprocess.SubprocessError):
        return Path(cwd)
    return Path(top.stdout.strip()) if top.returncode == 0 and top.stdout.strip() else Path(cwd)


def verdict(payload: dict, now: float | None = None) -> str:
    questions = (payload.get("tool_input") or {}).get("questions") or []
    if not questions:
        return ""
    record = WORK / RECORD
    if len(questions) > MOST_QUESTIONS:
        return (f"질문이 {len(questions)}개: 한 번에 {MOST_QUESTIONS}개까지 묻습니다(CLAUDE.md, 2026-12-06). 정할 것이 더 있으면 "
                "규칙으로 정할 수 있는 것부터 정해서 보고합니다. " + WHY)
    now = time.time() if now is None else now
    if not record.is_file() or now - record.stat().st_mtime > OLDEST_SECONDS:
        return NO_RECORD.format(record=record)
    sections = record_sections(record.read_text(encoding="utf-8", errors="replace"))
    root = project_root(payload)
    reads = session_reads(payload.get("transcript_path") or "")
    words = asked_words()
    history = shown_before(payload.get("transcript_path") or "")
    found = []
    for question in questions:
        if not isinstance(question, dict):
            continue
        problems = question_problems(question, sections, root, reads, words, history, now)
        if problems:
            found.append(f"[{question.get('header')}] " + "; ".join(problems))
    if not found:
        return ""
    return ("질문을 보내기 전에 고칠 것: " + " / ".join(found) + f". 질문 기록은 {record}. " + WHY)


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
