import http.client
import shutil
import ssl
import subprocess
import time
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

IMAGE = "nginx:1.27"


def docker(*arguments, check=True):
    done = subprocess.run(["docker", *arguments], capture_output=True, text=True)
    assert done.returncode == 0 or not check, done.stdout + done.stderr
    return (done.stdout if check else done.stdout + done.stderr).strip()


class Nginx:
    def __init__(self, name, ports):
        self.name = name
        self.ports = {port: docker("port", name, f"{port}/tcp").split()[0].rsplit(":", 1)[1] for port in ports}

    def ask(self, path, method="GET", port=8000, body=None, **headers):
        asked = http.client.HTTPConnection("127.0.0.1", int(self.ports[port]), timeout=5) if port != 443 else (
            http.client.HTTPSConnection("127.0.0.1", int(self.ports[port]), timeout=5,
                                        context=ssl._create_unverified_context()))
        asked.request(method, path, body=body, headers={name.replace("_", "-"): value for name, value in headers.items()})
        answer = asked.getresponse()
        return SimpleNamespace(status=answer.status, headers=answer.headers, answer=answer, connection=asked)

    def read(self, path, *arguments, **named):
        answer = self.ask(path, *arguments, **named)
        answer.body = answer.answer.read()
        answer.connection.close()
        return answer


@contextmanager
def running(folder, files, start, ports, environment=lambda gateway: {}, alias=""):
    if shutil.which("docker") is None or subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        pytest.skip("no Docker here to run nginx")
    for path, text in {**files, "start.sh": f"set -e\n{start}\n"}.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text, encoding="utf-8")
    folder.chmod(0o755)
    name = f"cr-nginx-test-{uuid.uuid4().hex[:8]}"
    docker("network", "create", name)
    try:
        gateway = docker("network", "inspect", name, "--format", "{{(index .IPAM.Config 0).Gateway}}")
        docker("run", "-d", "--name", name, "--network", name, *(["--network-alias", alias] if alias else []),
               *(f"-e{key}={value}" for key, value in environment(gateway).items()),
               *(f"-p127.0.0.1::{port}" for port in ports), "-v", f"{folder}:/given:ro", IMAGE, "sh", "/given/start.sh")
        for _ in range(100):
            try:
                served = Nginx(name, ports)
                served.read("/", port=ports[0])
                break
            except (OSError, http.client.HTTPException, AssertionError, IndexError):
                time.sleep(0.1)
        else:
            pytest.fail(f"nginx did not answer: {docker('logs', name, check=False)}")
        yield served
    finally:
        docker("rm", "-f", name, check=False)
        docker("network", "rm", name, check=False)
