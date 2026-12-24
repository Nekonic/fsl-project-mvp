from __future__ import annotations

ATTACKER = "kali"
INTERNET = "internet"
SWITCH = "switch:{zone}"
SENSOR = "sensor:{service}"
ICON_HALF = 26
BESIDE = 6
ABOVE_THE_LINE = 13
UNDER_THE_NAME = 68


def graph(drawing: dict, site: str, wiring, attacker: tuple[str, int]) -> dict:
    lans = {lan: drawn for lan, drawn in drawing["lans"].items() if wiring.network(lan)}
    standing = {one.service: one for one in wiring.containers}
    addresses = {(one.host, one.segment): one.address.partition("/")[0] for one in reversed(wiring.interfaces())}
    nodes = [{"id": SWITCH.format(zone=lan), "kind": "switch", "zone": lan, **at(drawn)} for lan, drawn in lans.items()]
    chips, edges = [], []
    for device, drawn in drawing["devices"].items():
        on = [lan for lan in lans if device in standing and lan in wiring.legs(standing[device]).values()]
        if not on:
            continue
        sensing = bool(standing[device].sniffs)
        name = SENSOR.format(service=device) if sensing else drawn.get("name") or site
        nodes.append({"id": name, "kind": drawn["kind"], "label": "below", **at(drawn),
                      **({"zone": on[0]} if sensing else {"name": name, "zones": on})})
        for lan in on:
            turned, beside = line(drawn, lans[lan], lan)
            address, more = attacker if name == ATTACKER else (addresses.get((device, lan), ""), 0)
            edge = {"source": name, "target": SWITCH.format(zone=lan), "kind": "link", **turned,
                    **({} if sensing else {"address": address}), **({"more": more} if more else {})}
            edges.append({"id": f"link:{name}:{edge['target']}", **edge})
            if edge.get("address") and lans[lan]["caption"] != INTERNET:
                chips.append({"id": f"address:{name}:{edge['target']}", "kind": "address", "text": address, **beside})
    return {"zones": [{"id": lan, "caption": drawn["caption"], "box": drawn["box"], "shift": drawn.get("shift", 0),
                       "subnet": "" if drawn["caption"] == INTERNET else next(iter(wiring.network(lan).subnets), "")}
                      for lan, drawn in lans.items()],
            "nodes": nodes + chips, "edges": edges}


def at(drawn: dict) -> dict:
    return dict(zip("xy", drawn["at"]))


def line(device: dict, switch: dict, lan: str) -> tuple[dict, dict]:
    (x, y), (across, _) = device["at"], switch["at"]
    if lan not in device.get("turns", {}):
        side, way = ("right", 1) if across > x else ("left", -1)
        return {}, {"x": x + way * (ICON_HALF + BESIDE), "y": y - ABOVE_THE_LINE, "label": side}
    shift, level = device["turns"][lan]
    side, way = ("right", 1) if shift > 0 else ("left", -1)
    return ({"start": [shift, ICON_HALF], "route": [[x + shift, level], [across, level]], "end": [0, -ICON_HALF]},
            {"x": x + shift + way * BESIDE, "y": y + UNDER_THE_NAME, "label": side})


ATTACK = "attack"
DEFENCE = "defence"
SIDES = (ATTACK, DEFENCE)
HIDDEN_FROM_ATTACK = ("sensor", "logs")
ZONES_HIDDEN_FROM_ATTACK = ("mgmt",)


def for_side(drawn: dict, side: str) -> dict:
    if side not in SIDES:
        raise ValueError(f"a side is one of {SIDES}, got {side!r}")
    if side == DEFENCE:
        return drawn
    zones = {zone["id"] for zone in drawn.get("zones") or () if zone.get("caption") in ZONES_HIDDEN_FROM_ATTACK}
    hidden = {node["id"] for node in drawn.get("nodes") or () if node.get("kind") in HIDDEN_FROM_ATTACK}
    hidden |= {SWITCH.format(zone=zone) for zone in zones}
    return {
        **drawn,
        "zones": [zone for zone in drawn.get("zones") or () if zone["id"] not in zones],
        "nodes": [_outside(node, zones) for node in drawn.get("nodes") or ()
                  if not _touches(node["id"], hidden) and node.get("zone") not in zones],
        "edges": [edge for edge in drawn.get("edges") or ()
                  if edge.get("source") not in hidden and edge.get("target") not in hidden],
    }


def _outside(node: dict, zones: set[str]) -> dict:
    if "zones" not in node:
        return node
    return {**node, "zones": [zone for zone in node["zones"] if zone not in zones]}


def _touches(identifier: str, hidden: set[str]) -> bool:
    return identifier in hidden or any(f":{one}:" in f"{identifier}:" for one in hidden)
