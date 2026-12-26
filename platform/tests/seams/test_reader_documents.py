import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
README_LINES = 340
CODE = re.compile(r"^ *```.*?^ *```", re.S | re.M)
UNREAD = {
    "a pointer in place of the content": re.compile(r"\d번에(?:서)? 있(?:습니다|음)"),
    "a word of the design": re.compile(r"공격 박스|출발지 IP를 가짐|누른 뒤 준비까지"),
    "what the tool does not do": re.compile(r"`(?:init|up|bin/[a-z]+)`[은는이가] [^.|\n]*(?:하|만들|올리|지우)지 않"),
}


def prose(name):
    return CODE.sub("", (ROOT / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("why", UNREAD)
def test_readme_reads_from_the_top(why):
    assert UNREAD[why].findall(prose("README.md")) == [], why


def test_guide_example_shows_what_the_folder_it_copies_holds():
    guide = (ROOT / "docs/WARGAME-GUIDE.md").read_text(encoding="utf-8")
    shop = {name: (ROOT / "wargames/example-shop" / name).read_text(encoding="utf-8")
            for name in ("install.sh", "image.yaml", "site/index.php")}
    copied, installed, judged = (guide.index(line) for line in (
        "cp -r /opt/cr/wargames/example-shop ~/my-shop", "### 2. ", f"```yaml\n{shop['image.yaml']}```"))
    [quoted] = re.findall(r"```php\n(.*?)\n```", guide, re.S)

    assert copied < installed < judged and quoted in shop["site/index.php"]
    assert re.findall(r"^\| `([^`]+)` \|", guide[installed:judged], re.M) == shop["install.sh"].splitlines()[2:]


def test_readme_stays_short():
    assert len((ROOT / "README.md").read_text(encoding="utf-8").splitlines()) <= README_LINES
