from __future__ import annotations

from pathlib import Path

import yaml

from cr.config import RANGE_TEMPLATE, in_number_order, site_port
from sandbox import stack_plan

DECLARED = "wargames/{wargame}/wargame.yaml"


def target_of(document: dict) -> stack_plan.Target | None:
    if not isinstance(document, dict) or not document.get("target_image"):
        return None
    try:
        port = site_port(document.get("port"))
    except ValueError as refused:
        raise ValueError(f"{document.get('id')}: {refused}") from None
    return stack_plan.Target(image_id=str(document["target_image"]).strip(), port=port,
                             ids_rules=str(document.get("ids_rules") or ""))


def declared(source: Path) -> dict[str, stack_plan.Target]:
    found = {}
    for path in sorted(Path(source).glob(DECLARED.format(wargame="*"))):
        target = target_of(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
        if target is not None:
            found[path.parent.name] = target
    return found


def sources(source: Path) -> list[Path]:
    return [*sorted(Path(source).glob(DECLARED.format(wargame="*"))), Path(source) / RANGE_TEMPLATE]


def definitions(source: Path) -> dict[str, stack_plan.Definition]:
    targets = declared(source)
    return {wargame: stack_plan.from_template(source, wargame, targets[wargame]) for wargame in in_number_order(targets)}
