from __future__ import annotations

from dataclasses import dataclass

BUILDING = "BUILDING"
READY = "READY"
DELETING = "DELETING"
FAILED = "FAILED"

ACTIVE = "ACTIVE"
SETTING_UP = "SETTING_UP"
SETUP_FAILED = "SETUP_FAILED"

COMPLETE = "CREATE_COMPLETE"
CREATE_FAILED = "CREATE_FAILED"
DOWN = ("SHUTOFF", "ERROR")

SERVER_STATES = ("running", "setting_up", "building", "off", "failed", "deleting", "unknown")
STATE_OF_STATUS = {
    ACTIVE: "running", SETTING_UP: "setting_up",
    BUILDING: "building", "BUILD": "building", "REBUILD": "building", "REBOOT": "building", "HARD_REBOOT": "building",
    "RESIZE": "building", "VERIFY_RESIZE": "building", "MIGRATING": "building", "PASSWORD": "building",
    "SHUTOFF": "off", "STOPPED": "off", "PAUSED": "off", "SUSPENDED": "off", "SHELVED": "off",
    "SHELVED_OFFLOADED": "off", "RESCUE": "off",
    "ERROR": "failed", FAILED: "failed", SETUP_FAILED: "failed",
    DELETING: "deleting", "DELETED": "deleting", "SOFT_DELETED": "deleting",
}


def server_state(status: str) -> str:
    return STATE_OF_STATUS.get(status, "unknown")


@dataclass(frozen=True)
class Plan:
    boot: tuple[str, ...] = ()
    standing: tuple[tuple[str, str, str], ...] = ()
    blocked: tuple[str, ...] = ()
    slot: int = 1
    stale: tuple[str, ...] = ()
    wargame: str = ""
    stack: str = ""
    stack_id: str = ""
    failures: tuple[str, ...] = ()
    told: tuple[tuple[str, str], ...] = ()
    created: str = ""

    @property
    def clean(self) -> bool:
        return not (self.boot or self.blocked or self.stale)

    @property
    def active(self) -> bool:
        return (
            self.clean
            and not self.failures
            and bool(self.standing)
            and all(status == ACTIVE for _, _, status in self.standing)
        )

    @property
    def setting_up(self) -> bool:
        return (
            self.clean
            and not self.failures
            and any(status == SETTING_UP for _, _, status in self.standing)
            and all(status in (ACTIVE, SETTING_UP) for _, _, status in self.standing)
        )

    @property
    def broken(self) -> bool:
        return bool(self.failures) or any(status in DOWN for _, _, status in self.standing)

    def serves(self, wargame: str) -> bool:
        return not self.wargame or not wargame or self.wargame == wargame


def stack_state(status: str) -> str:
    if status.endswith("_FAILED"):
        return FAILED
    if status.startswith("DELETE"):
        return DELETING
    return READY if status == COMPLETE else BUILDING


def server_status(stack: str, server: str, provisioned: str) -> str:
    if stack_state(stack) == FAILED:
        return SETUP_FAILED
    if stack != COMPLETE:
        return stack_state(stack)
    return provisioned if server == ACTIVE else server or BUILDING

