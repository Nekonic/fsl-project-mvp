from domain.wargames import EXPECT_MAX, TOOL_MAX
from training.models import Action, ToolRun


def test_the_document_checks_refuse_what_an_action_and_a_tool_run_could_not_keep():
    assert Action._meta.get_field("expect").max_length == EXPECT_MAX
    assert ToolRun._meta.get_field("tool").max_length == TOOL_MAX
