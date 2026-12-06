from rest_framework.test import APIClient

from tests.shape import refused


def test_a_learner_reads_the_approved_usernames_and_nothing_else(as_learner, make_user):
    make_user("waiting", active=False)
    make_user("blue-one")

    listed = as_learner.get("/api/accounts/").json()

    names = [account["username"] for account in listed]
    assert {"learner", "blue-one"} <= set(names) and "waiting" not in names
    assert names == sorted(names)
    assert all(set(account) == {"username"} for account in listed)


def test_a_stranger_is_refused_the_usernames(browser):
    refused(APIClient().get("/api/accounts/"), 401, "not_signed_in")
