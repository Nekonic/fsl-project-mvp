import shutil
import subprocess
import time
import uuid
from contextlib import contextmanager

import pytest

from tests.nginx_container import IMAGE, docker


@contextmanager
def running(folder, files, start, programs, *options):
    missing = [program for program in ("docker", *programs) if shutil.which(program, path="/usr/sbin:/usr/bin") is None]
    if missing or subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        pytest.skip(f"this host has no {', '.join(missing) or 'running Docker'}")
    for path, text in {**files, "start.sh": f"set -e\n{start}\ntouch /run/up\nexec sleep 600\n"}.items():
        (folder / path).write_text(text)
        (folder / path).chmod(0o755)
    folder.chmod(0o755)
    name = f"cr-box-test-{uuid.uuid4().hex[:8]}"
    try:
        docker("run", "-d", "--name", name, "--network", "none", "-v", "/usr:/usr:ro", "-v", f"{folder}:/given:ro", "-e",
               "PATH=/given:/usr/sbin:/usr/bin:/sbin:/bin", *options, IMAGE, "sh", "/given/start.sh")
        deadline = time.monotonic() + 20
        while (up := subprocess.run(["docker", "exec", name, "test", "-e", "/run/up"], capture_output=True)).returncode:
            if b"not running" in up.stderr or time.monotonic() > deadline:
                pytest.fail(f"the box did not start: {docker('logs', name, check=False)}")
            time.sleep(0.05)
        yield name
    finally:
        docker("rm", "-f", name, check=False)
