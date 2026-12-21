#!/usr/bin/env python3

import base64
import binascii
import colorsys
import functools
import gzip
import html
import io
import json
import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import wording_rules

TAG = re.compile(r"<[^>]+>")
PAGE = (".html", ".htm")
SHEET = (".css",)
OFF_RULES = (
    "발행하려는 페이지 {name}의 색이 레퍼런스 팔레트 규칙에 걸립니다.\n{found}\n"
    "색은 공개된 레퍼런스(디자인 시스템이나 색각 이상 안전 팔레트)의 값을 ~/.cache/fsl-work/palettes/<slug>.json"
    "(source URL, 원문 quote, colors)에 두고, <head>에 <meta name=\"palette\" content=\"<slug>\">로 선언한 뒤 그 팔레트의 "
    "색만 씁니다. 사용자 12-15: \"너의 색감은 슬롭이니까 따로 뭐 레퍼런스를 가져다가 하라고\". 지금 있는 팔레트: {have}."
)
NAMED_TABLE = (
    "aliceblue f0f8ff antiquewhite faebd7 aqua 00ffff aquamarine 7fffd4 azure f0ffff beige f5f5dc bisque ffe4c4 "
    "black 000000 blanchedalmond ffebcd blue 0000ff blueviolet 8a2be2 brown a52a2a burlywood deb887 cadetblue 5f9ea0 "
    "chartreuse 7fff00 chocolate d2691e coral ff7f50 cornflowerblue 6495ed cornsilk fff8dc crimson dc143c cyan 00ffff "
    "darkblue 00008b darkcyan 008b8b darkgoldenrod b8860b darkgray a9a9a9 darkgreen 006400 darkgrey a9a9a9 "
    "darkkhaki bdb76b darkmagenta 8b008b darkolivegreen 556b2f darkorange ff8c00 darkorchid 9932cc darkred 8b0000 "
    "darksalmon e9967a darkseagreen 8fbc8f darkslateblue 483d8b darkslategray 2f4f4f darkslategrey 2f4f4f "
    "darkturquoise 00ced1 darkviolet 9400d3 deeppink ff1493 deepskyblue 00bfff dimgray 696969 dimgrey 696969 "
    "dodgerblue 1e90ff firebrick b22222 floralwhite fffaf0 forestgreen 228b22 fuchsia ff00ff gainsboro dcdcdc "
    "ghostwhite f8f8ff gold ffd700 goldenrod daa520 gray 808080 green 008000 greenyellow adff2f grey 808080 "
    "honeydew f0fff0 hotpink ff69b4 indianred cd5c5c indigo 4b0082 ivory fffff0 khaki f0e68c lavender e6e6fa "
    "lavenderblush fff0f5 lawngreen 7cfc00 lemonchiffon fffacd lightblue add8e6 lightcoral f08080 lightcyan e0ffff "
    "lightgoldenrodyellow fafad2 lightgray d3d3d3 lightgreen 90ee90 lightgrey d3d3d3 lightpink ffb6c1 "
    "lightsalmon ffa07a lightseagreen 20b2aa lightskyblue 87cefa lightslategray 778899 lightslategrey 778899 "
    "lightsteelblue b0c4de lightyellow ffffe0 lime 00ff00 limegreen 32cd32 linen faf0e6 magenta ff00ff maroon 800000 "
    "mediumaquamarine 66cdaa mediumblue 0000cd mediumorchid ba55d3 mediumpurple 9370db mediumseagreen 3cb371 "
    "mediumslateblue 7b68ee mediumspringgreen 00fa9a mediumturquoise 48d1cc mediumvioletred c71585 "
    "midnightblue 191970 mintcream f5fffa mistyrose ffe4e1 moccasin ffe4b5 navajowhite ffdead navy 000080 "
    "oldlace fdf5e6 olive 808000 olivedrab 6b8e23 orange ffa500 orangered ff4500 orchid da70d6 palegoldenrod eee8aa "
    "palegreen 98fb98 paleturquoise afeeee palevioletred db7093 papayawhip ffefd5 peachpuff ffdab9 peru cd853f "
    "pink ffc0cb plum dda0dd powderblue b0e0e6 purple 800080 rebeccapurple 663399 red ff0000 rosybrown bc8f8f "
    "royalblue 4169e1 saddlebrown 8b4513 salmon fa8072 sandybrown f4a460 seagreen 2e8b57 seashell fff5ee "
    "sienna a0522d silver c0c0c0 skyblue 87ceeb slateblue 6a5acd slategray 708090 slategrey 708090 snow fffafa "
    "springgreen 00ff7f steelblue 4682b4 tan d2b48c teal 008080 thistle d8bfd8 tomato ff6347 turquoise 40e0d0 "
    "violet ee82ee wheat f5deb3 white ffffff whitesmoke f5f5f5 yellow ffff00 yellowgreen 9acd32"
)
NAMED = {name: tuple(int(code[i:i + 2], 16) for i in (0, 2, 4))
         for name, code in zip(NAMED_TABLE.split()[::2], NAMED_TABLE.split()[1::2])}
HEX = re.compile(r"(?<![\w&])#([0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\w-])")
FUNCTION = re.compile(r"\b(rgba?|hsla?)\(\s*([^()]*)\)", re.I)
WORD = re.compile(r"(?<![\w#-])([a-zA-Z]+)(?![\w(-])")
QUOTED_OR_URL = re.compile(r"url\([^)]*\)|\"[^\"]*\"|'[^']*'")
SCRIPT = re.compile(r"<script\b[^>]*>([\s\S]*?)</script>", re.I)
STYLE = re.compile(r"<style\b[^>]*>([\s\S]*?)</style>", re.I)
COMMENT = re.compile(r"<!--[\s\S]*?-->")
MARKUP_TAG = re.compile(r"<([a-zA-Z][\w:-]*)((?:\"[^\"]*\"|'[^']*'|[^>\"'])*)>")
ATTRIBUTE = re.compile(r"([\w:-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'>]+))")
STRING = re.compile(r"(\"|'|`)((?:\\.|(?!\1)[^\\])*)\1")
SVG_COLOUR_ATTRIBUTES = {"fill", "stroke", "stop-color", "flood-color", "lighting-color", "color"}
COLOUR_PROPERTIES = {"color", "fill", "stroke", "stop-color", "flood-color", "lighting-color", "box-shadow",
                     "text-shadow", "caret-color", "accent-color", "filter", "scrollbar-color",
                     "-webkit-text-fill-color", "-webkit-text-stroke", "-webkit-text-stroke-color",
                     "text-emphasis-color"}
COLOUR_PREFIXES = ("--", "background", "border", "outline", "text-decoration", "column-rule")
SHOWN = 8


def pages(tool_input: dict) -> tuple[list[tuple[str, str]], list[str]]:
    found, sheets = [], []
    if isinstance(tool_input.get("content"), str):
        found.append(("index.html", tool_input["content"]))
    for given in tool_input.get("files") or []:
        if not isinstance(given, dict):
            continue
        served = str(given.get("as") or "").lower()
        path = Path(str(given.get("path") or ""))
        if not served.endswith(PAGE + SHEET) or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if served.endswith(SHEET):
            sheets.append(text)
        else:
            found.append((str(given.get("as")), text))
    return found, sheets


def palettes_dir() -> Path:
    return Path(os.environ.get("CR_WORK_DIR") or Path.home() / ".cache/fsl-work") / "palettes"


def channel(text: str, scale: float) -> float:
    text = text.strip().lower()
    if text == "none":
        return 0.0
    if text.endswith("%"):
        return float(text[:-1]) * scale / 100
    return float(text)


def hue(text: str) -> float:
    text = text.strip().lower()
    for unit, factor in (("deg", 1.0), ("grad", 0.9), ("rad", 57.29577951308232), ("turn", 360.0)):
        if text.endswith(unit):
            return float(text[: -len(unit)]) * factor
    return 0.0 if text == "none" else float(text)


def from_function(name: str, arguments: str):
    parts = [part for part in re.split(r"[\s,/]+", arguments.strip()) if part]
    if len(parts) not in (3, 4) or any(part.lower() == "from" for part in parts):
        return None
    try:
        alpha = min(max(channel(parts[3], 1.0), 0.0), 1.0) if len(parts) == 4 else 1.0
        if name.lower().startswith("rgb"):
            rgb = tuple(round(min(max(channel(part, 255.0), 0.0), 255.0)) for part in parts[:3])
        else:
            lightness = min(max(channel(parts[2], 1.0) / (1 if parts[2].endswith("%") else 100), 0.0), 1.0)
            saturation = min(max(channel(parts[1], 1.0) / (1 if parts[1].endswith("%") else 100), 0.0), 1.0)
            rgb = tuple(round(value * 255) for value in
                        colorsys.hls_to_rgb((hue(parts[0]) % 360) / 360, lightness, saturation))
    except ValueError:
        return None
    return rgb, alpha


def from_hex(code: str):
    if len(code) in (3, 4):
        code = "".join(letter * 2 for letter in code)
    rgb = tuple(int(code[i:i + 2], 16) for i in (0, 2, 4))
    return rgb, (int(code[6:8], 16) / 255 if len(code) == 8 else 1.0)


def colours_in(value: str, named: bool = True) -> list[tuple[str, tuple, float, bool]]:
    cleaned = QUOTED_OR_URL.sub(" ", value)
    found = []
    for match in HEX.finditer(cleaned):
        rgb, alpha = from_hex(match.group(1))
        found.append((match.start(), match.group(0).lower(), rgb, alpha, True))
    for match in FUNCTION.finditer(cleaned):
        read = from_function(match.group(1), match.group(2))
        if read:
            found.append((match.start(), match.group(0), read[0], read[1], False))
    if named:
        for match in WORD.finditer(cleaned):
            word = match.group(1).lower()
            if word in NAMED:
                found.append((match.start(), word, NAMED[word], 1.0, True))
    return [(text, rgb, alpha, exact) for _, text, rgb, alpha, exact in sorted(found)]


def declarations(text: str) -> list[tuple[str, str]]:
    found = []
    for part in text.split(";"):
        name, colon, value = part.partition(":")
        if colon and re.fullmatch(r"\s*-{0,2}[a-zA-Z][\w-]*\s*", name):
            found.append((name.strip().lower(), value.strip()))
    return found


def css_rules(css: str) -> list[tuple[str, list[tuple[str, str]]]]:
    css = re.sub(r"/\*[\s\S]*?\*/", " ", css)
    return [(match.group(1).strip(), declarations(match.group(2)))
            for match in re.finditer(r"([^{}]*)\{([^{}]*)\}", css)]


def carries_colour(prop: str) -> bool:
    return prop in COLOUR_PROPERTIES or prop.startswith(COLOUR_PREFIXES)


class Page:
    def __init__(self, page: str, sheets: list[str]):
        self.page = page
        self.scripts = SCRIPT.findall(page)
        styles = STYLE.findall(page) + sheets
        markup = COMMENT.sub(" ", SCRIPT.sub(" ", STYLE.sub(" ", page)))
        self.rules = [rule for css in styles for rule in css_rules(css)]
        self.tags = []
        for match in MARKUP_TAG.finditer(markup):
            attributes = {}
            for name, double, single, bare in ATTRIBUTE.findall(match.group(2)):
                attributes[name.lower()] = html.unescape(double or single or bare)
            self.tags.append((match.group(1).lower(), attributes))
        for tag, attributes in self.tags:
            if "style" in attributes:
                self.rules.append((tag, declarations(attributes["style"])))
            colour_attributes = [(name, value) for name, value in attributes.items() if name in SVG_COLOUR_ATTRIBUTES]
            if colour_attributes:
                self.rules.append((tag, colour_attributes))
        self.script_strings = [match.group(2) for script in self.scripts for match in STRING.finditer(script)]

    def palettes_named(self) -> list[str]:
        named = []
        for tag, attributes in self.tags:
            if tag == "meta" and attributes.get("name", "").lower() == "palette":
                named.extend(attributes.get("content", "").split())
        return named

    @functools.cached_property
    def literals(self) -> list[tuple[str, tuple, float, bool]]:
        found = []
        for _, rule in self.rules:
            for prop, value in rule:
                found.extend(colours_in(value, named=carries_colour(prop)))
        for text in self.script_strings:
            found.extend(colours_in(text, named=False))
            for prop, value in declarations(text):
                if carries_colour(prop):
                    found.extend(colour for colour in colours_in(value) if colour[0] in NAMED)
        return found


def load_palettes(slugs: list[str]) -> tuple[list[tuple[str, str, tuple]], list[str]]:
    colours, problems = [], []
    for slug in slugs:
        path = palettes_dir() / f"{slug}.json"
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug) or not path.is_file():
            problems.append(f"{slug} (파일 {path} 없음)")
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            problems.append(f"{slug} (JSON이 아님)")
            continue
        sources = [data.get("source")] + list(data.get("sources") or [])
        given = data.get("colors") if isinstance(data.get("colors"), dict) else {}
        missing = [field for field, present in (
            ("source URL", any(isinstance(url, str) and url.startswith(("http://", "https://")) for url in sources)),
            ("quote", isinstance(data.get("quote"), str) and data["quote"].strip()),
            ("colors", bool(given))) if not present]
        if missing:
            problems.append(f"{slug} ({', '.join(missing)} 빠짐)")
            continue
        for key, code in given.items():
            match = HEX.fullmatch(str(code).strip())
            if match:
                colours.append((slug, str(key), from_hex(match.group(1))[0]))
    return colours, problems


def find(palette: list[tuple[str, str, tuple]], rgb: tuple, exact: bool):
    for slug, key, known in palette:
        if known == rgb or (not exact and all(abs(a - b) <= 1 for a, b in zip(known, rgb))):
            return slug, key
    return None


def shown(items) -> str:
    items = list(dict.fromkeys(items))
    more = f" 외 {len(items) - SHOWN}개" if len(items) > SHOWN else ""
    return ", ".join(items[:SHOWN]) + more


def palette_declared(slugs: list[str], broken: list[str]) -> list[str]:
    problems = []
    if not slugs:
        problems.append("C1 팔레트 선언 없음: 색을 쓰는데 <meta name=\"palette\" content=\"<slug>\">가 없습니다(P1, S15).")
    if broken:
        problems.append(f"C1 팔레트 파일 문제: {shown(broken)}. source URL, 원문 quote, colors가 있어야 합니다(P1, S15).")
    return problems


def colours_off_palette(read: Page, slugs: list[str], palette: list) -> list[str]:
    off = [text for text, rgb, alpha, exact in read.literals if not find(palette, rgb, exact)]
    if not off or not slugs:
        return []
    return [f"C2 선언한 팔레트({' '.join(slugs)})에 없는 색 {len(set(off))}개: {shown(off)} (P1, S1-S5, S15)."]


def colour_problems(read: Page) -> list[str]:
    if not read.literals:
        return []
    slugs = read.palettes_named()
    palette, broken = load_palettes(slugs)
    return palette_declared(slugs, broken) + colours_off_palette(read, slugs, palette)


def colour_verdict(payload: dict) -> str:
    found, sheets = pages(payload.get("tool_input") or {})
    for name, page in found:
        problems = colour_problems(Page(page, sheets))
        if problems:
            have = ", ".join(sorted(path.stem for path in palettes_dir().glob("*.json"))) or "없음"
            return OFF_RULES.format(name=name, found="\n".join(f"- {problem}" for problem in problems), have=have)
    return ""


UNREAD = re.compile(r"<(script|style|template|code|pre|kbd|samp)\b[\s\S]*?</\1>|<!--[\s\S]*?-->", re.I)
QUOTED_ELEMENT = re.compile(r"<(q|blockquote)\b[\s\S]*?</\1>", re.I)
LINE_BREAK = re.compile(r"</?(?:p|div|li|ul|ol|td|th|tr|table|thead|tbody|tfoot|h[1-6]|dt|dd|dl|br|hr|section|article|"
                        r"header|footer|nav|main|aside|figure|figcaption|caption|summary|details|button|label|option|"
                        r"title|text|blockquote|g|body|html|head)\b[^>]*>", re.I)
HEADING_MARK = re.compile(r"^\s*#{1,6}\s+", re.M)
WORDING = (
    "발행하려는 {name}의 글이 답장 슬롭 규칙에 걸립니다. 사용자가 읽는 페이지는 답장과 같은 말로 씁니다"
    "(.claude/skills/korean-slop/SKILL.md).\n{found}\n"
    "2026-12-19 사용자: \"내가 니 출력물이 몇천자 몇만자는 되는데 이걸 한국어도 아니고 이해가 쉬운것도 아니면 내가 뭐 어떻게 "
    "감독하냐? … 최대한 할 수 있게 해놔 제발\" (user-orders #228). 코드, 경로, 명령은 <code>나 <pre> 안에, 출처 인용은 "
    "<q>나 <blockquote> 안이나 따옴표 안에 두면 검사에서 빠집니다."
)
THING_WHY = ("이름표 {hits}: 실무 용어(삭제, 변경, 유지, 수정, 추가, 확인, 미확인, 할 일)로 씁니다. 사용자 12-05 \"누가 "
             "지운것이라는 말을 … ai한테만 들어봤어\".")
WORD_WHY = ("뜻 없이 쓴 말 {hits}: 사용자가 뜻을 물었던 말입니다(~/.cache/fsl-work/asked-words.txt). 같은 페이지에서 뜻으로 "
            "바꿔 쓰거나 바로 뒤에 풀이를 붙입니다(DECISIONS 2026-11-28 5번).")
JOIN_WHY = ("줄임말 이음 {hits}: 가운뎃점으로 이은 말과 '-하되' 이음은 풀어서 씁니다(korean-slop \"가운뎃점 줄임말 금지: "
            "탐지·차단하되, 정리·원복\", 사용자 12-19 \"탐지하고 차단하되 정상 사용자는 막지 마세요. 이 표현이 왜 슬롭이고\").")
ENGLISH_WHY = ("영어 문장 {hits}: 한국어 페이지에 영어 문장은 0개까지입니다. 사용자는 한국어로 읽고, 영어는 파일 이름과 현업 "
               "용어(WAF, IDS, nginx, Kibana)만 씁니다. 영어 원문을 인용해야 하면 <q>나 <blockquote>에 넣습니다.")


def visible_text(markup: str, quoted: bool) -> str:
    strings = [match.group(2) for script in SCRIPT.findall(markup) for match in STRING.finditer(script)]
    texts = [markup] + [string for string in strings
                        if wording_rules.HANGUL.search(string) or len(string.split()) > wording_rules.MOST_ENGLISH_WORDS]
    lines = []
    for text in texts:
        if not quoted:
            text = QUOTED_ELEMENT.sub("\n", text)
        text = TAG.sub("", LINE_BREAK.sub("\n", UNREAD.sub("\n", text)))
        lines.append(HEADING_MARK.sub("", html.unescape(text)))
    return "\n".join(lines)


def wording_problems(markup: str, words: list[str], fragment: bool = False) -> list[str]:
    every = visible_text(markup, quoted=True)
    plain = wording_rules.QUOTED.sub(" ", visible_text(markup, quoted=False))
    labels = [f"'{label} 것'" for line in plain.splitlines() if (label := wording_rules.thing_label(line))]
    unexplained = [f"'{word}'" for word in wording_rules.unexplained_words(every, words)]
    joins = [f"'{found}'" for found in wording_rules.joins(plain)]
    korean = fragment or len(wording_rules.HANGUL.findall(every)) >= wording_rules.KOREAN_PAGE
    english = [f"'{sentence[:80]}'" for sentence in wording_rules.english_sentences(plain)] if korean else []
    return [why.format(hits=shown(hits)) for why, hits in ((THING_WHY, labels), (WORD_WHY, unexplained),
                                                          (JOIN_WHY, joins), (ENGLISH_WHY, english)) if hits]


def wording_verdict(payload: dict) -> str:
    given = payload.get("tool_input") or {}
    words = wording_rules.asked_words()
    found = [(name, page, False) for name, page in pages(given)[0]]
    found += [(f"고칠 글 {index + 1}", str(edit.get("new_text") or ""), True)
              for index, edit in enumerate(given.get("edits") or []) if isinstance(edit, dict)]
    for name, page, fragment in found:
        problems = wording_problems(page, words, fragment)
        if problems:
            return WORDING.format(name=name, found="\n".join(f"- {problem}" for problem in problems))
    return ""


NOTION = "mcp__claude_ai_Notion__"
DRIVE = "mcp__claude_ai_Google_Drive__"
FILE_REFERENCE = re.compile(r"sha256:[0-9a-f]{64}:(/.+)")
BACK_BYTES = 64 * 1024 * 1024
CHUNK = 1024 * 1024
NAMES_NOTION = re.compile(r"노션|notion", re.I)
MASKED_OUT = "내보내려는 {where}에 가릴 이름이 들어 있습니다. " + wording_rules.MASKED_WHY
UNASKED_NOTION = (
    "Notion 도구는 사용자의 마지막 메시지가 노션을 말할 때만 씁니다. 노션 검색이나 notion-get-context도 작업 설명을 노션으로 "
    "보냅니다. 12-21에 로컬 파일을 지우는 중 노션 검색을 한 번 하자 사용자는 노션 페이지를 지우는 줄 알았습니다: \"노션 왜 "
    "지우냐고\", \"왜 니 메모리나 로컬, 이런걸 안건들고 왜 지랄이야?\"."
)


def stream_holds(stream, needles: list[bytes]) -> bool:
    overlap = max(len(needle) for needle in needles) - 1
    tail = b""
    while chunk := stream.read(CHUNK):
        block = tail + chunk.lower()
        if any(needle in block for needle in needles):
            return True
        tail = block[-overlap:] if overlap else b""
    return False


def opened_holds(opened, needles: list[bytes]) -> bool:
    with opened() as stream:
        if stream_holds(stream, needles):
            return True
    with opened() as stream:
        if stream.read(2) != b"\x1f\x8b":
            return False
    try:
        with opened() as stream, gzip.GzipFile(fileobj=stream) as unpacked:
            return stream_holds(unpacked, needles)
    except (OSError, EOFError):
        return False


def outgoing(value, found: list) -> None:
    if isinstance(value, dict):
        for inner in value.values():
            outgoing(inner, found)
        if isinstance(value.get("path"), str) and Path(value["path"]).is_file():
            found.append((f"파일 {value['path']}", functools.partial(Path(value["path"]).open, "rb")))
    elif isinstance(value, list):
        for inner in value:
            outgoing(inner, found)
    elif isinstance(value, str):
        text = value.encode("utf-8", errors="replace")
        found.append(("글", lambda: io.BytesIO(text)))
        reference = FILE_REFERENCE.fullmatch(value)
        if reference and Path(reference.group(1)).is_file():
            found.append((f"파일 {reference.group(1)}", functools.partial(Path(reference.group(1)).open, "rb")))
        elif len(value) >= 8 and re.fullmatch(r"[A-Za-z0-9+/=\s]+", value):
            try:
                decoded = base64.b64decode(value, validate=False)
            except (binascii.Error, ValueError):
                return
            found.append(("base64 내용", lambda: io.BytesIO(decoded)))


def masked_verdict(payload: dict) -> str:
    names = wording_rules.masked_names()
    if not names:
        return ""
    found = []
    outgoing(payload.get("tool_input") or {}, found)
    needles = [name.lower().encode("utf-8") for name in names]
    for where, opened in found:
        if opened_holds(opened, needles):
            return MASKED_OUT.format(where=wording_rules.masked(where, names))
    return ""


def human_text(line: bytes) -> str | None:
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    origin = entry.get("origin")
    if entry.get("type") != "user" or entry.get("isMeta") or not isinstance(origin, dict) or origin.get("kind") != "human":
        return None
    content = (entry.get("message") or {}).get("content")
    text = content if isinstance(content, str) else "\n".join(
        block.get("text", "") for block in content or [] if isinstance(block, dict) and block.get("type") == "text")
    return text if text.strip() else None


def latest_user_message(path: Path) -> str | None:
    if not path.is_file():
        return None
    size = path.stat().st_size
    with path.open("rb") as transcript:
        end, carry = size, b""
        while end > 0 and size - end < BACK_BYTES:
            start = max(0, end - CHUNK)
            transcript.seek(start)
            lines = (transcript.read(end - start) + carry).split(b"\n")
            carry = lines.pop(0) if start > 0 else b""
            for line in reversed(lines):
                text = human_text(line) if b'"human"' in line else None
                if text is not None:
                    return text
            end = start
    return None


def notion_verdict(payload: dict) -> str:
    try:
        said = latest_user_message(Path(str(payload.get("transcript_path") or "")))
    except (OSError, ValueError):
        said = None
    return "" if said and NAMES_NOTION.search(said) else UNASKED_NOTION


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except Exception:
        return 0
    tool = str(payload.get("tool_name") or "")
    if tool.startswith(NOTION):
        checks = (notion_verdict, masked_verdict)
    elif tool.startswith(DRIVE):
        checks = (masked_verdict,)
    else:
        checks = (masked_verdict, colour_verdict, wording_verdict)
    reasons = []
    for check in checks:
        try:
            reasons.append(check(payload))
        except Exception:
            continue
    reason = "\n\n".join(reason for reason in reasons if reason)
    if reason:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": reason}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
