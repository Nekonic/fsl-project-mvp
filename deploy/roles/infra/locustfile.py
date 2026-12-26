import json
import re
from datetime import datetime, timezone
from http.cookiejar import DefaultCookiePolicy
from itertools import cycle
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit
from uuid import uuid4

from locust import User, constant_throughput, events, task
from locust.clients import HttpSession
from urllib3 import PoolManager

PLAN = json.loads(Path("plan.json").read_text())
RECORDS = open("records.jsonl", "a", buffering=1)
AT_ONCE = min(64, 2 + int(PLAN["rate"] * 2))
SITE = f"https://{PLAN['host']}"
ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8"


class VirtualUser(HttpSession):
    def __init__(self, user):
        pool = PoolManager(source_address=(user["bind"], 0))
        super().__init__(user["target"], events.request, None, pool_manager=pool)
        self.user_id, self.origin, self.source_ip = user["id"], user["origin"], user["bind"]
        self.browser = user["kind"] == "person"
        self.turn = Lock()
        self.headers.update({
            "Host": user.get("host") or PLAN["host"],
            "User-Agent": user["agent"],
            "Accept": user.get("accept") or ACCEPT,
            "Accept-Language": user["language"] or None,
            "Accept-Encoding": user.get("encoding") or "gzip, deflate",
            "Connection": "close",
        })
        if not self.browser:
            self.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))

    def take(self, action, step):
        headers = {**step.get("headers", {}), "X-Request-ID": str(uuid4())}
        if self.browser and step["method"] == "POST":
            headers = {"Origin": SITE, **headers}
        response = self.request(
            step["method"], step["path"], headers=headers, params=step.get("params"),
            data=step.get("form") or step.get("body"), json=step.get("json"),
            timeout=step.get("timeout") or 10, allow_redirects=False,
            context={"marker": headers["X-Request-ID"], "action": action, "step": step["step"], "user": self.user_id,
                     "origin": self.origin, "source_ip": self.source_ip})
        if self.browser and response.status_code:
            self.headers["Referer"] = SITE + response.request.path_url
        return response


VIRTUAL_USERS = [VirtualUser(user) for user in PLAN["users"]]
FLOWS = cycle(PLAN["flows"])


class NormalTraffic(User):
    wait_time = constant_throughput(PLAN["rate"] / AT_ONCE)

    @task
    def flow(self):
        flow = next(FLOWS)
        user, found = VIRTUAL_USERS[flow["user"]], {}
        with user.turn:
            for number, step in enumerate(flow["steps"]):
                if number:
                    self.wait()
                response = user.take(flow["action"], filled(step, found))
                if "pattern" in step:
                    match = re.search(step["pattern"], page(response))
                    if match is None:
                        return
                    found = {"nonce": match[1], **match.groupdict("")}
                elif response.is_redirect:
                    self.wait()
                    to = urlsplit(response.headers["Location"])
                    user.take(flow["action"], {"step": "redirect", "method": "GET",
                                               "path": (to.path or "/") + (f"?{to.query}" if to.query else "")})


def filled(step, found):
    return json.loads(re.sub(r"\{(\w+)\}", lambda name: json.dumps(found.get(name[1], name[0]))[1:-1], json.dumps(step)))


def page(response):
    return "".join(f"{name}: {value}\r\n" for name, value in response.headers.items()) + "\r\n" + response.text


@events.init.add_listener
def set_users(environment, **_):
    environment.parsed_options.num_users = AT_ONCE
    environment.parsed_options.spawn_rate = PLAN["rate"]


@events.request.add_listener
def record(request_type, name, start_time, response_time, response, context, **_):
    RECORDS.write(json.dumps({
        **context, "method": request_type, "path": name, "status": response.status_code,
        "sent_at": datetime.fromtimestamp(start_time, timezone.utc).isoformat(), "elapsed_ms": int(response_time),
    }, separators=(",", ":")) + "\n")
