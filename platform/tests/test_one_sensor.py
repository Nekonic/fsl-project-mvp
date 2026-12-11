from sandbox import declaration


def test_the_one_sensor_reads_the_router_s_nic_on_the_lan_it_shares_with_the_waf_s_front():
    for definition in declaration.read().definitions.values():
        sensor = definition.filling("sensor")
        [read] = [port for port in definition.ports if port.sensor]
        waf = definition.filling("waf")

        assert read.sensor == sensor.name and read.node == sensor.node == "cr-infra"
        assert read.device == definition.filling("edge").name and read.lan == "dmz", (
            "the sensor reads the router's dmz NIC, so every request to the WAF passes it before the WAF decides")
        assert any(port.device == waf.name and port.lan == read.lan for port in definition.ports)
        assert not [port for port in definition.ports if port.device == sensor.name], "the sensor holds no port"


def test_the_sensor_starts_on_the_rules_each_wargame_names():
    stack = declaration.read()
    entry = stack.hosts[stack.roles["sensor"]]

    assert entry.rules == "/var/lib/suricata/rules/local.rules"
    for wargame, definition in stack.definitions.items():
        assert definition.target.ids_rules.strip(), (
            f"a slot's configure seeds {wargame}'s sensor from the ids_rules of its document; "
            "the ready check reads the sensor's rules against them")
