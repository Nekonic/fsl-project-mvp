from __future__ import annotations

from dataclasses import asdict, dataclass

from cr import config, errors
from cr.config import configured
from domain.round_rules import Phase
from sandbox import jump
from sandbox import substrate
from training.models import Round, Player

DEFENCE = "defence"
ANALYST_ACCOUNT = "analyst"
WAF, IDS = "", "ids"
TERMINAL = {WAF: "/vm-terminal/defence/{round}/", IDS: "/vm-terminal/ids/{round}/"}


@dataclass(frozen=True)
class Box:
    address: str
    runner: object


def box_of(found: Round, which: str, cfg: config.Config) -> Box:
    reached = substrate.range_of(found, cfg)
    if which == WAF:
        return Box(reached.address(cfg.waf.role), reached.runner(cfg.waf.role))
    if not cfg.sensors:
        raise errors.Unavailable(code="sensor_unavailable")
    role = cfg.sensors[0].role
    return Box(reached.address(role), reached.node_runner(role))


def terminal(found: Round, player: Player, which: str = WAF) -> dict:
    if found.phase in (Phase.CREATED.value, Phase.STARTING.value):
        raise errors.Conflict(code="round_not_started")
    if found.phase == Phase.ENDED.value:
        return {"ws_url": None, "ssh": None}
    cfg = configured()
    box = box_of(found, which, cfg)
    access = jump.open_access(player.pk, box.address, box.runner, ANALYST_ACCOUNT, cfg.jump, which)
    return {"ws_url": TERMINAL[which].format(round=found.pk),
            "ssh": {**asdict(access), "expires_at": found.ends_at or found.allocation.expires_at}}


def terminal_shell(player: Player, which: str = WAF) -> tuple[str, str]:
    grant = jump.granted(player.pk, configured().jump, which)
    if grant is None:
        raise errors.NotAPlayer()
    return grant.address, ANALYST_ACCOUNT


def ids_terminal_shell(player: Player) -> tuple[str, str]:
    return terminal_shell(player, IDS)


def revoke_terminal(found: Round) -> int:
    cfg = configured()
    defenders = list(Player.objects.filter(round=found, side=DEFENCE))
    revoked = {which: [grant for player in defenders if (grant := jump.revoke(player.pk, cfg.jump, which))]
               for which in TERMINAL}
    failures = [failure for which, grants in revoked.items() if grants
                for failure in closed_on_box(found, which, grants, cfg)]
    if failures:
        raise failures[0]
    return sum(len(grants) for grants in revoked.values())


def closed_on_box(found: Round, which: str, grants: list[jump.Grant], cfg: config.Config) -> list[Exception]:
    failures = []
    for grant in grants:
        try:
            jump.drop_key(box_of(found, which, cfg).runner, grant.name, ANALYST_ACCOUNT)
        except (errors.DomainError, OSError) as failed:
            failures.append(failed)
    try:
        jump.end_account(box_of(found, which, cfg).runner, ANALYST_ACCOUNT)
    except (errors.DomainError, OSError) as failed:
        failures.append(failed)
    return failures
