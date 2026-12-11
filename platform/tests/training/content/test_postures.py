import pytest

from domain.problems import POSTURE_NAME_MAX
from testing import factories
from tests.shape import refused
from training.models import Posture, Problem


@pytest.fixture
def made(source, as_staff):
    answer = as_staff.post("/api/staff/postures/", factories.posture(), format="json")
    assert answer.status_code == 201, answer.content
    return answer.json()


def test_a_posture_is_stored_with_its_starting_waf_file_text(made, as_staff):
    assert made["waf_files"] == factories.WAF_FILES
    assert as_staff.get(f"/api/staff/postures/{made['id']}/").json() == made
    assert as_staff.get("/api/staff/postures/").json() == [made]


def test_a_posture_is_updated_in_place(made, as_staff):
    files = {"/etc/nginx/modsecurity/crs/crs-setup.conf": "SecRuleEngine DetectionOnly\n",
             "/etc/nginx/defence/http.conf": "limit_req_zone $binary_remote_addr zone=ip:10m rate=5r/s;\n"}
    changed = factories.posture(suricata_rules="alert http any any -> any any (sid:1;)", waf_files=files)

    answer = as_staff.put(f"/api/staff/postures/{made['id']}/", changed, format="json").json()

    assert answer["id"] == made["id"]
    assert answer["waf_files"] == files


@pytest.mark.parametrize("fields, path, code", [
    ({"waf_files": {"/etc/nginx/defence/http.conf": "access_log off;\n"}}, "waf_files./etc/nginx/defence/http.conf",
     "crs_refused"),
    ({"waf_files": {"/etc/nginx/nginx.conf": ""}}, "waf_files./etc/nginx/nginx.conf", "crs_refused"),
    ({"waf_files": ["not", "a", "map"]}, "waf_files", "crs_refused"),
    ({"crs_tuning": {"paranoia": 2}}, "crs_tuning", "unknown_field"),
    ({"wargame": "bank"}, "wargame", "unknown_wargame"),
    ({"name": " "}, "name", "required"),
    ({"suricata_rules": 7}, "suricata_rules", "not_a_text"),
    ({"engine": "ids"}, "engine", "unknown_field"),
])
def test_a_wrong_posture_is_refused_by_path(source, as_staff, fields, path, code):
    refused(as_staff.post("/api/staff/postures/", factories.posture(**fields), format="json"), 400, code, path)


def test_a_posture_name_longer_than_a_posture_keeps_is_refused_on_its_own_and_inside_a_problem(source, as_staff):
    longest = "p" * POSTURE_NAME_MAX
    inside = factories.round_problem()
    inside["start_posture"]["name"] = longest + "p"

    refused(as_staff.post("/api/staff/postures/", factories.posture(name=longest + "p"), format="json"), 400,
            "max_length", "name")
    refused(as_staff.post("/api/staff/problems/", inside, format="json"), 400, "max_length", "start_posture.name")
    assert as_staff.post("/api/staff/postures/", factories.posture(name=longest), format="json").status_code == 201


def test_a_stored_posture_stays_with_its_wargame_and_the_problem_starting_from_it(source, as_staff):
    saved = as_staff.post("/api/staff/problems/", factories.round_problem(), format="json").json()
    problem = Problem.objects.get(pk=saved["problem"]["id"])
    start = problem.start_posture

    refused(as_staff.put(f"/api/staff/postures/{start.pk}/", factories.posture(wargame="w2", name=start.name),
                         format="json"), 400, "invalid", "wargame")

    assert Posture.objects.get(pk=start.pk).wargame_id == "w1"
    assert Problem.objects.get(pk=problem.pk).start_posture_id == start.pk
    assert as_staff.delete("/api/staff/wargames/w2/").status_code == 204


def test_two_postures_of_one_wargame_cannot_share_a_name(made, as_staff):
    refused(as_staff.post("/api/staff/postures/", factories.posture(), format="json"), 400, "name_taken", "name")

    assert as_staff.post("/api/staff/postures/", factories.posture(wargame="w2"), format="json").status_code == 201


def test_an_unknown_posture_is_not_found(source, as_staff):
    refused(as_staff.get("/api/staff/postures/999/"), 404, "unknown_posture")


def test_a_problem_s_round_may_name_a_posture_staff_made_first(made, as_staff):
    document = factories.round_problem(posture="placeholder posture")

    answer = as_staff.post("/api/staff/problems/", document, format="json")

    assert answer.status_code == 201, answer.content
    assert answer.json()["round"]["posture"] == "placeholder posture"


def test_a_learner_is_refused_the_posture_routes(source, as_learner):
    refused(as_learner.get("/api/staff/postures/"), 403, "not_staff")
    refused(as_learner.post("/api/staff/postures/", factories.posture(), format="json"), 403, "not_staff")
