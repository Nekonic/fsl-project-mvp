import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
README_LINES = 340
CODE = re.compile(r"^ *```.*?^ *```", re.S | re.M)
UNREAD = {
    "a pronoun for something named before": re.compile(r"(?<![가-힣])(?:그것|이것|그때|그중)(?=[을를은는이가에의과와도 ,.]|$)"),
    "a pointer in place of the content": re.compile(r"\d번에(?:서)? 있(?:습니다|음)"),
    "a word of the design": re.compile(r"공격 박스|출발지 IP를 가짐|누른 뒤 준비까지"),
    "what the tool does not do": re.compile(r"`(?:init|up|bin/[a-z]+)`[은는이가] [^.|\n]*(?:하|만들|올리|지우)지 않"),
}

LABELLED = ("README.md", "docs/WARGAME-GUIDE.md", "docs/ARCHITECTURE.md")
HEADER = re.compile(r"^(\|.*\|)\n\|[\s:|-]+\|$|^#+ (.*)$", re.M)
VAGUE = re.compile(r"(?:^|\s)(?:곳|것|일)$")


def prose(name):
    return CODE.sub("", (ROOT / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("why", UNREAD)
def test_readme_reads_from_the_top(why):
    assert UNREAD[why].findall(prose("README.md")) == [], why


def test_guide_example_names_nothing_before_it_exists():
    guide = (ROOT / "docs/WARGAME-GUIDE.md").read_text(encoding="utf-8")
    assert guide.index("## 시작하기 전에") < guide.index("CREATE DATABASE shop") < guide.index("mariadb -N shop")


def test_readme_stays_short():
    assert len((ROOT / "README.md").read_text(encoding="utf-8").splitlines()) <= README_LINES


@pytest.mark.parametrize("name", LABELLED)
def test_no_label_ends_in_a_word_that_names_nothing(name):
    labels = [cell.strip() for row, heading in HEADER.findall(prose(name)) for cell in (row or heading).strip("|").split("|")]
    assert labels
    assert [label for label in labels if VAGUE.search(label)] == []
