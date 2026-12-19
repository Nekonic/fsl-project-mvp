#!/usr/bin/env python3

import colorsys
import functools
import html
import importlib.util
import json
import os
import re
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

LONG_BLOCK = 200
MOST_LONG_BLOCKS = 60
BLOCK = re.compile(r"<(p|li|td|dd|blockquote)\b[^>]*>([\s\S]*?)</\1>", re.I)
HIDDEN = re.compile(r"<(script|style|svg|template)\b[\s\S]*?</\1>", re.I)
TAG = re.compile(r"<[^>]+>")
PAGE = (".html", ".htm")
SHEET = (".css",)
WALL_OF_PROSE = (
    "발행하려는 페이지 {name}에 {count}자가 넘는 글 덩어리(문단, 목록 줄, 표 칸)가 {long}개입니다({most}개까지). 사용자가 "
    "읽는 페이지는 글을 줄이고, 흐름은 눌러 보는 그림이나 표로 보여 주세요: 누르면 하는 일 한 줄과 코드 위치가 나오게 하고, "
    "긴 설명은 짧은 줄로 쪼갭니다. 2026-12-15 사용자가 문단 709개짜리 코드베이스 지도를 보고 \"이거 왜 개판이냐 / 말을 "
    "못알아먹겠어 / 글을 못쓰면 인터렉트브하게 뭐 시각화를 잘 하라니까\"라고 했습니다(user-orders #212, #214). 이 검사는 "
    "글 덩어리 수만 셉니다."
)
OFF_RULES = (
    "발행하려는 페이지 {name}의 색이 색 규칙(~/.cache/fsl-work/color-rules.md §4)에 걸립니다.\n{found}\n"
    "2026-12-15 사용자는 세션이 고른 색을 보고 \"너의 색감은 슬롭이니까 따로 뭐 레퍼런스를 가져다가 하라고\"라고 했고, "
    "2026-12-03에는 \"회색은 대부분 다 슬롭\"이라고 했습니다. 색을 눈대중으로 고르지 말고, 공개된 레퍼런스(디자인 시스템이나 "
    "색각 이상 안전 팔레트)의 값을 ~/.cache/fsl-work/palettes/<slug>.json(source URL, 원문 quote, colors)에 두고 "
    "페이지 <head>에 <meta name=\"palette\" content=\"<slug>\">로 선언한 뒤 그 팔레트의 색만 정해진 역할에 쓰세요. "
    "지금 있는 팔레트: {have}. 이 검사는 <style>, style 속성, SVG 색 속성, <script> 문자열, 함께 올리는 .css만 읽습니다. "
    "JS가 계산한 색, canvas, 외부 CSS는 보지 못하니 걸리지 않았다고 규칙을 지킨 것은 아닙니다."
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
VAR = re.compile(r"var\(\s*(--[\w-]+)\s*(?:,\s*([^()]*))?\)")
GRADIENT = re.compile(r"\b(?:repeating-)?(?:linear|radial|conic)-gradient\(", re.I)
SVG_GRADIENT = re.compile(r"<(linearGradient|radialGradient)\b", re.I)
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
TEXT_PROPERTIES = {"color", "-webkit-text-fill-color"}
TEXT_ELEMENT = re.compile(r"(?:^|[\s>+~,(])(?:text|tspan)(?![\w-])", re.I)
NEUTRAL_FAMILIES = {"slate", "gray", "grey", "black"}
STATE_PALETTES = {"carbon-alert"}
STATE_FAMILIES = {("radix-light", "red"), ("radix-light", "green"), ("radix-light", "amber")}
CATEGORICAL_PALETTES = {"okabe-ito", "tol-bright", "tol-dark"}
MOST_UI_ACCENTS = 2
MOST_CATEGORICAL_ACCENTS = 5
SHOWN = 8


def long_blocks(page: str) -> int:
    shown = HIDDEN.sub("", page)
    texts = (" ".join(html.unescape(TAG.sub(" ", body)).split()) for _, body in BLOCK.findall(shown))
    return sum(1 for text in texts if len(text) > LONG_BLOCK)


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
        self.css_text = "\n".join(styles)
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
        self.custom = {}
        for _, rule in self.rules:
            for prop, value in rule:
                if prop.startswith("--"):
                    self.custom.setdefault(prop, []).append(value)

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

    def resolve(self, value: str, every: bool) -> str:
        for _ in range(6):
            if "var(" not in value:
                break

            def replaced(match):
                known = self.custom.get(match.group(1).lower())
                if not known:
                    return match.group(2) or ""
                return " ".join(known) if every else known[0]

            value = VAR.sub(replaced, value)
        return value

    def text_colours(self) -> list[tuple[str, str]]:
        found = []
        for where, rule in self.rules:
            for prop, value in rule:
                if prop in TEXT_PROPERTIES or (prop == "fill" and TEXT_ELEMENT.search(" " + where)):
                    found.append((where, self.resolve(value, every=True)))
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


def family(slug: str, key: str) -> str:
    if slug == "radix-light":
        match = re.fullmatch(r"([a-z]+)\d+", key)
        return match.group(1) if match else key
    return key.lower()


def is_neutral(slug: str, key: str) -> bool:
    return family(slug, key) in NEUTRAL_FAMILIES


def is_state(slug: str, key: str) -> bool:
    return slug in STATE_PALETTES or (slug, family(slug, key)) in STATE_FAMILIES


def find(palette: list[tuple[str, str, tuple]], rgb: tuple, exact: bool):
    for slug, key, known in palette:
        if known == rgb or (not exact and all(abs(a - b) <= 1 for a, b in zip(known, rgb))):
            return slug, key
    return None


def luminance(rgb: tuple) -> float:
    def linear(value):
        value /= 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
    red, green, blue = (linear(value) for value in rgb)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first: tuple, second: tuple) -> float:
    lighter, darker = sorted((luminance(first), luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def greyish(rgb: tuple) -> bool:
    return (max(rgb) - min(rgb)) / 255 < 0.08


def place(where: str) -> str:
    where = " ".join(where.split()) or "?"
    return where if len(where) <= 60 else where[:57] + "..."


def shown(items) -> str:
    items = list(dict.fromkeys(items))
    more = f" 외 {len(items) - SHOWN}개" if len(items) > SHOWN else ""
    return ", ".join(items[:SHOWN]) + more


def split_top(value: str) -> list[str]:
    parts, depth, start = [], 0, 0
    for index, letter in enumerate(value):
        depth += (letter == "(") - (letter == ")")
        if letter == "," and depth == 0:
            parts.append(value[start:index])
            start = index + 1
    parts.append(value[start:])
    return parts


def shadows(read: Page) -> list[tuple[str, str, str]]:
    found = []
    for where, rule in read.rules:
        for prop, value in rule:
            resolved = read.resolve(value, every=True)
            if prop in ("box-shadow", "text-shadow"):
                found.extend((where, prop, part.strip()) for part in split_top(resolved))
            elif prop == "filter" or prop == "-webkit-filter":
                found.extend((where, "drop-shadow", match.group(1))
                             for match in re.finditer(r"drop-shadow\(((?:[^()]|\([^()]*\))*)\)", resolved))
    return found


def offsets(shadow: str) -> list[float]:
    rest = FUNCTION.sub(" ", HEX.sub(" ", shadow))
    return [float(number) for number in re.findall(r"(?<![\w.#-])(-?\d*\.?\d+)(?:px|em|rem|pt|%)?(?![\w.])", rest)]


def large_text(rule: list[tuple[str, str]]) -> bool:
    given = dict(rule)
    size = re.fullmatch(r"\s*(\d*\.?\d+)(px|pt|rem)\s*", given.get("font-size", ""))
    if not size:
        return False
    pixels = float(size.group(1)) * {"px": 1.0, "pt": 4 / 3, "rem": 16.0}[size.group(2)]
    bold = re.search(r"bold|[7-9]00", given.get("font-weight", "")) is not None
    return pixels >= 24 or (bold and pixels >= 18.66)


def gradients(read: Page) -> list[str]:
    found = sorted({match.group(0) for text in [read.css_text, *read.scripts] for match in GRADIENT.finditer(text)}
                   | {"<" + match.group(1) + ">" for match in SVG_GRADIENT.finditer(read.page)}
                   | {match.group(0) for _, rule in read.rules for _, value in rule for match in GRADIENT.finditer(value)})
    if not found:
        return []
    return [f"C3 그라데이션 {shown(found)}: 보라 그라데이션·장식용 그라데이션은 AI 페이지의 표시입니다(S1, S6, S7). "
            "단색 채움으로 바꾸세요."]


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


def too_many_accents(read: Page, slugs: list[str], palette: list) -> list[str]:
    used = [hit for _, rgb, _, exact in read.literals if (hit := find(palette, rgb, exact))]
    accents = sorted({family(*hit) for hit in used if not is_neutral(*hit) and not is_state(*hit)})
    most = MOST_CATEGORICAL_ACCENTS if CATEGORICAL_PALETTES & set(slugs) else MOST_UI_ACCENTS
    if len(accents) <= most:
        return []
    return [f"C6 강조 계열 {len(accents)}개({', '.join(accents)}), {most}개까지입니다: UI 페이지는 Refactoring UI "
            "\"one, maybe two\", 범주 팔레트는 Wilke \"three to five\", 그보다 많으면 색 대신 이름표를 답니다(P3, P6, S10)."]


def grey_text(read: Page, palette: list) -> list[str]:
    found = []
    for where, value in read.text_colours():
        for text, rgb, alpha, exact in colours_in(value):
            hit = find(palette, rgb, exact)
            if hit and is_neutral(*hit):
                step = re.fullmatch(r"[a-z]+(\d+)", hit[1])
                readable = family(*hit) == "black" or (hit[0] == "radix-light" and step and int(step.group(1)) in (1, 2, 12))
                if not readable or (alpha < 1 and greyish(rgb)):
                    found.append(f"{place(where)} {text} ({hit[1]})")
            elif greyish(rgb) and (0.03 <= luminance(rgb) <= 0.6 or alpha < 1):
                found.append(f"{place(where)} {text}")
    if not found:
        return []
    return [f"C7 회색 글자 {shown(found)}: 읽는 글자는 step 12나 black으로 씁니다. 회색은 배경·테두리·자료 없음 표시에만 "
            "씁니다(S12-S14, 사용자 2026-12-03 \"회색은 대부분 다 슬롭\", \"회색으로 애초에 왜 보여주는거야? 읽지 마라고 "
            "보여주는거야?\")."]


def low_contrast_text(read: Page) -> list[str]:
    found = []
    for where, rule in read.rules:
        given = dict(rule)
        text_value = next((given[prop] for prop in TEXT_PROPERTIES if prop in given), None)
        ground_value = given.get("background-color") or given.get("background")
        if not text_value or not ground_value or GRADIENT.search(ground_value):
            continue
        texts = [colour for colour in colours_in(read.resolve(text_value, every=False)) if colour[2] == 1.0]
        grounds = [colour for colour in colours_in(read.resolve(ground_value, every=False)) if colour[2] == 1.0]
        if not texts or not grounds or 1 not in (len(texts), len(grounds)) and len(texts) != len(grounds):
            continue
        floor = 3.0 if large_text(rule) else 4.5
        for index in range(max(len(texts), len(grounds))):
            text = texts[min(index, len(texts) - 1)]
            ground = grounds[min(index, len(grounds) - 1)]
            ratio = contrast(text[1], ground[1])
            if ratio < floor:
                found.append(f"{place(where)} {text[0]} / {ground[0]} {ratio:.2f}")
    if not found:
        return []
    return [f"C4 글자 대비 부족 {shown(found)}: 글자 4.5:1, 큰 글자 3:1 이상(WCAG 1.4.3, P8, S13). "
            "같은 규칙에 글자색과 배경색이 함께 있을 때만 셉니다."]


def glows_and_faint_shadows(read: Page, palette: list) -> list[str]:
    glow, faint = [], []
    for where, kind, shadow in shadows(read):
        found = colours_in(shadow)
        if not found:
            continue
        text, rgb, alpha, exact = found[0]
        lengths = offsets(shadow)
        hit = find(palette, rgb, exact)
        neutral = is_neutral(*hit) if hit else greyish(rgb)
        if len(lengths) >= 3 and lengths[0] == 0 and lengths[1] == 0 and lengths[2] > 0 and not neutral:
            glow.append(f"{place(where)} {kind} {text}")
        if kind == "box-shadow" and greyish(rgb) and luminance(rgb) < 0.03 and 0.05 <= round(alpha, 3) <= 0.15:
            faint.append(f"{place(where)} {text}")
    problems = []
    if glow:
        problems.append(f"C8 색 glow {shown(glow)}: offset 0인 색 후광은 AI 페이지의 기본 \"멋\"입니다(S8). 지우세요.")
    if faint:
        problems.append(f"C9 옅은 검정 그림자 {shown(faint)}: 카드마다 같은 rgba(0,0,0,.1) 그림자는 슬롭 표시입니다(S6). "
                        "테두리(step 6-8)로 나누세요.")
    return problems


def colour_problems(read: Page) -> list[str]:
    if not read.literals:
        return gradients(read)
    slugs = read.palettes_named()
    palette, broken = load_palettes(slugs)
    return (gradients(read) + palette_declared(slugs, broken) + colours_off_palette(read, slugs, palette)
            + too_many_accents(read, slugs, palette) + grey_text(read, palette) + low_contrast_text(read)
            + glows_and_faint_shadows(read, palette))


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
HANGUL = re.compile(r"[가-힣]")
MIDDLE_DOT_JOIN = re.compile(r"(?<![\w·])\w+(?:·\w+)+")
HADOE = re.compile(r"[가-힣]*하되(?![가-힣])")
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
ENGLISH_WORD = re.compile(r"^[A-Za-z][A-Za-z'’-]*[,.;:!?]?$")
FUNCTION_WORDS = {"the", "a", "an", "is", "are", "was", "were", "be", "of", "to", "and", "or", "in", "on", "for",
                  "with", "by", "from", "when", "that", "it", "its", "not", "every", "each", "this", "into", "as"}
MOST_ENGLISH_WORDS = 5
KOREAN_PAGE = 20
WORDING = (
    "발행하려는 {name}의 글이 답장 슬롭 규칙에 걸립니다. 사용자가 읽는 페이지는 답장과 같은 말로 씁니다"
    "(.claude/output-styles/cr-orchestrator.md, korean-ui-wording).\n{found}\n"
    "2026-12-19 사용자: \"내가 니 출력물이 몇천자 몇만자는 되는데 이걸 한국어도 아니고 이해가 쉬운것도 아니면 내가 뭐 어떻게 "
    "감독하냐? … 최대한 할 수 있게 해놔 제발\" (user-orders #228). 코드, 경로, 명령은 <code>나 <pre> 안에, 출처 인용은 "
    "<q>나 <blockquote> 안이나 따옴표 안에 두면 검사에서 빠집니다."
)
THING_WHY = ("이름표 {hits}: 실무 용어(삭제, 변경, 유지, 수정, 추가, 확인, 미확인, 할 일)로 씁니다. 사용자 12-05 \"누가 "
             "지운것이라는 말을 … ai한테만 들어봤어\".")
WORD_WHY = ("뜻 없이 쓴 말 {hits}: 사용자가 뜻을 물었던 말입니다(~/.cache/fsl-work/asked-words.txt). 같은 페이지에서 뜻으로 "
            "바꿔 쓰거나 바로 뒤에 풀이를 붙입니다(DECISIONS 2026-11-28 5번).")
JOIN_WHY = ("줄임말 이음 {hits}: 가운뎃점으로 이은 말과 '-하되' 이음은 풀어서 씁니다(output style \"줄임말 이음: '정리·원복', "
            "'확인·반영' → 풀어서 쓴다\", korean-ui-wording \"가운뎃점으로 이은 줄임말: '탐지·차단하되'\").")
ENGLISH_WHY = ("영어 문장 {hits}: 한국어 페이지에 영어 문장은 0개까지입니다. 사용자는 한국어로 읽고, 영어는 파일 이름과 현업 "
               "용어(WAF, IDS, nginx, Kibana)만 씁니다. 영어 원문을 인용해야 하면 <q>나 <blockquote>에 넣습니다.")


@functools.lru_cache(maxsize=1)
def reply_rules():
    loader = SourceFileLoader("cr_reply_check_for_pages", str(Path(__file__).with_name("reply-check.py")))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def visible_text(markup: str, quoted: bool) -> str:
    strings = [match.group(2) for script in SCRIPT.findall(markup) for match in STRING.finditer(script)]
    texts = [markup] + [string for string in strings if HANGUL.search(string) or len(string.split()) > MOST_ENGLISH_WORDS]
    lines = []
    for text in texts:
        if not quoted:
            text = QUOTED_ELEMENT.sub("\n", text)
        text = TAG.sub("", LINE_BREAK.sub("\n", UNREAD.sub("\n", text)))
        lines.append(HEADING_MARK.sub("", html.unescape(text)))
    return "\n".join(lines)


def english_sentence(sentence: str) -> bool:
    if HANGUL.search(sentence):
        return False
    words = [word for word in sentence.split() if ENGLISH_WORD.match(word)]
    return len(words) > MOST_ENGLISH_WORDS and any(word.lower().strip(",.;:!?") in FUNCTION_WORDS for word in words)


def wording_problems(markup: str, words: list[str], fragment: bool = False) -> list[str]:
    rules = reply_rules()
    every = visible_text(markup, quoted=True)
    plain = rules.QUOTED.sub(" ", visible_text(markup, quoted=False))
    labels = [f"'{label} 것'" for line in plain.splitlines() if (label := rules.thing_label(line))]
    unexplained = [f"'{word}'" for word in rules.unexplained_words(every, words)]
    joins = [f"'{found}'" for pattern in (MIDDLE_DOT_JOIN, HADOE) for found in pattern.findall(plain)]
    korean = fragment or len(HANGUL.findall(every)) >= KOREAN_PAGE
    english = [f"'{sentence.strip()[:80]}'" for sentence in SENTENCE.split(plain) if korean and english_sentence(sentence)]
    return [why.format(hits=shown(hits)) for why, hits in ((THING_WHY, labels), (WORD_WHY, unexplained),
                                                          (JOIN_WHY, joins), (ENGLISH_WHY, english)) if hits]


def wording_verdict(payload: dict) -> str:
    given = payload.get("tool_input") or {}
    words = reply_rules().asked_words()
    found = [(name, page, False) for name, page in pages(given)[0]]
    found += [(f"고칠 글 {index + 1}", str(edit.get("new_text") or ""), True)
              for index, edit in enumerate(given.get("edits") or []) if isinstance(edit, dict)]
    for name, page, fragment in found:
        problems = wording_problems(page, words, fragment)
        if problems:
            return WORDING.format(name=name, found="\n".join(f"- {problem}" for problem in problems))
    return ""


def verdict(payload: dict) -> str:
    for name, page in pages(payload.get("tool_input") or {})[0]:
        count = long_blocks(page)
        if count > MOST_LONG_BLOCKS:
            return WALL_OF_PROSE.format(name=name, count=LONG_BLOCK, long=count, most=MOST_LONG_BLOCKS)
    return ""


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except Exception:
        return 0
    reasons = []
    for check in (verdict, colour_verdict, wording_verdict):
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
