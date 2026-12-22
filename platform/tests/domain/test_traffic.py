import pytest

from domain.traffic import limit_burst_floor, limit_floor, readable_path

CUSTOMERS = {"users": 12, "rate": 1.0,
             "origins": {"kr": 70, "jp": 6, "us": 8, "cn": 3, "vn": 3, "tw": 3, "hk": 3, "br": 2, "de": 1, "gb": 1}}


@pytest.mark.parametrize("given, per_minute, burst", [
    ({}, 90, 4),
    ({"rate": 3.0}, 270, 8),
    ({"rate": 100.0}, 9000, 64),
    ({"rate": None, "users": 3, "origins": {"kr": 2, "us": 1}}, 80, 4),
    ({"users": 4, "origins": {"kr": 1, "us": 1, "jp": 1, "br": 0}}, 60, 4),
    ({"users": 7, "origins": {"kr": 1}}, 120, 4),
    ({"users": 7, "origins": {"kr": 2, "us": 1}}, 86, 4),
    ({"users": 0}, 0, 0),
    ({"origins": {}}, 0, 0),
    ({"origins": {"kr": 0}}, 0, 0),
])
def test_a_request_limit_leaves_room_for_twice_what_the_busiest_origin_s_customers_send(given, per_minute, burst):
    declared = {**CUSTOMERS, **given}

    assert (limit_floor(declared), limit_burst_floor(declared)) == (per_minute, burst)


@pytest.mark.parametrize("sent, shown", [
    ("/%EA%B2%8C%EC%8B%9C%ED%8C%90/a+b/?q=%EB%AA%A8%EC%9D%98+%ED%95%B4%ED%82%B9&x=1%3D1", "/게시판/a+b/?q=모의 해킹&x=1=1"),
    ("/?q=a%0Ab%09c%7F%20%27", "/?q=a%0Ab%09c%7F '"),
    ("/?q=%C0%AE%C0%AE&p=100%", "/?q=%C0%AE%C0%AE&p=100%"),
    ("", ""),
])
def test_a_path_is_shown_decoded_but_for_what_would_break_the_line_or_is_no_text(sent, shown):
    assert readable_path(sent) == shown
