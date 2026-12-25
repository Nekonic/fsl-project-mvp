import pytest

from domain.collect import MOST_ASKED, MOST_PAGES, collected, pages
from domain.wargames import document_errors

SITE = "https://w3.range.test"
SECRET = "FLAG{0123456789abcdef0123456789abcdef}"
OBJECTIVE = {"key": "flag", "name": "Flag", "judge": "values_any", "min_matched": 1}


class Site:
    def __init__(self, **answers):
        self.answers = {"/" if path == "front" else f"/{path}": answer for path, answer in answers.items()}
        self.asked = []

    def __call__(self, path):
        self.asked.append(path)
        given = self.answers.get(path, (200, "", ""))
        if isinstance(given, list):
            given = given.pop(0) if len(given) > 1 else given[0]
        return (200, "", given) if isinstance(given, str) else given


def paths(site, **named) -> list[str]:
    return [one["request"]["path"] for one in pages(SITE, site, **named)]


def test_the_pages_a_site_links_to_become_requests_a_wargame_takes_as_they_are():
    site = Site(front='<a href="/start?do=index&amp;id=1">a</a> <a class=x href=wiki/new page>b</a>'
                      f'<link rel=stylesheet href="{SITE}/a.css"> <img src="//cdn.test/x.png"> <a href="mailto:x@y">m</a>'
                      '<a href="http://[bad">c</a> <a href="#top">t</a>')

    found = pages(SITE, site, named={"page-2"})

    assert [(one["name"], one["request"]) for one in found] == [
        ("page-1", {"method": "GET", "path": "/"}), ("page-3", {"method": "GET", "path": "/start?do=index&id=1"}),
        ("page-4", {"method": "GET", "path": "/wiki/new"}), ("page-5", {"method": "GET", "path": "/a.css"})]
    assert {one["expected_status"] for one in found} == {200} and all(map(collected, found))
    assert document_errors({"image": "img-1", "judge_files": ["reset"], "objectives": [OBJECTIVE],
                            "benign_requests": found}, (80,)) == []


@pytest.mark.parametrize("change", [
    {"name": "front"}, {"title": "The front page"}, {"expected_text": "hello"}, {"request": {"path": "/"}},
    {"request": {"method": "GET", "path": "/", "headers": {"A": "b"}}}, {"request": None}, {"expected_status": 404}])
def test_a_collected_page_somebody_changed_is_theirs(change):
    [front] = pages(SITE, Site(front="home"))

    assert collected(front) and not collected({**front, **change})


@pytest.mark.parametrize("link", [
    "/logout", "/start?do=logout", "/doku.php?id=start&do=admin", "/index.php?action=delete&id=3", "/wp-admin/", "/sign-out"])
def test_a_link_that_would_log_out_delete_or_administer_is_never_followed(link):
    site = Site(front=f'<a href="{link}">x</a><a href="/news">y</a>')

    assert paths(site) == ["/", "/news"] and link not in site.asked


@pytest.mark.parametrize("answer", [
    None, (404, "", ""), (500, "", ""), [(200, "", ""), (500, "", "")], [(200, "", ""), None], [(200, "", ""), (204, "", "")],
    (200, "", f"<p>{SECRET}</p>")])
def test_a_page_that_fails_changes_its_answer_or_shows_the_flag_is_left_out_and_the_rest_are_kept(answer):
    site = Site(front='<a href="/odd">x</a><a href="/news">y</a>', odd=answer)

    assert paths(site, secrets=(SECRET,)) == ["/", "/news"]


def test_a_redirect_is_followed_on_the_site_alone_and_a_site_that_never_answers_gives_no_page():
    assert paths(Site(front=(302, "/start", ""), start=(302, "https://elsewhere.test/", ""))) == []
    assert paths(Site(front=(302, "/start", ""), start="home")) == ["/start"]
    assert paths(lambda path: None) == []


def test_a_large_site_is_asked_for_so_many_pages_and_no_more():
    linked = "".join(f'<a href="/p{number}">x</a>' for number in range(200))
    broken = Site(front=linked, **{f"p{number}": (500, "", "") for number in range(200)})

    assert len(paths(Site(front=linked))) == MOST_PAGES
    assert paths(broken) == ["/"] and len(broken.asked) == MOST_ASKED + 1
