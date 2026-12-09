from sandbox import declaration


def test_the_one_sensor_stands_inline_behind_the_waf_on_the_slot_s_infra_node():
    for definition in declaration.read().definitions.values():
        sensor = definition.filling("sensor")
        legs = [port for port in definition.ports if port.device == sensor.name]

        assert sensor.node == "cr-infra" and {port.lan for port in legs} == {"web-outer", "web-inner"}
        assert all(port.ids for port in legs), "the sensor's legs carry no address, so nothing reaches it on them"


def test_the_sensor_starts_on_the_rules_each_wargame_names():
    stack = declaration.read()
    entry = stack.hosts[stack.roles["sensor"]]

    assert entry.rules == "/var/lib/suricata/rules/local.rules"
    for wargame, definition in stack.definitions.items():
        assert definition.target.ids_rules.strip(), (
            f"a slot's configure seeds {wargame}'s sensor from the ids_rules of its wargame.yaml; "
            "the ready check reads the sensor's rules against them")
