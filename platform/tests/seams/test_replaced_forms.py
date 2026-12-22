import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
REPLACES = re.compile(r"^Replaces: `([^`]+)`(?: in ((?:`[^`]+`(?:, )?)+))?(?: except ((?:`[^`]+`(?:, )?)+))?\s*$")
NOT_SCANNED = (
    "docs/DECISIONS.md", "docs/research/", "docs/specs/", "uv.lock", "front/package-lock.json", "openapi/schema.yaml",
    "front/src/wording.test.ts", ".claude/skills/korean-slop/",
)
GENERATED = re.compile(r"/migrations/|\.binlog$|\.(?:png|jpg|jpeg|gif|ico|woff2?|mmdb|pcap|gz)$")


def paths_in(listed: str | None) -> tuple[str, ...]:
    return tuple(re.findall(r"`([^`]+)`", listed or ""))


def test_no_form_a_decision_replaced_is_still_written():
    lines = (REPO / "docs/DECISIONS.md").read_text().splitlines()
    parsed = {line: REPLACES.match(line) for line in lines if line.startswith("Replaces:")}
    assert parsed and [line for line, found in parsed.items() if found is None] == [], "a line that holds nothing"
    forms = [(re.compile(found[1], re.M), paths_in(found[2]) or ("",), paths_in(found[3])) for found in parsed.values()]

    listed = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True, text=True).stdout
    names = [name for name in listed.split("\0") if name and not name.startswith(NOT_SCANNED)
             and not GENERATED.search(name) and (REPO / name).is_file()]
    written = []
    for name in names:
        reaching = [pattern for pattern, within, outside in forms
                    if name.startswith(within) and not name.startswith(outside)]
        text = (REPO / name).read_bytes().decode(errors="replace")
        written += [f"{pattern.pattern} in {name}:{number}" for pattern in reaching if pattern.search(text)
                    for number, line in enumerate(text.splitlines(), 1) if pattern.search(line)]

    assert "docs/ARCHITECTURE.md" in names and written == []
