import logging

from cr import slow_requests


def test_a_request_slower_than_the_bar_is_logged_with_its_method_path_status_and_seconds(caplog, settings, monkeypatch):
    settings.SLOW_REQUEST_SECONDS = 3.0
    ticks = iter((100.0, 104.25))
    monkeypatch.setattr(slow_requests.time, "monotonic", lambda: next(ticks))
    request = type("Asked", (), {"method": "POST", "path": "/api/rounds/985/start/"})()
    answer = type("Answered", (), {"status_code": 200})()

    with caplog.at_level(logging.INFO, logger="cr.slow_requests"):
        assert slow_requests.SlowRequests(lambda asked: answer)(request) is answer

    assert caplog.messages == ["POST /api/rounds/985/start/ answered 200 after 4.25 s"], (
        "review r29 A2/A3: no log held request times, so a 123 s wait could not be told apart from the walker's own")


def test_a_quick_request_is_not_logged(caplog, settings, monkeypatch):
    settings.SLOW_REQUEST_SECONDS = 3.0
    ticks = iter((100.0, 100.5))
    monkeypatch.setattr(slow_requests.time, "monotonic", lambda: next(ticks))
    request = type("Asked", (), {"method": "GET", "path": "/api/me/"})()

    with caplog.at_level(logging.INFO, logger="cr.slow_requests"):
        slow_requests.SlowRequests(lambda asked: type("Answered", (), {"status_code": 200})())(request)

    assert caplog.messages == []
