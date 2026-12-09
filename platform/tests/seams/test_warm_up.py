import threading
import pytest

from sandbox import openstack, stack_plan, suricata, warm_up
from sandbox.runner import RangeUnavailable
from testing import fakecloud
from testing.fakes import FakeRunner
from training.attack import cases as firing

pytestmark = pytest.mark.usefixtures("old_path_source")

ROOT = fakecloud.ROOT
SITE = "w2.range.fsl.aps.or.kr"
FORM = 'name="_wpnonce" value="ab12"'


def corp_warm_up():
    return stack_plan.read(ROOT, "w2").warm_up


def site(seconds: float, status: int = 302, exit_code: int = 0) -> FakeRunner:
    runner = FakeRunner()
    runner.answer("/register/", FORM)
    runner.answer("http_code=", f"http_code={status:03d} sent=412 seconds={seconds}\n", exit_code=exit_code)
    return runner


def test_corp_warms_up_on_its_benign_registration_and_board_needs_none():
    spec = corp_warm_up()
    registration = next(case for case in firing.load_cases(ROOT / spec.cases) if case["name"] == spec.case)

    assert (spec.role, spec.case) == ("corp", "corp-normal-registration")
    assert set(spec.fields) <= set(registration["request"]["data"]), "the warm-up fills the form's own fields"
    assert spec.within < firing.request_timeout(registration) <= spec.timeout
    assert stack_plan.read(ROOT, "w1").warm_up is None


def test_a_site_that_answers_the_registration_quickly_is_warm():
    runner = site(2.4)

    took = warm_up.warm(runner, corp_warm_up(), ROOT, SITE, attempt="a1")

    fetched, posted = runner.sent
    assert took == 2.4
    assert fetched.argv[-1] == "http://127.0.0.1/register/" and "Host: w2.range.fsl.aps.or.kr" in fetched.argv
    assert posted.argv[-1] == "http://127.0.0.1/register/" and "Host: w2.range.fsl.aps.or.kr" in posted.argv
    body = posted.argv[posted.argv.index("--data-binary") + 1]
    assert "_wpnonce=ab12" in body and "sitecheck-a1" in body and "sujin.han" not in body
    assert posted.argv[posted.argv.index("--max-time") + 1] == str(int(corp_warm_up().timeout))
    assert not [one for one in runner.texts() if "X-Request-ID" in one], "a warm-up is no action of any round"


@pytest.mark.parametrize("answer", [site(15.0), site(60.0, status=0, exit_code=28), site(0.3, status=500)])
def test_a_site_slow_to_register_or_failing_is_not_warm_yet(answer):
    with pytest.raises(warm_up.SiteCold) as cold:
        warm_up.warm(answer, corp_warm_up(), ROOT, SITE, attempt="a2")

    assert isinstance(cold.value, RangeUnavailable), "the refill tries again until its deadline"


def test_each_try_registers_a_new_account_so_a_retry_runs_the_same_path():
    runner = site(1.0)

    warm_up.warm(runner, corp_warm_up(), ROOT, SITE)
    warm_up.warm(runner, corp_warm_up(), ROOT, SITE)

    bodies = [one.argv[one.argv.index("--data-binary") + 1] for one in runner.matching("--data-binary")]
    assert len(bodies) == 2 and bodies[0] != bodies[1]


@pytest.fixture
def cloud(monkeypatch):
    fake = fakecloud.Cloud()
    server = fakecloud.serving(fake)
    runner = fakecloud.Runner()
    runner.answer(stack_plan.READY, "ready\n")
    monkeypatch.setattr(openstack, "execute", runner)
    monkeypatch.setattr(suricata, "seed", lambda rules, box, sensor: None)
    openstack.forget()
    fake.runner = runner
    yield fake
    openstack.forget()
    server.shutdown()
    server.server_close()


def test_a_corp_slot_is_set_up_only_once_its_site_answered_a_registration_quickly(cloud):
    corp, board = fakecloud.adapter(cloud, slots=2).in_slot(2, "w2"), fakecloud.adapter(cloud, slots=2).in_slot(1, "w1")
    for one in (corp, board):
        one.ensure_slot()

    cloud.runner.answer("/register/", FORM)
    cloud.runner.answer("http_code=", "http_code=302 sent=412 seconds=16.8\n")
    with pytest.raises(RangeUnavailable, match="16.8"):
        corp.configure_slot()
    cloud.runner.answer("http_code=", "http_code=302 sent=412 seconds=1.9\n")
    done = dict(corp.configure_slot())
    board.configure_slot()

    posted = [sent for _, sent in cloud.runner.ran if "http_code=" in sent]
    assert len(posted) == 2 and all("docker exec corp-wp " in sent and " sh curl " in sent for sent in posted)
    assert any("1.9" in line for line in done["corp-wp"])


def test_a_round_start_opens_one_connection_to_every_vm_of_its_slot_at_once(cloud, monkeypatch):
    slot = fakecloud.adapter(cloud, slots=2).in_slot(1, "w1")
    slot.ensure_slot()
    together = threading.Barrier(4, timeout=5)

    def handshake(host, command, stdin, timeout):
        if command[-1].endswith(" true"):
            together.wait()
        return cloud.runner(host, command, stdin, timeout)

    monkeypatch.setattr(openstack, "execute", handshake)
    cloud.runner.ran.clear()

    slot.connect_ahead()

    reached = [address for address, sent in cloud.runner.ran if sent.endswith(" true")]
    assert len(reached) == 4 and len(set(reached)) == 4
