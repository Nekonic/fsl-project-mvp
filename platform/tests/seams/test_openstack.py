import contextlib
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import requests

from cr.config import OpenStackConfig
from sandbox import declaration, openstack
from sandbox.runner import RangeUnavailable

DECLARED = declaration.read()
SERVICES = ("network", "compute", "image", "orchestration")


class Cloud:
    def __init__(self):
        self.seen, self.tokens, self.expired, self.gone = [], 0, set(), set()
        self.answers = {
            "/v2.0/networks": (200, {"networks": [
                {"id": f"net-{one.id}", "name": f"cr-{one.id}", "tags": [f"{openstack.SEGMENT_TAG}={one.id}"]}
                for one in DECLARED.segments]}),
            "/v2.0/subnets": (200, {"subnets": [{"cidr": "10.31.0.0/24", "gateway_ip": None, "ip_version": 4}]}),
            "/servers/detail": (200, {"servers": [
                server("waf", "10.31.0.40", cr_slot="1", cr_node="cr-waf"),
                server("waf", "10.31.0.41", cr_slot="2", cr_node="cr-waf"), server("cr-platform", "10.31.0.2")]}),
        }
        self.catalogue = []

    def listed(self, url, interface="public", region="RegionOne"):
        self.catalogue = [{"type": service, "endpoints": [
            {"interface": "admin", "region_id": region, "url": "http://127.0.0.1:1"},
            {"interface": interface, "region_id": "RegionTwo", "url": "http://127.0.0.1:1"},
            {"interface": interface, "region_id": region, "url": url}]} for service in SERVICES]


def server(name, address, **metadata):
    return {"id": f"{name}-{address}", "name": name, "status": "ACTIVE", "metadata": metadata,
            "addresses": {"cr-mgmt": [{"addr": address, openstack.FIXED: "fixed", "version": 4}],
                          "cr-slot-1-dmz": [{"addr": "10.30.0.247", openstack.FIXED: "fixed", "version": 4}]}}


@contextlib.contextmanager
def serving(cloud):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def answer(self):
            sent = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body, headers = json.loads(sent) if sent else None, {}
            cloud.seen.append((self.command, self.path, body, self.headers))
            token = self.headers.get("X-Auth-Token")
            if self.path.startswith("/v3/auth/tokens"):
                cloud.tokens += 1
                code, said = 201, {"token": {"catalog": cloud.catalogue}}
                headers = {"X-Subject-Token": f"tok{cloud.tokens}"}
            elif token in cloud.expired or "every" in cloud.expired:
                code, said = 401, {"error": {"message": "token expired"}}
            elif self.server.server_port in cloud.gone:
                code, said = 404, {"error": "moved"}
            else:
                code, said = next(answer for part, answer in cloud.answers.items() if part in self.path)
            raw = b"" if said is None else json.dumps(said).encode()
            self.send_response(code)
            for name, value in {**headers, "Content-Length": str(len(raw))}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_POST = do_PUT = do_DELETE = answer

    listening = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=listening.serve_forever, args=(0.05,), daemon=True).start()
    try:
        yield f"http://127.0.0.1:{listening.server_port}", listening
    finally:
        listening.shutdown()
        listening.server_close()


@pytest.fixture
def cloud():
    openstack.forget()
    fake = Cloud()
    with serving(fake) as (url, _):
        fake.url = url
        fake.listed(url)
        yield fake
    openstack.forget()


def config(cloud, **given):
    return OpenStackConfig(**{
        "keystone": cloud.url, "user": "range-operator", "password": "secret", "project": "cr", "ssh_user": "debian",
        "ssh_key": "/keys/cr", "region": "RegionOne", "interface": "public", "domain": "default",
        "subnets": "mgmt=10.31.0.0/24", **given})


def described(cloud, **given):
    adapter = openstack.connect(config(cloud, **given), DECLARED)
    adapter.chosen = "w1"
    return adapter.describe()


def reader(cloud):
    return openstack.http_reader(openstack.Cloud(
        keystone=cloud.url, neutron=cloud.url, nova=cloud.url, project="cr", user="range-operator", ssh_user="debian",
        ssh_key="/keys/cr"), password="secret")


def test_a_slot_is_read_where_the_token_s_catalogue_says_and_holds_its_own_servers_alone(cloud):
    shape = {segment.id: segment for segment in described(cloud).segments}

    assert set(shape) == {segment.id for segment in DECLARED.segments}
    assert (shape["mgmt"].subnet, shape["mgmt"].gateway) == ("10.31.0.0/24", "")
    assert [(node.name, node.address) for node in shape["mgmt"].nodes] == [
        ("cr-platform", "10.31.0.2"), ("cr-waf", "10.31.0.40")], "slot 2's WAF is not slot 1's"
    signed_in, asked = cloud.seen[0], next(request for request in cloud.seen if "/servers/detail" in request[1])
    assert signed_in[2]["auth"]["identity"]["password"]["user"]["name"] == "range-operator", "not the ssh login"
    assert asked[3]["X-Auth-Token"] == f"tok{cloud.tokens}"
    assert asked[3]["X-OpenStack-Nova-API-Version"] == openstack.NOVA_MICROVERSION


def test_each_origin_holds_one_kali_address_and_the_rest_stand_on_the_customers_box(cloud):
    shape = {segment.id: segment for segment in described(cloud).segments}
    kali, customers = DECLARED.roles["attacker"], DECLARED.roles["customers"]

    assert [(node.name, node.address) for node in shape["us"].nodes][:2] == [(kali, "73.0.0.10"), (customers, "73.0.0.11")]
    assert [node.name for node in shape["us"].nodes].count(kali) == 1
    assert {node.name for node in shape["google"].nodes} == {customers}, "a search engine attacks nobody"
    assert [node.name for node in shape[DECLARED.default_origin].nodes] == [kali]


@pytest.mark.parametrize("left_behind", ["closed", "answering 404"])
def test_services_the_cloud_moved_are_found_again_without_a_restart(cloud, left_behind):
    with serving(cloud) as (before, listening):
        cloud.listed(before)
        first = described(cloud)
        cloud.gone.add(listening.server_port)
        if left_behind == "answering 404":
            cloud.listed(cloud.url)
            assert described(cloud) == first
    cloud.listed(cloud.url)
    assert described(cloud) == first


def test_an_expired_token_is_replaced_once_and_a_lasting_refusal_reported(cloud):
    ask = reader(cloud)
    ask(f"GET {cloud.url}/v2.0/networks")
    cloud.expired = {"tok1"}
    assert ask(f"GET {cloud.url}/v2.0/networks") == cloud.answers["/v2.0/networks"][1] and cloud.tokens == 2

    cloud.expired = {"every"}
    with pytest.raises(RangeUnavailable, match="401: token expired"):
        ask(f"GET {cloud.url}/v2.0/networks")
    assert cloud.tokens == 3


def test_a_write_sends_its_verb_and_body_and_an_empty_answer_is_done(cloud):
    cloud.answers = {"/v2.0/networks/n1": (204, None), "/v2.0/networks": (201, {"network": {"id": "net-1"}})}
    ask = reader(cloud)

    assert ask(f"POST {cloud.url}/v2.0/networks", {"network": {"name": "x"}}) == {"network": {"id": "net-1"}}
    assert ask(f"DELETE {cloud.url}/v2.0/networks/n1") == {}
    assert [one[:3] for one in cloud.seen[1:]] == [("POST", "/v2.0/networks", {"network": {"name": "x"}}),
                                                  ("DELETE", "/v2.0/networks/n1", None)]


@pytest.mark.parametrize("answer, said", [
    ((409, {"NeutronError": {"message": "overlaps with another subnet"}}), "409: overlaps with another subnet"),
    ((400, {"code": 400, "explanation": "x" * 200, "error": {
        "traceback": None, "message": "Image cr-waf-bake1 requires 40 GB minimum disk space."}}),
     "400: Image cr-waf-bake1 requires 40 GB"),
])
def test_a_refused_write_is_told_in_the_cloud_s_own_words(cloud, answer, said):
    cloud.answers = {"/stacks": answer}

    with pytest.raises(RangeUnavailable, match=said):
        reader(cloud)(f"POST {cloud.url}/v1/p/stacks", {"stack_name": "cr-slot-1"})


@pytest.mark.parametrize("given, said", [
    ({"keystone": ""}, "CR_OPENSTACK_KEYSTONE"), ({"keystone": "http://127.0.0.1:1"}, "could not reach http://127.0.0.1:1"),
    ({"region": "RegionThree"}, "RegionThree"), ({"subnets": "mgmt"}, "do not parse")])
def test_a_cloud_that_cannot_be_reached_names_what_to_look_at(cloud, given, said):
    with pytest.raises(RangeUnavailable, match=said):
        described(cloud, **given)


def test_an_openstack_call_slower_than_five_seconds_is_logged_with_its_verb_path_and_seconds(monkeypatch, caplog):
    ticks = iter([100.0, 106.5, 200.0, 201.0, 300.0, 330.2])

    def get(url, **given):
        if "flavors" in url:
            raise requests.Timeout("read timed out")
        return "answered"

    monkeypatch.setattr(openstack.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(openstack.requests, "get", get)
    caplog.set_level(logging.INFO, logger="sandbox.openstack")

    openstack._send("get", "http://nova:8774/v2.1/servers/detail?project_id=p", "token", None, 30)
    openstack._send("get", "http://heat:8004/v1/p/stacks?tags=cr-range", "token", None, 30)
    with pytest.raises(openstack.EndpointGone):
        openstack._send("get", "http://nova:8774/v2.1/flavors/detail", "token", None, 30)

    assert caplog.messages == ["GET http://nova:8774/v2.1/servers/detail took 6.5 s",
                               "GET http://nova:8774/v2.1/flavors/detail took 30.2 s"]
