from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import quote

import requests

from bots import tools

EVENT_STREAM = "text/event-stream"


class UnknownOperation(LookupError):
    pass


@dataclass(frozen=True)
class Message:
    event: str
    id: str | None
    data: str


def query_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def prepared(operation_id: str, named: dict) -> tuple[str, str, dict]:
    entries = tools.operation_entries(tools.contract())
    if operation_id not in entries:
        raise UnknownOperation(f"{operation_id} is not an operation of {tools.SCHEMA.name}")
    method, path, operation = entries[operation_id]
    where = {parameter["name"]: parameter["in"] for parameter in operation.get("parameters", [])}
    unknown = sorted(set(named) - set(where))
    if unknown:
        raise TypeError(f"{operation_id} takes no {', '.join(unknown)}")
    in_path = {key for key, place in where.items() if place == "path"}
    missing = sorted(in_path - set(named))
    if missing:
        raise TypeError(f"{operation_id} needs {', '.join(missing)}")
    filled = path.format(**{key: quote(str(named[key]), safe="") for key in in_path})
    query = {key: query_value(value) for key, value in named.items()
             if where[key] == "query" and value is not None}
    return method, filled, query


def request(session: requests.Session, operation_id: str, body=None, **named) -> requests.Response:
    method, filled, query = prepared(operation_id, named)
    return session.request(method.upper(), filled, params=query, json=body)


def stream(session: requests.Session, operation_id: str, last_event_id: str | None = None,
           **named) -> requests.Response:
    method, filled, query = prepared(operation_id, named)
    headers = {"Accept": EVENT_STREAM, **({"Last-Event-ID": last_event_id} if last_event_id else {})}
    return session.request(method.upper(), filled, params=query, headers=headers, stream=True)


def messages(answer) -> Iterator[Message]:
    answer.encoding = "utf-8"
    event, ident, data = "", None, []
    for line in answer.iter_lines(chunk_size=None, decode_unicode=True):
        if line == "":
            if data:
                yield Message(event or "message", ident, "\n".join(data))
            event, data = "", []
            continue
        if line.startswith(":"):
            continue
        name, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if name == "event":
            event = value
        elif name == "data":
            data.append(value)
        elif name == "id":
            ident = value
