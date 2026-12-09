ROOM_REFUSALS = ("range_unavailable", "range_quota_full")
READY = "idle"
SETTLING = ("running",)


def refused_for_room(status: int, codes) -> bool:
    return status == 503 and any(code in codes for code in ROOM_REFUSALS)


def settling(slots: list[dict]) -> bool:
    return any((slot.get("refill") or {}).get("state") in SETTLING for slot in slots)
