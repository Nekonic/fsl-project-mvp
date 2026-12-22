import pytest

from domain.wargames import ids_rule_errors

GOOD = 'alert http $EXTERNAL_NET any -> $HOME_NET any (msg:"probe"; content:"x"; sid:9000001; rev:1;)'
HEADER = "alert tcp any any -> any any"


@pytest.mark.parametrize("rule", [
    GOOD,
    "\n".join(f"{action} tcp any any -> any any (sid:{sid};)" for sid, action in enumerate(
        ("alert", "pass", "drop", "reject", "rejectsrc", "rejectdst", "rejectboth"), 1)),
    r'alert http any any -> any any (msg:"a semicolon\; a quote\" and a backslash\\"; pcre:"/(\x27[\s+]*|\))/i"; nocase; sid: 2 ; )',
    r'alert http any any -> any any (msg:"quoted"; pcre:"/id\x3d["\x27]?[0-9]+/i"; reference:url,a.com/?q="x"; sid:5;)',
    'drop tcp ![10.0.0.0/8, 192.168.0.0/16] [80, 81:90] <> [$HOME_NET, ![10.1.1.1, 10.1.1.2]] !22 (content:!"x"; sid:3;)',
    'alert http1:request_line any any => any any (http.uri; content:"/a"; http.stat_code; content:"200"; sid:4;)',
])
def test_a_rule_in_the_form_suricata_documents_is_kept(rule):
    assert ids_rule_errors(f"# note\n\n{rule}\n", "ids_rules") == []


@pytest.mark.parametrize("rule", [
    GOOD.removesuffix(")"),
    GOOD.replace("rev:1;", "rev:1"),
    GOOD.replace('content:"x";', 'content:"x"'),
    GOOD.replace("sid:9000001;", "sid:9000001"),
    GOOD.replace('content:"x"', 'content:"x'),
    GOOD.replace('"probe"', '"probe; again"'),
    GOOD.replace(" sid:9000001;", ""),
    GOOD.replace("9000001", "many"),
    GOOD.replace("rev:1", "sid:many"),
    GOOD.replace("->", "<-"),
    GOOD.replace(" any (", " ("),
    GOOD.replace("alert", "alret"),
    HEADER,
])
def test_a_rule_out_of_that_form_is_refused_at_the_line_it_starts_on(rule):
    text = f'# note\nalert tcp any any -> any any (msg:"over two \\\nlines"; sid:1;)\n{rule}\n{GOOD}\n'

    [error] = ids_rule_errors(text, "ids_rules")

    assert (error.path, error.code, error.params) == ("ids_rules", "ids_rule_form", (("line", 4),))


@pytest.mark.parametrize("text, line", [
    ("alret tcp any any \\", 1), (f"{GOOD}\n# a note \\\nalret tcp", 3), (f"{HEADER} \\\n# (sid:1;) \\\n(sid:1;)\n", 1)])
def test_a_backslash_carries_a_rule_on_to_the_next_line_but_not_a_note(text, line):
    assert [dict(error.params) for error in ids_rule_errors(text, "ids_rules")] == [{"line": line}]
