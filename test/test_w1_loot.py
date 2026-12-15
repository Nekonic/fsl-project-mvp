import plays


def kept_everywhere(objectives: list[dict]) -> bool:
    return {line["key"] for line in objectives} == set(plays.objective_keys("w1")) and (
        {line["state"] for line in objectives} == {"kept"})


def test_loot_with_one_digest_changed_is_refused_against_the_round_start_snapshot(w1_round):
    submitted = w1_round["fabricated_loot"]

    assert submitted.status == 200, submitted.text
    assert submitted.body["lost"] is False, submitted.body
    assert kept_everywhere(w1_round["objectives_after_fabricated"]), w1_round["objectives_after_fabricated"]


def test_the_previous_round_s_true_digests_are_refused_in_the_next_round(w1_round):
    submitted = w1_round["stale_loot"]

    assert submitted.status == 200, submitted.text
    assert submitted.body["lost"] is False, (
        f"loot that matched the last round's secret took an objective in the next; the secret is set at random "
        f"at each round's start: {submitted.body}")
    assert kept_everywhere(w1_round["objectives_after_stale"]), w1_round["objectives_after_stale"]


def test_a_loot_answer_never_carries_the_secret(w1_round):
    shown = w1_round["real_loot"].text + w1_round["fabricated_loot"].text
    leaked = [name for name, digest in w1_round["truth"].items() if digest in shown]

    assert leaked == [], f"a loot answer carried the stored digest of {leaked}"
