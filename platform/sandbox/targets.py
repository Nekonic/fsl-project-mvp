from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

from cr.config import RANGE_TEMPLATE, in_number_order, site_port
from sandbox import stack_plan

Provider = Callable[[], Mapping[str, Mapping]]
provided: list[Provider] = [dict]


def provide(provider: Provider) -> Provider:
    before = provided[0]
    provided[0] = provider
    return before


def target_of(wargame: str, document: Mapping) -> stack_plan.Target | None:
    if not isinstance(document, Mapping) or not document.get("image"):
        return None
    try:
        port = site_port(document.get("port"))
    except ValueError as refused:
        raise ValueError(f"{wargame}: {refused}") from None
    return stack_plan.Target(image_id=str(document["image"]).strip(), port=port,
                             ids_rules=str(document.get("ids_rules") or ""))


def declared() -> dict[str, stack_plan.Target]:
    found = {}
    for wargame, document in provided[0]().items():
        target = target_of(wargame, document)
        if target is not None:
            found[wargame] = target
    return {wargame: found[wargame] for wargame in in_number_order(found)}


def sources(source: Path) -> list[Path]:
    return [Path(source) / RANGE_TEMPLATE]


def definitions(source: Path, held: Mapping[str, stack_plan.Target] | None = None) -> dict[str, stack_plan.Definition]:
    chosen = declared() if held is None else held
    return {wargame: stack_plan.from_template(source, wargame, target) for wargame, target in chosen.items()}
