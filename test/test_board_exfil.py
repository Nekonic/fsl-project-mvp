import re

import plays

BOARD_HOST = plays.site_name("w1")
BOARD = f"http://{BOARD_HOST}"
TITLE = re.compile(r'<h2 class="h6 mb-1">(.*?)</h2>', re.S)


def _from_range(path):
    from range import ATTACKER, run

    out = run(ATTACKER, ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
                         "--max-time", "20", f"{BOARD}{path}"])
    return out.stdout.strip()


def _titles(path):
    from range import ATTACKER, run

    page = run(ATTACKER, ["curl", "-s", "--max-time", "20", f"{BOARD}{path}"]).stdout
    return [title.strip() for title in TITLE.findall(page)]


def test_sorting_by_a_real_column_orders_the_posts_by_it(stack_is_up):
    ascending, descending = _titles("/?sort=title"), _titles("/?sort=-title")

    assert len(ascending) > 1, f"the board listed {ascending}, too few posts to show an order"
    assert descending == ascending[::-1] and ascending != descending, (
        f"?sort=title and ?sort=-title did not list the posts in opposite orders: {ascending} vs {descending}; "
        f"the sort value does not reach order_by")


def test_an_unknown_sort_field_errors_proving_user_input_reaches_order_by(stack_is_up):
    assert _from_range("/?sort=nope__nope") == "500", (
        "an unknown sort field did not error, so the ?sort value is ignored and "
        "never reaches order_by; the injection sink is not wired"
    )


def test_the_board_serves_no_account_list_by_its_name_or_by_any_host(stack_is_up):
    from range import ATTACKER, run

    public = run(ATTACKER, ["getent", "hosts", BOARD_HOST]).stdout.split()[0]
    by_any_host = run(ATTACKER, ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
                                 "--max-time", "20", "-H", "Host: not-board",
                                 f"http://{public}/internal/auth-users"]).stdout.strip()
    assert (_from_range("/internal/auth-users"), by_any_host) == ("404", "404"), (
        "the board answered /internal/auth-users, the account list the old ground truth read; the w1 image "
        "still runs a cr-board that carries the route, so every hash reaches the attacker through the WAF")
