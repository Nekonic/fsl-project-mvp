from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from typing import Protocol

from cr.errors import Unavailable

EXIT_MARK = "cr.exit="
EXIT_REPORT = f'printf "{EXIT_MARK}%d\\n" "$?" >&2'
_REPORTED = re.compile(r"(?s)(.*)" + re.escape(EXIT_MARK) + r"(\d+)\n(.*)\Z")

class RangeUnavailable(Unavailable):
    code = "range_unavailable"


class Drifted(Unavailable):
    code = "range_drifted"

@dataclass(frozen=True)
class Ran:
    exit_code: int
    output: str
    stdout: bytes | None = None

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    @property
    def content(self) -> bytes:
        return self.output.encode() if self.stdout is None else self.stdout

@dataclass(frozen=True)
class Node:
    name: str
    address: str

@dataclass(frozen=True)
class Segment:
    id: str
    name: str
    origin: str = ""
    subnet: str = ""
    network: str = ""
    gateway: str = ""
    nodes: tuple[Node, ...] = field(default_factory=tuple)
    operator: str = ""

    @property
    def outside(self) -> bool:
        return bool(self.origin)

@dataclass(frozen=True)
class Sensor:
    name: str
    watches: str

@dataclass(frozen=True)
class Shape:
    segments: tuple[Segment, ...]
    sensors: tuple[Sensor, ...]

class Runner(Protocol):
    def __call__(
        self, argv: list[str], stdin: str | bytes | None = None, timeout: float = 60.0
    ) -> Ran:
        ...

class Launcher(Protocol):
    def __call__(
        self, image: str, argv: list[str], timeout: float = 600.0
    ) -> Ran:
        ...

class Substrate(Protocol):
    def describe(self) -> Shape:
        ...

    def segments(self) -> tuple[Segment, ...]:
        ...

    def runner(self, role: str, segment_id: str = "") -> Runner:
        ...

    def node_runner(self, role: str) -> Runner:
        ...

    def launcher(self, segment_id: str) -> Launcher:
        ...

def reporting(argv: list[str]) -> list[str]:
    return ["sh", "-c", f'"$@"; {EXIT_REPORT}', "sh", *argv]

def reported(done: subprocess.CompletedProcess) -> Ran | None:
    found = _REPORTED.match(done.stderr or "")
    if found is None:
        return None
    raw = done.stdout or b""
    return Ran(exit_code=int(found[2]), output=decoded(raw) + found[1] + found[3], stdout=raw)

def decoded(raw: bytes | None) -> str:
    return (raw or b"").decode("utf-8", errors="replace")

def execute(
    host: str, command: list[str], stdin: str | bytes | None, timeout: float
) -> subprocess.CompletedProcess:
    try:
        done = subprocess.run(
            command, input=stdin.encode() if isinstance(stdin, str) else stdin,
            capture_output=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise RangeUnavailable(
            f"{host} did not finish within {timeout:.0f}s and may "
            f"still be running it"
        ) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise RangeUnavailable(f"could not reach {host}: {exc}") from exc
    return subprocess.CompletedProcess(done.args, done.returncode, done.stdout or b"", decoded(done.stderr))
