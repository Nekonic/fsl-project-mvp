from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from django.db.models import Exists, OuterRef

from cr import config, errors
from cr.config import configured
from domain.round_rules import Phase
from sandbox import declaration
from sandbox import kibana
from training.models import Round

DEFENCE = "defence"
WAF_ROLE = "waf"
DISCOVER = "{base}/s/{space}/app/discover#/view/{search}{refresh}"
OK, FORBIDDEN, BAD_GATEWAY = 200, 403, 502
JSON = "application/json"


@dataclass(frozen=True)
class GateAnswer:
    status: int
    headers: tuple[tuple[str, str], ...] = ()
    body: bytes = b""
    refused: str = ""

    @property
    def error(self) -> str:
        return "Forbidden" if self.status == FORBIDDEN else "Bad Gateway"


def index_of(found: Round, cfg: config.Config) -> str:
    return cfg.elastic.index_of(found.allocation.slot or 0)


def waf_name(cfg: config.Config) -> str:
    return declaration.read(Path(cfg.range.declaration), Path(cfg.range.source)).roles.get(WAF_ROLE, "")


def prepare_kibana(found: Round, again: bool = True) -> bool:
    cfg = configured()
    return kibana.session_view_ready(index_of(found, cfg), waf_name(cfg), cfg.kibana, again=again)


def rounds_open_in_kibana():
    started_later = Round.objects.filter(allocation=OuterRef("allocation"), pk__gt=OuterRef("pk"),
                                         started__isnull=False)
    return (Round.objects.exclude(phase=Phase.ENDED.value, allocation__closed__isnull=False)
            .exclude(Exists(started_later)))


def defended_by(user) -> list[Round]:
    if getattr(user, "pk", None) is None:
        return []
    return list(rounds_open_in_kibana().filter(players__user_id=user.pk, players__side=DEFENCE)
                .select_related("allocation"))


def kibana_space(found: Round) -> dict:
    if not rounds_open_in_kibana().filter(pk=found.pk).exists():
        raise errors.Conflict(code="allocation_closed" if found.allocation.closed else "round_closed")
    cfg = configured()
    if not prepare_kibana(found, again=False):
        raise errors.Unavailable(code="kibana_unavailable")
    space = kibana.session_view_id(index_of(found, cfg))
    refresh = kibana.REFRESH_PAUSED if found.phase == Phase.ENDED.value else ""
    return {"space_url": DISCOVER.format(base=kibana.BASE_PATH, space=space, search=kibana.session_search_id(space),
                                         refresh=refresh)}


def kibana_spaces(user) -> dict[str, str] | None:
    if getattr(user, "is_staff", False):
        return None
    cfg = configured()
    return {kibana.session_view_id(index): index for found in defended_by(user) if (index := index_of(found, cfg))}


def space_since(user, space: str | None) -> str | None:
    cfg = configured()
    started = [found.own_logs_from for found in defended_by(user)
               if kibana.session_view_id(index_of(found, cfg)) == space]
    return min(started).isoformat() if started else None


def kibana_gate(user, method: str, uri: str, headers: Mapping[str, str], body: bytes) -> GateAnswer:
    spaces, asked = kibana_spaces(user), kibana.space_of(uri)
    if spaces is not None and asked is not None and asked not in spaces:
        return GateAnswer(status=FORBIDDEN, refused="kibana.refused.space")
    if kibana.refusal(method, uri, body, spaces):
        empty = kibana.empty_answer(method, uri, body)
        if empty is not None:
            return GateAnswer(status=OK, headers=(("Content-Type", JSON),), body=empty)
        return GateAnswer(status=FORBIDDEN, refused="kibana.refused.call")
    try:
        status, kept, answered = kibana.forward(method, uri, headers, body, configured().kibana,
                                                since=space_since(user, asked))
    except (OSError, ValueError):
        return GateAnswer(status=BAD_GATEWAY, refused="kibana.unanswered")
    return GateAnswer(status=status, headers=tuple(kept), body=answered)
