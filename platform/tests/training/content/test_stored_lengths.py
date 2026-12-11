from domain.problems import POSTURE_NAME_MAX, TITLE_MAX
from domain.wargames import EXPECT_MAX, TOOL_MAX, WARGAME_LEAD_MAX, WARGAME_NAME_MAX
from training.models import Action, Posture, Problem, ToolRun, Wargame


def test_the_document_checks_refuse_what_an_action_and_a_tool_run_could_not_keep():
    assert Action._meta.get_field("expect").max_length == EXPECT_MAX
    assert ToolRun._meta.get_field("tool").max_length == TOOL_MAX


def test_the_staff_checks_refuse_a_name_title_or_lead_the_row_could_not_keep():
    assert Wargame._meta.get_field("name").max_length == WARGAME_NAME_MAX
    assert Wargame._meta.get_field("lead").max_length == WARGAME_LEAD_MAX
    assert Problem._meta.get_field("title").max_length == TITLE_MAX
    assert Posture._meta.get_field("name").max_length == POSTURE_NAME_MAX
