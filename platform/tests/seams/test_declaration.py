import ipaddress
import pathlib

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[3]
DECLARATION = ROOT / "platform" / "sandbox" / "declaration.yaml"


def test_the_default_origin_has_to_be_somewhere_an_attack_can_start():
    from sandbox.declaration import Declaration, Segment

    inside_only = Declaration(
        segments=(Segment(id="estate", name="Application estate", origin=""),),
        default_origin="estate",
    )

    with pytest.raises(ValueError, match="estate"):
        inside_only.check()


def origins():
    declaration = yaml.safe_load(DECLARATION.read_text())
    return [o for entry in declaration["segments"] for o in entry.get("origins") or []]

def test_each_origin_is_its_own_slash_24_away_from_every_network_the_platform_needs():
    import ipaddress

    from sandbox import cloud_config

    nets = [ipaddress.ip_network(o["subnet"]) for o in origins()]
    attackers = [ipaddress.ip_network(o["subnet"]) for o in origins() if not o.get("operator")]
    example = cloud_config.read(cloud_config.EXAMPLE)
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text())
    slot_lans = [
        cidr
        for path in sorted((ROOT / "wargames").glob("*/topology.yaml"))
        for cidrs in yaml.safe_load(path.read_text())["lans"].values() for cidr in cidrs
    ]
    inside = [ipaddress.ip_network(n) for n in (
        *slot_lans, example.platform_cidr, example.inside["mgmt"],
        compose["networks"]["mgmt"]["ipam"]["config"][0]["subnet"],
    )]

    assert slot_lans

    assert all(net.prefixlen == 24 for net in attackers)
    assert not [
        (str(a), str(b)) for i, a in enumerate(nets) for b in nets[i + 1:] + inside if a.overlaps(b)
    ]


def test_every_origin_names_its_country_in_korean_for_the_console():
    import re

    assert [o["label"] for o in origins() if not re.fullmatch(r"[가-힣]+", o["label"])] == []


def test_a_crawler_operator_s_origin_lies_in_its_published_range_and_is_no_attacker_origin():
    from sandbox import declaration, stack_plan

    published = {"Google": "66.249.64.0/27", "Microsoft": "157.55.39.0/24", "Naver": "110.93.150.64/26",
                 "Kakao": "211.249.246.98/31",
                 "Censys": "162.142.125.0/24", "UptimeRobot": "3.12.251.153/32"}
    declared = declaration.read()
    operators = {origin.operator: origin for origin in declared.origins if origin.operator}

    assert set(operators) == set(published)
    for operator, origin in operators.items():
        held = stack_plan.origin_addresses(origin.subnet, origin.addresses)
        assert len(held) == origin.addresses >= 1
        assert all(ipaddress.ip_address(address) in ipaddress.ip_network(published[operator]) for address in held)
        assert not origin.attacker
    assert declared.default_origin not in operators.values()
    with pytest.raises(ValueError, match="google"):
        declaration.Declaration(segments=declared.segments, default_origin="google").check()


def test_the_declaration_is_parsed_once_and_again_after_a_topology_changes(tmp_path, monkeypatch):
    from sandbox import declaration

    source = tmp_path / "source"
    (source / "wargames" / "board").mkdir(parents=True)
    topology = source / "wargames" / "board" / "topology.yaml"
    topology.write_text((ROOT / "wargames" / "board" / "topology.yaml").read_text())
    parsed = []
    real = declaration.parsed
    monkeypatch.setattr(declaration, "parsed", lambda *given: parsed.append(1) or real(*given))

    first, second = declaration.read(DECLARATION, source), declaration.read(DECLARATION, source)
    topology.write_text(topology.read_text() + "\n")
    third = declaration.read(DECLARATION, source)

    assert first is second and third is not second and len(parsed) == 2
