import re
import subprocess
from pathlib import Path

MOVED = re.compile(r"(?<![\w./}])/(?=(?:data|etc|home|root|run|usr|var)\b)")

INSTALL_AS_ANYONE = """
for word; do shift; case "$word" in -o|-g) owner=1;; *) [ -z "$owner" ] && set -- "$@" "$word"; owner=;; esac; done
exec /usr/bin/install "$@" """


class Host:
    def __init__(self, root: Path, **commands: str):
        self.root = root
        self.env = {"PATH": f"{root}/shims:/usr/sbin:/usr/bin:/sbin:/bin", "ROOT": str(root)}
        for name, body in commands.items():
            self.command(f"shims/{name}", body)

    def command(self, name: str, body: str) -> None:
        self.write(name, f"#!/bin/sh\n{body}\n").chmod(0o755)

    def write(self, name: str, held: str = "") -> Path:
        path = self.at(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(held)
        return path

    def at(self, name: str) -> Path:
        return self.root / name.lstrip("/")

    def log(self) -> list[str]:
        return self.at("log").read_text().splitlines() if self.at("log").exists() else []

    def start(self, script: str, *argv: str, **env: str) -> subprocess.Popen:
        return subprocess.Popen(["sh", "-c", MOVED.sub(f"{self.root}/", script), "sh", *argv], text=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env={**self.env, **env}, cwd=self.root)

    def run(self, script: str, *argv: str, stdin: str = "", **env: str) -> subprocess.CompletedProcess:
        started = self.start(script, *argv, **env)
        out, err = started.communicate(stdin, timeout=60)
        return subprocess.CompletedProcess(argv, started.returncode, out, err)
