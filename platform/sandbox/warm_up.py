from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from sandbox.runner import Drifted, RangeUnavailable
from sandbox.stack_plan import WarmUp
from training.attack import cases as firing
from training.attack import tools

INSIDE = "http://127.0.0.1"
ATTEMPT = "{attempt}"
ANSWERED_BELOW = 400


class SiteCold(RangeUnavailable):
    pass


def warm_up_case(spec: WarmUp, source: Path, site: str, attempt: str) -> dict[str, Any]:
    declared = next((case for case in firing.load_cases(Path(source) / spec.cases) if case["name"] == spec.case), None)
    if declared is None:
        raise Drifted(f"the warm-up names the case {spec.case!r}, which {spec.cases} does not hold")
    request = dict(declared["request"])
    filled = {key: value.replace(ATTEMPT, attempt) for key, value in spec.fields.items()}
    return {"name": f"{spec.case} warm-up", "timeout": spec.timeout,
            "request": {**request, "headers": {**(request.get("headers") or {}), "Host": site},
                        "data": {**(request.get("data") or {}), **filled}}}


def warm(runner, spec: WarmUp, source: Path, site: str, attempt: str | None = None) -> float:
    case = warm_up_case(spec, source, site, attempt or uuid.uuid4().hex[:8])
    sent = f"{case['request'].get('method', 'GET')} {case['request']['path']}"

    def launch(argv: list[str], timeout: float = firing.TOOL_TIMEOUT):
        return runner(argv, timeout=timeout)

    try:
        ran = firing.fire(case, launch, INSIDE)
    except tools.ToolUnavailable as exc:
        raise SiteCold(f"{site} did not answer {sent}: {exc}") from exc
    status, took = tools.status(ran.output), tools.seconds(ran.output)
    if not status or status >= ANSWERED_BELOW or took is None or took > spec.within:
        raise SiteCold(f"{site} answered {sent} with {status or 'nothing'} in {took} s; "
                       f"its slot is ready once it answers within {spec.within:g} s")
    return took
