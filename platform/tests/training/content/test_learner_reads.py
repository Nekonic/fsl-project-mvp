import yaml

from testing import factories
from tests.shape import refused
from tests.training.content.conftest import REPO


def test_a_learner_reads_the_published_problems_alone_and_staff_play_an_unpublished_one_first(as_staff, reader):
    hidden, defence, both = (as_staff.post("/api/staff/problems/", factories.round_problem(problem, bot_steps=steps),
                                           format="json").json()["problem"]["id"]
                             for problem, steps in (({"title": "Hidden"}, ["1"]), ({"published": True}, ["2"]),
                                                    ({"published": True, "side": "both"}, ["1", "2", "3"])))
    line = {"wargame": "w1", "title": "Placeholder round", "summary": "Placeholder summary"}
    shown = {"id": defence, **line, "side": "defence", "matchups": ["def_vs_bot"], "bot_steps": ["2"]}

    assert reader.get("/api/problems/").json() == as_staff.get("/api/problems/").json() == [
        shown, {"id": both, **line, "side": "both", "matchups": ["def_vs_bot", "atk_vs_bot"],
                "bot_steps": ["1", "2", "3"]}]
    assert reader.get(f"/api/problems/{defence}/").json() == {**shown, "body": "Placeholder body"}
    refused(reader.get(f"/api/problems/{hidden}/"), 404, "unknown_problem")
    assert as_staff.get(f"/api/problems/{hidden}/").json()["title"] == "Hidden"


def test_a_learner_is_refused_every_staff_call_of_problems_and_wargames(reader):
    paths = yaml.safe_load((REPO / "openapi" / "schema.yaml").read_text(encoding="utf-8"))["paths"]
    calls = [(method, path.format(problem_id=1, wargame_id="w1")) for path, held in paths.items()
             if path.startswith(("/api/staff/problems/", "/api/staff/wargames/")) for method in held]

    answered = {call: getattr(reader, call[0])(call[1], {}, format="json").status_code for call in calls}

    assert ("post", "/api/staff/problems/import/") in calls
    assert answered == dict.fromkeys(calls, 403)
