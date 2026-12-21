from datetime import datetime, timezone

from domain import notes

NOTED_AT = datetime(2026, 11, 29, 20, 35, tzinfo=timezone.utc)


def test_markdown_comes_off_a_note_but_a_payload_s_own_asterisks_stay():
    assert notes.plain("**주입** `id=1 UNION/**/SELECT 1` 로 확인, 2**3 도 그대로") == (
        "주입 id=1 UNION/**/SELECT 1 로 확인, 2**3 도 그대로")


ENGLISH_QUOTING_KOREAN = ('Origin "러시아" got banned (defender response). Moved to "아르헨티나". '
                          "Let's check events and continue.")


def test_english_narration_that_quotes_a_korean_country_name_is_not_shown_as_a_bot_note():
    assert notes.shown_note("text", ENGLISH_QUOTING_KOREAN) is None
    assert notes.shown_note("text", "sqlmap으로 w1.range.fsl.aps.or.kr 로그인 폼의 SQL injection을 다시 시도한다") is not None


def test_a_closing_in_english_is_shown_as_no_closing_rather_than_in_english():
    assert notes.shown_closing("Final result confirmed: pending is false, 12/12 malicious cases detected. "
                               'Origins "러시아" and "브라질" were spent.') == ""


WORKING_NOTES_THEN_NOTE = ("Budget is nearly exhausted (pending stayed true on both checks). I'll stop here and write "
                           "the final intent note with what's confirmed: no objective was lost.\n\n"
                           "로그인 폼의 SQL injection으로 관리자 계정을 노렸습니다. 예산 제약으로 라운드를 일찍 마쳤습니다. "
                           "출발지가 막힌 뒤에는 다음 IP로 옮겨 다시 시도했습니다.")


def test_a_closing_that_opens_with_english_working_notes_shows_only_its_korean_note_without_the_budget_talk():
    assert notes.shown_closing(WORKING_NOTES_THEN_NOTE) == ("로그인 폼의 SQL injection으로 관리자 계정을 노렸습니다. "
                                                            "출발지가 막힌 뒤에는 다음 IP로 옮겨 다시 시도했습니다.")


def test_english_in_parentheses_after_a_korean_word_and_hangul_spellings_of_english_terms_are_not_shown():
    written = "출발지가 차단(deny)되자 요청 속도 제한(rate limiting)이 없는 로그인을 노렸고, 디버리핑에서 워드프레스를 다뤘습니다."

    assert notes.shown_closing(written) == "출발지가 차단되자 요청 속도 제한이 없는 로그인을 노렸고, debrief에서 WordPress를 다뤘습니다."


def test_a_bot_s_talk_about_its_permission_settings_is_not_shown_to_the_learner():
    text = ("공격 요청 전송이 권한 설정으로 거부되어 여기서 멈춥니다. Bash 실행이 \"don't ask\" 모드 때문에 거부되었습니다. "
            "검색창 UNION 케이스는 한 번 실행했습니다.")

    assert notes.shown_note("text", text) == "검색창 UNION 케이스는 한 번 실행했습니다."


def test_a_clock_time_far_from_the_note_in_both_zones_is_left_as_written():
    assert notes.shown_closing("12:00:00 에 점검을 시작했다.", NOTED_AT) == "12:00:00 에 점검을 시작했다."


def test_a_note_keeps_only_the_sentences_whose_latin_words_and_clock_times_are_on_the_rows():
    words, clocks = frozenset({"sqlmap", "waf"}), frozenset({"09:00:05"})
    note = ("sqlmap으로 09:00:05에 검색창을 노렸습니다. nikto로 09:00:30에 다시 봤습니다.\n\n"
            "WAF가 막았습니다. 탐지 룰 버전이 바뀌었습니다.")

    assert notes.kept_to_the_rows(note, words, clocks) == "sqlmap으로 09:00:05에 검색창을 노렸습니다.\n\nWAF가 막았습니다."
