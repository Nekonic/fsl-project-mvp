from __future__ import annotations

import copy

WAF_FILES = {"/etc/nginx/modsecurity/crs/crs-setup.conf": "SecAction \"id:900990,phase:1,pass,nolog,setvar:tx.crs_setup_version=4251\"\n"}

ROUND = {
    "problem": {"wargame": "w1", "side": "defence", "title": "Placeholder round",
                "summary": "Placeholder summary", "body": "Placeholder body", "published": False},
    "round": {"time_limit_s": 900, "bot_steps": ["1"], "missions": None},
    "start_posture": {"suricata_rules": "", "waf_files": WAF_FILES},
}


def round_problem(problem: dict | None = None, **setup) -> dict:
    made = copy.deepcopy(ROUND)
    made["problem"].update(problem or {})
    made["round"].update(setup)
    return made
