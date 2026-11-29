import random
from pathlib import Path

import yaml

from training.traffic import customers

TRAFFIC = Path(__file__).resolve().parents[3] / "wargames" / "board" / "traffic.yaml"


def test_a_comment_goes_only_to_a_post_it_fits():
    declared = customers.checked(yaml.safe_load(TRAFFIC.read_text(encoding="utf-8")))
    persona = {"origin": "kr", "account": None}
    rng = random.Random(7)

    fits = {entry["text"]: {f"/posts/{post}/comments/" for post in entry["posts"]}
            for entries in declared["comments"].values() for entry in entries}

    for action in ("comment", "comment-code"):
        for _ in range(100):
            comment = customers.steps(declared, action, persona, rng)[1]
            assert comment["path"] in fits[comment["form"]["body"]], comment
    assert {customers.steps(declared, "comment-code", persona, rng)[1]["path"] for _ in range(20)} == {
        "/posts/16/comments/"}
