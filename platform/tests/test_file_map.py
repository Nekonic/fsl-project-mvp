import re
import subprocess
from pathlib import Path, PurePosixPath

import pytest

REPO = Path(__file__).resolve().parents[2]
ARCHITECTURE = REPO / "docs/ARCHITECTURE.md"
FOLDER_LINE = re.compile(r"( *)(\S+/)(?=\s|$)")
NAMED_MODULE = re.compile(r"(?<![A-Za-z0-9_./])([A-Za-z_][A-Za-z0-9_]*\.py)(?![A-Za-z0-9_])")
MAPPED = ("platform/", "bots/", "bin/")
UNMAPPED = ("platform/tests/",)
DJANGO_PER_APP = {"__init__.py", "apps.py", "models.py", "serializers.py", "urls.py", "views.py"}
RUN_AS_A_COMMAND = {"manage.py"}
SCRIPT_ROW = re.compile(r"(?m)^ {2}([a-z][\w-]*(?: {2}[a-z][\w-]*)*)(?= {3}|$)")


def file_map(text: str) -> dict[str, str]:
    block = text.split("## 파일 지도", 1)[1].split("```")[1]
    opened: list[tuple[int, str]] = []
    lines: dict[str, list[str]] = {"": []}
    for line in block.splitlines():
        indent = len(line) - len(line.lstrip(" "))
        while opened and opened[-1][0] >= indent:
            opened.pop()
        folder = FOLDER_LINE.match(line)
        if folder:
            opened.append((indent, (opened[-1][1] if opened else "") + folder.group(2)))
            lines.setdefault(opened[-1][1], [])
        lines[opened[-1][1] if opened else ""].append(line)
    return {folder: "\n".join(said) for folder, said in lines.items()}


def tracked() -> list[str]:
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True).stdout
    return [name for name in listed.decode().split("\0") if name and (REPO / name).is_file()]


def is_mapped(path: str) -> bool:
    return path.startswith(MAPPED) and not path.startswith(UNMAPPED) and "/migrations/" not in path


def own_folder(path: str, folders: dict[str, str]) -> str:
    return max((folder for folder in folders if path.startswith(folder)), key=len, default="")


def names(path: str, said: str) -> bool:
    name = PurePosixPath(path)
    if path.startswith("bin/"):
        return re.search(rf"(?<![\w-]){re.escape(name.name)}(?![\w-])", said, re.ASCII) is not None
    if "/management/commands/" in path:
        return re.search(rf"(?<![\w.]){re.escape(name.stem)}(?!\w)", said, re.ASCII) is not None
    return re.search(rf"(?<![\w./]){re.escape(name.name)}(?!\w)", said, re.ASCII) is not None


def unnamed(text: str, files: list[str]) -> list[str]:
    folders = file_map(text)
    return [path for path in files if is_mapped(path) and (path.endswith(".py") or path.startswith("bin/"))
            and PurePosixPath(path).name not in DJANGO_PER_APP
            and not names(path, folders[own_folder(path, folders)])]


def scripts_named(text: str) -> list[str]:
    return [f"bin/{name}" for row in SCRIPT_ROW.findall(file_map(text).get("bin/", "")) for name in row.split()]


def gone(text: str, files: list[str]) -> list[str]:
    held = set(files)
    modules = [f"{folder}{name}" for folder, said in file_map(text).items() if folder.startswith(MAPPED)
               and not folder.startswith(UNMAPPED) for name in NAMED_MODULE.findall(said)
               if name not in RUN_AS_A_COMMAND
               and not any(path.startswith(folder) and path.endswith(f"/{name}") for path in held)]
    return modules + [script for script in scripts_named(text) if script not in held]


@pytest.fixture(scope="module")
def files():
    return tracked()


def test_the_file_map_names_every_module_and_script_in_the_folder_that_holds_it(files):
    assert unnamed(ARCHITECTURE.read_text(encoding="utf-8"), files) == [], (
        "docs/ARCHITECTURE.md's file map leaves these out of the folder that holds them; "
        "add each to its folder's lines")


def test_every_module_the_file_map_names_is_in_the_folder_it_is_named_under(files):
    assert gone(ARCHITECTURE.read_text(encoding="utf-8"), files) == [], (
        "docs/ARCHITECTURE.md's file map names a module or script its folder no longer holds")


def test_the_scripts_read_off_the_bin_rows_are_the_tracked_bin_files(files):
    assert sorted(scripts_named(ARCHITECTURE.read_text(encoding="utf-8"))) == sorted(
        path for path in files if path.startswith("bin/")), (
        "each bin/ row starts with its scripts, two spaces apart, and the words after a wider gap describe them")


def test_the_checks_see_a_module_named_under_another_folder_and_a_module_that_is_gone(files):
    text = ARCHITECTURE.read_text(encoding="utf-8")
    moved = re.sub(r"(?m)^( +)notices\.py( +)경계", r"\1kept.py\2경계", text, count=1)
    ghost = text.replace("site.py(사이트 패널 프록시)", "site.py(사이트 패널 프록시)  ghost.py", 1)
    ghost_script = re.sub(r"(?m)^(  facts +)", r"  ghost-script                없는 스크립트\n\1", text, count=1)

    assert moved != text and unnamed(moved, files) == ["platform/sandbox/notices.py"], (
        "round/ names its own notices.py, which must not count for sandbox/notices.py")
    assert ghost != text and gone(ghost, files) == ["platform/training/round/ghost.py"]
    assert ghost_script != text and gone(ghost_script, files) == ["bin/ghost-script"], (
        "a bin/ script has no .py to find it by")
