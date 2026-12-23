from __future__ import annotations

import re
from collections.abc import Callable, Container
from html import unescape
from urllib.parse import quote, urljoin, urlsplit

LINK = r"""<(?:%s)\s[^<>]*?\b(?:href|src)\s*=\s*["']?([^"'#>\s]+)"""
LINKS = tuple(re.compile(LINK % tags, re.I) for tags in ("a", "link|script|img"))
AVOIDED = re.compile(r"log[-_]?out|log[-_]?off|sign[-_]?out|delete|remove|admin", re.I)
KEPT_AS_WRITTEN = "/%:@!$&'()*+,;=~?"
MOST_PAGES, MOST_ASKED = 12, 40
Answer = tuple[int, str, str]


def linked(site: str, path: str, given: str) -> str:
    try:
        found = urlsplit(urljoin(f"{site}{path}", unescape(given)))
    except ValueError:
        return ""
    asked = (found.path or "/") + (f"?{found.query}" if found.query else "")
    if found.scheme not in ("http", "https") or found.netloc != urlsplit(site).netloc or AVOIDED.search(asked):
        return ""
    return quote(asked, safe=KEPT_AS_WRITTEN)


def steady(path: str, status: int, fetch: Callable[[str], Answer | None]) -> bool:
    if not 200 <= status < 300:
        return False
    again = fetch(path)
    return again is not None and again[0] == status


def pages(site: str, fetch: Callable[[str], Answer | None], secrets: tuple[str, ...] = (),
          named: Container[str] = ()) -> list[dict]:
    waiting, seen, found, asked = ["/"], {"/"}, [], 0
    names = (name for name in (f"page-{number}" for number in range(1, 1000)) if name not in named)
    while waiting and len(found) < MOST_PAGES and asked < MOST_ASKED:
        path, asked = waiting.pop(0), asked + 1
        answer = fetch(path)
        if answer is None or any(secret in answer[2] for secret in secrets):
            continue
        status, moved, body = answer
        if steady(path, status, fetch):
            found.append({"name": next(names), "title": path, "correlation": "marker",
                          "request": {"method": "GET", "path": path}, "expected_status": status})
        links = [moved] if moved else [one for link in LINKS for one in link.findall(body)]
        for one in (linked(site, path, given) for given in links):
            if one and one not in seen:
                seen.add(one)
                waiting.append(one)
    return found
