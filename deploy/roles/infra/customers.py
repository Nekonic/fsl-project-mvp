import gzip
import http.client
import json
import os
import re
import signal
import ssl
import sys
import threading
import time
import uuid
import zlib
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

MARKER = "X-Request-ID"
PLACEHOLDER = re.compile(r"\{(\w+)\}")
REDIRECTS = (301, 302, 303, 307, 308)
TIMEOUT = 10
BODY_KEPT = 1 << 20
WORKERS_MAX = 64
WOKEN = {signal.SIGHUP, signal.SIGTERM}
ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8"
PERSON = "person"
TRUSTED = ssl.create_default_context()


class Pace:
    def __init__(self, rate):
        self.lock = threading.Lock()
        self.rate = rate
        self.due = time.monotonic()

    def wait(self):
        with self.lock:
            self.due = max(self.due, time.monotonic()) + 1.0 / self.rate
            due = self.due
        time.sleep(max(0.0, due - time.monotonic()))


class Answer:
    def __init__(self, source=""):
        self.status = 0
        self.head = ""
        self.page = b""
        self.source = source

    def header(self, name):
        wanted = name.lower() + ":"
        return [line.split(":", 1)[1].strip() for line in self.head.splitlines() if line.lower().startswith(wanted)]

    def text(self):
        return self.head + "\r\n" + self.page.decode("utf-8", "replace")


def opened(page, encoding):
    try:
        if encoding == "gzip":
            return gzip.decompress(page)
        if encoding == "deflate":
            return zlib.decompress(page)
    except (OSError, zlib.error):
        return b""
    return page


def target_path(location):
    parts = urlsplit(location)
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


def filled(value, found):
    if isinstance(value, str):
        return PLACEHOLDER.sub(lambda named: found.get(named[1], named[0]), value)
    if isinstance(value, dict):
        return {key: filled(item, found) for key, item in value.items()}
    if isinstance(value, list):
        return [filled(item, found) for item in value]
    return value


def matched(pattern, answer):
    found = re.search(pattern, answer.text())
    if found is None:
        return None
    return {"nonce": found.group(1) if found.re.groups else "",
            **{name: value for name, value in found.groupdict().items() if value is not None}}


def request_of(step):
    path = step["path"]
    if step.get("params"):
        path += ("&" if "?" in path else "?") + urlencode(step["params"], doseq=True)
    if "form" in step:
        return path, urlencode(step["form"], doseq=True).encode(), "application/x-www-form-urlencoded"
    if "json" in step:
        return path, json.dumps(step["json"]).encode(), "application/json"
    if "body" in step:
        return path, step["body"].encode(), None
    return path, None, None


class Customers:
    def __init__(self, plan_path, records_path):
        self.plan_path = plan_path
        self.lock = threading.Lock()
        self.stopping = threading.Event()
        self.seen = None
        self.plan = None
        self.pace = None
        self.taken = 0
        self.jars = {}
        self.pages = {}
        self.turns = {}
        self.workers = []
        self.out = open(records_path, "a+", encoding="ascii")
        self.out.seek(0, os.SEEK_END)
        if self.out.tell():
            self.out.seek(self.out.tell() - 1)
            if self.out.read(1) != "\n":
                self.out.write("\n")
        self.out.seek(0, os.SEEK_END)

    def look(self):
        try:
            changed = os.stat(self.plan_path).st_mtime_ns
        except FileNotFoundError:
            self.stopping.set()
            return
        if changed == self.seen:
            return
        try:
            with open(self.plan_path, encoding="utf-8") as given:
                plan = json.load(given)
        except (OSError, ValueError):
            return
        self.seen = changed
        with self.lock:
            self.plan = plan
            if self.pace is None:
                self.pace = Pace(plan["rate"])
            self.pace.rate = plan["rate"]

    def wanted(self):
        return min(WORKERS_MAX, 2 + int(self.plan["rate"] * 2))

    def staff(self):
        self.workers = [worker for worker in self.workers if worker.is_alive()]
        for index in range(len(self.workers), self.wanted()):
            worker = threading.Thread(target=self.work, args=(index,), daemon=True)
            worker.start()
            self.workers.append(worker)

    def run(self):
        while True:
            self.look()
            if self.stopping.is_set():
                break
            if self.plan is not None:
                self.staff()
            if signal.sigwait(WOKEN) == signal.SIGTERM:
                break
        self.stopping.set()
        for worker in self.workers:
            worker.join(TIMEOUT + 1)
        with self.lock:
            self.out.close()

    def work(self, index):
        while not self.stopping.is_set() and index < self.wanted():
            with self.lock:
                plan = self.plan
                flow = plan["flows"][self.taken % len(plan["flows"])]
                self.taken += 1
                turn = self.turns.setdefault(flow["user"], threading.Lock())
            with turn:
                if not self.stopping.is_set():
                    self.perform(plan, flow)

    def perform(self, plan, flow):
        found = {}
        for step in flow["steps"]:
            if "pattern" in step:
                answer = self.send(plan, flow, step, step["method"], step["path"], {}, None, None)
                found = matched(step["pattern"], answer)
                if found is None:
                    return
            else:
                path, body, kind = request_of(filled(step, found))
                given = filled(step.get("headers") or {}, found)
                if kind and not any(name.lower() == "content-type" for name in given):
                    given["Content-Type"] = kind
                answer = self.send(plan, flow, step, step["method"], path, given, body, step.get("timeout"))
                location = (answer.header("Location") or [""])[0]
                if answer.status in REDIRECTS and location:
                    self.send(plan, flow, {"step": "redirect"}, "GET", target_path(location), {}, None, None)
            if self.stopping.is_set():
                return

    def headers(self, plan, flow, marker, given):
        user = plan["users"][flow["user"]]
        headers = {
            "Host": user.get("host") or plan["host"],
            "User-Agent": user["agent"],
            "Accept": user.get("accept") or ACCEPT,
            "Accept-Encoding": user.get("encoding") or "gzip, deflate",
            "Connection": "close",
            MARKER: marker,
        }
        if user.get("language"):
            headers["Accept-Language"] = user["language"]
        browsing = user.get("kind", PERSON) == PERSON
        jar = self.jars.get(flow["user"]) or {}
        if jar and browsing:
            headers["Cookie"] = "; ".join(f"{name}={value}" for name, value in jar.items())
        if flow["user"] in self.pages and browsing:
            headers["Referer"] = self.pages[flow["user"]]
        if browsing and any(name.lower() == "content-type" for name in given):
            headers["Origin"] = f"https://{plan['host']}"
        for name, value in given.items():
            for held in [held for held in headers if held.lower() == name.lower()]:
                del headers[held]
            headers[name] = value
        return headers

    def exchange(self, user, method, path, headers, body, timeout):
        target = urlsplit(user["target"])
        bind = user.get("bind") or ""
        connection = http.client.HTTPSConnection(
            target.hostname, target.port or 443, timeout=timeout or TIMEOUT,
            source_address=(bind, 0) if bind else None, context=TRUSTED,
        )
        answer = Answer(source=bind)
        try:
            connection.connect()
            answer.source = connection.sock.getsockname()[0]
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            answer.status = response.status
            answer.head = "".join(f"{name}: {value}\r\n" for name, value in response.getheaders())
            answer.page = opened(response.read(BODY_KEPT), response.getheader("Content-Encoding") or "")
        except (OSError, http.client.HTTPException):
            pass
        finally:
            connection.close()
        return answer

    def send(self, plan, flow, step, method, path, given, body, timeout):
        self.pace.wait()
        user = plan["users"][flow["user"]]
        marker = str(uuid.uuid4())
        sent_at = datetime.now(timezone.utc).isoformat()
        started = time.monotonic()
        answer = self.exchange(user, method, path, self.headers(plan, flow, marker, given), body, timeout)
        jar = self.jars.setdefault(flow["user"], {})
        for cookie in answer.header("Set-Cookie"):
            name, _, value = cookie.split(";", 1)[0].partition("=")
            jar[name.strip()] = value.strip()
        if answer.status:
            self.pages[flow["user"]] = f"https://{plan['host']}{path}"
        self.record({
            "marker": marker,
            "action": flow["action"],
            "step": step["step"],
            "user": user["id"],
            "origin": user["origin"],
            "source_ip": answer.source,
            "method": method,
            "path": path,
            "status": answer.status,
            "sent_at": sent_at,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        })
        return answer

    def record(self, record):
        line = json.dumps(record, ensure_ascii=True, separators=(",", ":")) + "\n"
        with self.lock:
            if self.out.closed:
                return
            self.out.write(line)
            self.out.flush()


def main(plan_path, records_path):
    signal.pthread_sigmask(signal.SIG_BLOCK, WOKEN)
    Customers(plan_path, records_path).run()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
