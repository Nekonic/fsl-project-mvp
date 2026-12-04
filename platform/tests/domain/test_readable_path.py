from domain.traffic import readable_path


def test_a_path_is_shown_decoded_as_a_person_reads_it():
    assert readable_path("/search/?q=%EB%AA%A8%EC%9D%98+%ED%95%B4%ED%82%B9&x=1%3D1") == "/search/?q=모의 해킹&x=1=1", (
        "review r35 A3: debrief and site pane paths showed %EB%AA%A8… and wrapped into five lines")
    assert readable_path("/%EA%B2%8C%EC%8B%9C%ED%8C%90/a+b/") == "/게시판/a+b/"
    assert readable_path("/search/?q=1%27%20OR%20%271%27=%271") == "/search/?q=1' OR '1'='1"


def test_what_would_break_the_line_or_is_no_text_stays_encoded():
    assert readable_path("/?q=a%0Ab%09c") == "/?q=a%0Ab%09c"
    assert readable_path("/?q=%C0%AE%C0%AE") == "/?q=%C0%AE%C0%AE"
    assert readable_path("/?q=100%") == "/?q=100%"
    assert readable_path("") == ""
