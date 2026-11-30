import importlib.util
import io
import itertools
import json
import tarfile
import tempfile
from importlib.machinery import SourceFileLoader
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import requests

ROOT = Path(__file__).resolve().parents[2]
COMMAND = ROOT / "bin/record-probes"


def command():
    loader = SourceFileLoader("cr_record_probes", str(COMMAND))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("cr_record_probes", loader))
    loader.exec_module(module)
    return module


def progress(state, done=(), failed=(), total=3, allocation=7):
    return 200, {"allocation": allocation, "wargame": "board", "state": state, "total": total, "done": list(done),
                 "failed": list(failed)}


def bundle(files):
    held = io.BytesIO()
    with tarfile.open(fileobj=held, mode="w") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return held.getvalue()


class Platform:
    def __init__(self, recorded=(202, {"allocation": 7}), progresses=(), recordings=(200, bundle({}))):
        self.recorded = recorded
        self.progresses = iter(progresses)
        self.held_recordings = recordings
        self.calls = []

    def recordings(self, wargame):
        self.calls.append(("recordings", wargame))
        return self.held_recordings

    def record(self, wargame):
        self.calls.append(("record", wargame))
        return self.recorded

    def progress(self, allocation):
        self.calls.append(("progress", allocation))
        return next(self.progresses)


class Clock:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def run(platform, *argv, into=None):
    said, clock = [], Clock()
    code = command().main(["board", *argv], platform=platform, say=said.append, sleep=clock.sleep, clock=clock,
                          into=into or Path(tempfile.mkdtemp()))
    return code, said, clock


def test_it_starts_one_recording_and_follows_the_allocation_until_the_platform_says_done():
    platform = Platform(progresses=[progress("recording"), progress("recording", ["a"]),
                                    progress("recording", ["a"]), progress("done", ["a", "b", "c"])])

    code, said, clock = run(platform, "--poll", "5")

    assert code == 0
    assert platform.calls == [("record", "board"), *[("progress", 7)] * 4, ("recordings", "board")]
    assert clock.slept == [5.0, 5.0, 5.0]
    assert said[0] == "recording board on probe allocation 7"
    assert said[1:4] == ["board allocation 7: recording, 0/3 recorded", "board allocation 7: recording, 1/3 recorded",
                         "board allocation 7: done, 3/3 recorded"], "an unchanged progress is not printed twice"
    assert "wargames/board/probes/" in said[-1]


def test_a_finished_recording_is_downloaded_into_the_wargame_s_probes_in_place_of_the_old_ones(tmp_path):
    (tmp_path / "board-old.pcap").write_bytes(b"old")
    platform = Platform(progresses=[progress("done", ["a", "b", "c"])],
                        recordings=(200, bundle({"manifest.json": b"{}", "board-sqli-search.pcap": b"pcap"})))

    code, said, _ = run(platform, into=tmp_path)

    assert code == 0
    assert sorted(path.name for path in tmp_path.iterdir()) == ["board-sqli-search.pcap", "manifest.json"]
    assert (tmp_path / "board-sqli-search.pcap").read_bytes() == b"pcap"


def test_a_case_the_platform_could_not_record_fails_the_run_and_is_named():
    platform = Platform(progresses=[progress("done", ["a", "b"], [{"case": "c", "code": "attacker_unavailable"}])])

    code, said, _ = run(platform)

    assert code == 1
    assert "not recorded: c (attacker_unavailable)" in said[1]


def test_an_allocation_the_platform_gave_up_on_fails_the_run():
    code, _, _ = run(Platform(progresses=[progress("failed")]))

    assert code == 1


def test_a_refused_start_records_nothing_and_says_why():
    platform = Platform(recorded=(409, {"errors": [{"path": "", "code": "probe_running"}]}))

    code, said, _ = run(platform)

    assert code == 2 and platform.calls == [("record", "board")]
    assert "409" in said[-1] and "probe_running" in said[-1]


def test_an_unreachable_platform_is_waited_out_but_a_refused_progress_read_stops_the_run():
    platform = Platform(progresses=[(0, {"errors": [{"code": "unreachable"}]}), progress("done", ["a", "b", "c"])])
    assert run(platform)[0] == 0

    refused = Platform(progresses=[(404, {"errors": [{"path": "", "code": "unknown_allocation"}]})])
    code, said, _ = run(refused)
    assert code == 2 and "unknown_allocation" in said[-1]


def test_a_recording_that_outlasts_the_wait_stops_following_and_names_the_route_that_keeps_the_progress():
    platform = Platform(progresses=itertools.repeat(progress("recording")))

    code, said, clock = run(platform, "--wait", "30", "--poll", "10")

    assert code == 2 and clock.now == 30
    assert "/api/staff/probes/7/" in said[-1]


def test_only_a_wargame_of_the_repository_can_be_recorded():
    assert command().wargames() == sorted(path.parent.name for path in (ROOT / "wargames").glob("*/wargame.yaml"))
    with pytest.raises(SystemExit):
        command().arguments(["nowhere"])


class Answering(requests.adapters.BaseAdapter):
    def __init__(self, answer):
        super().__init__()
        self.answer = answer

    def send(self, request, **named):
        status, body = self.answer(request)
        made = requests.Response()
        made.status_code, made._content, made.request, made.url = status, json.dumps(body).encode(), request, request.url
        return made

    def close(self):
        pass


def answering(url, answer):
    from bots import signin

    session = signin.Platform(url)
    session.mount("http://", Answering(answer))
    return session


def test_the_real_client_signs_in_once_and_calls_the_two_staff_routes_from_the_schema():
    seen = []

    def answer(request):
        seen.append((request.method, urlsplit(request.url).path))
        if request.url.endswith("/record/"):
            return 202, {"allocation": 7}
        return 200, progress("done", ["a", "b", "c"])[1]

    def connect(url, timeout):
        seen.append(("connect", url))
        return answering(url, answer)

    platform = command().Platform("http://10.0.0.9:8000/", connect=connect)

    assert platform.record("board") == (202, {"allocation": 7})
    assert platform.progress(7)[1]["state"] == "done"
    assert seen == [("connect", "http://10.0.0.9:8000"), ("POST", "/api/staff/wargames/board/probes/record/"),
                    ("GET", "/api/staff/probes/7/")]


def test_a_dropped_connection_is_reported_as_unreachable_and_signs_in_again_next_time():
    connected = []

    def gone(request):
        raise requests.ConnectionError("refused", request=request)

    def connect(url, timeout):
        connected.append(url)
        return answering(url, gone)

    platform = command().Platform("http://10.0.0.9:8000", connect=connect)

    status, body = platform.progress(7)
    platform.progress(7)

    assert status == 0 and body["errors"][0]["code"] == "unreachable"
    assert len(connected) == 2

