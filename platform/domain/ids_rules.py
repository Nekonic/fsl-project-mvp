from __future__ import annotations

import re

ACTIONS = ("alert", "pass", "drop", "reject", "rejectsrc", "rejectdst", "rejectboth")
DIRECTIONS = ("->", "=>", "<>")
ACTION, DIRECTION, HEADER_FIELDS = 0, 4, 7
OPTION = re.compile(r'\s*(?P<name>[\w.-]+)\s*'
                    r'(?::(?P<value>\s*(?:!\s*)?"(?:[^\\;]|\\.)*"\s*|(?!\s*(?:!\s*)?")(?:[^\\;]|\\.)*))?;\s*')
SID = re.compile(r"\s*0*[1-9]\d*\s*")


def rules_in(text: str) -> list[tuple[int, str]]:
    found, start, parts = [], 0, []
    for number, line in enumerate(text.splitlines(), start=1):
        if not parts:
            start = number
        kept = line.rstrip()
        if kept.endswith("\\") and (parts or not kept.lstrip().startswith("#")):
            parts.append(kept[:-1])
            continue
        found.append((start, "".join(parts) + line))
        parts = []
    if parts:
        found.append((start, "".join(parts)))
    return found


def malformed_at(text: str) -> int | None:
    return next((number for number, rule in rules_in(text)
                 if rule.strip() and not rule.lstrip().startswith("#") and not well_formed(rule.strip())), None)


def well_formed(rule: str) -> bool:
    header, _, options = rule.partition("(")
    fields = header_fields(header)
    return (len(fields) == HEADER_FIELDS and fields[ACTION] in ACTIONS and fields[DIRECTION] in DIRECTIONS
            and header[-1:].isspace() and options.endswith(")") and options_hold(options[:-1]))


def header_fields(header: str) -> list[str]:
    fields, depth = [""], 0
    for char in header:
        depth += (char == "[") - (char == "]")
        if char.isspace() and depth == 0:
            fields.append("")
        else:
            fields[-1] += char
    return [field for field in fields if field]


def options_hold(options: str) -> bool:
    at, sids = 0, []
    while at < len(options):
        option = OPTION.match(options, at)
        if option is None:
            return False
        if option["name"].lower() == "sid":
            sids.append(option["value"] or "")
        at = option.end()
    return bool(sids) and all(map(SID.fullmatch, sids))
