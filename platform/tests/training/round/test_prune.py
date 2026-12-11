import re
from datetime import timedelta
from io import StringIO
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command
from django.utils import timezone

from tests.training.round.conftest import pvp
from training.models import Allocation, Round, RoundRecord
from training.round.allocation import close_allocation
from training.round import lifecycle as service
from training.round import retention


@pytest.fixture
def allocations(problem):
    now = timezone.now()

    def made(closed):
        return Allocation.objects.create(wargame_id="w1", purpose="round", slot=1, expires_at=now + timedelta(hours=1),
                                    closed=closed).pk

    return {"listed_closed": made(now), "listed_open": made(None), "unlisted_closed": made(now)}


def pruned(*argv) -> str:
    said = StringIO()
    call_command("prune", *argv, stdout=said)
    return said.getvalue()


def test_listed_allocations_go_only_once_closed_and_unlisted_ones_stay(allocations):
    said = pruned("--allocations", str(allocations["listed_closed"]), str(allocations["listed_open"]))

    assert "pruned 1 closed allocation(s)" in said
    assert set(Allocation.objects.values_list("pk", flat=True)) == {allocations["listed_open"], allocations["unlisted_closed"]}


def test_a_dry_run_names_the_allocations_and_deletes_nothing(allocations):
    said = pruned("--allocations", str(allocations["listed_closed"]), "--dry-run")

    assert f"would prune 1 closed allocation(s): [{allocations['listed_closed']}]" in said
    assert Allocation.objects.count() == 3


def test_without_a_list_only_allocations_closed_past_the_retention_go(allocations, settings):
    settings.RETAIN_CLOSED_MINUTES = 0
    Allocation.objects.filter(pk=allocations["unlisted_closed"]).update(closed=timezone.now() - timedelta(minutes=5))

    pruned()

    assert allocations["unlisted_closed"] not in set(Allocation.objects.values_list("pk", flat=True))
    assert allocations["listed_open"] in set(Allocation.objects.values_list("pk", flat=True))


def ended_and_closed(allocation, attacker, defender) -> Round:
    found = service.start_round(pvp(allocation, attacker, defender))
    service.end_round(found, "ended_by_operator")
    close_allocation(allocation)
    return Round.objects.get(pk=found.pk)


def test_an_allocation_closed_inside_the_retention_stays_and_its_score_still_reads(
        as_learner, allocation, learner, other, settings):
    found = ended_and_closed(allocation, other, learner)
    Allocation.objects.filter(pk=allocation.pk).update(
        closed=timezone.now() - timedelta(minutes=settings.RETAIN_CLOSED_MINUTES - 1))

    assert retention.prune() == []

    assert Allocation.objects.filter(pk=allocation.pk).exists() and Round.objects.filter(pk=found.pk).exists()
    assert as_learner.get(f"/api/rounds/{found.pk}/score/").status_code == 200


def test_dropping_a_started_round_with_no_record_keeps_one_marked_incomplete(allocation, learner, other):
    found = ended_and_closed(allocation, other, learner)
    assert found.judged_at is None and not RoundRecord.objects.filter(round_number=found.pk).exists()

    assert retention.drop([allocation.pk]) == [allocation.pk]

    assert not Round.objects.filter(pk=found.pk).exists()
    kept = RoundRecord.objects.get(round_number=found.pk)
    assert kept.incomplete and kept.defence_user == learner and kept.attack_user == other


ROOT = Path(__file__).resolve().parents[4]
PRUNED_BY = {"training/round/reading.py": "read_every_round", "training/management/commands/prune.py": "manage.py prune"}
RETENTION_LINES = {"docs/OPENSTACK.md": ("The store stays small.", "\n\n"),
                   "docs/THREAT-MODEL.md": ("**A closed allocation's rounds last an hour", "- The alerts stay")}


def callers_of_retention() -> set[str]:
    platform = ROOT / "platform"
    return {str(path.relative_to(platform)) for path in platform.rglob("*.py")
            if "tests" not in path.relative_to(platform).parts
            and re.search(r"retention\.(?:prune|drop)\(", path.read_text(encoding="utf-8"))}


@pytest.mark.parametrize("document", sorted(RETENTION_LINES))
def test_the_documents_say_who_prunes_closed_allocations_and_how_long_records_stay(document):
    start, end = RETENTION_LINES[document]
    text = (ROOT / document).read_text(encoding="utf-8")
    begun = text.index(start)
    said = " ".join(text[begun:text.index(end, begun)].split())

    assert callers_of_retention() == set(PRUNED_BY)
    assert [name for name in PRUNED_BY.values() if f"`{name}`" not in said] == [], said
    assert f"{settings.RETAIN_RECORDS_DAYS} days" in said and "new allocation" not in said and "allocation opens" not in said
