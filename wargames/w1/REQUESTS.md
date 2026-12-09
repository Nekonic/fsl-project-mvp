# w1: notes on the requests in wargame.json

The requests of w1 came from `cases/board.yaml`; its comments are kept here, each under the request it
preceded. The document itself is JSON and holds no comments.

## board-sqli-search

The community board is an ordinary Django site on MySQL. It ships no
challenges and keeps no score, and no case here carries `takes:`. Most of
these attacks fail against the app itself: the ORM parameterises queries and
the templates escape output. The exception is the `?sort=` order_by injection
(CVE-2021-35042), which reaches the raw ORDER BY. board-sqli-orderby-sqlmap
fires sqlmap at the dotted injection point (`posts_post.id*`) with
`--level=5 --risk=3`: sqlmap breaks out of the ORDER BY with `)` and finds the
boolean/time-based blind injection, then dumps auth_user (verified: admin,
jiwoo, minseo). `--answers=crack=N` declines sqlmap's offer to crack the
dumped pbkdf2 hashes, which `--batch` accepts and which never finishes; the
dump took 166 s with no WAF (2026-10-10). `--disable-hashing` did the same but
Ubuntu's sqlmap 1.8.4 on the OpenStack attacker rejects it. `--flush-session`
keeps a cached injection or dump on a persistent attacker from answering a
later run without sending a request. Error-based needs DEBUG, and the
app runs DEBUG=False, so the blind techniques are the ones that work. Submitting the dump to /loot/ is a
separate step, not done by the case.

Benign cases matter as much as the attacks. Without them a rule that blocks
everything scores perfectly. `normal-search-with-apostrophe` is the one that
separates a rule keyed on a quote from one keyed on injection.

## board-sqli-orderby-sqlmap-detect

The first sqlmap run as a learner types it: the injection test
alone, sqlmap's own User-Agent, no dump. CRS 913100 names the scanner.

## board-sqli-orderby-sqlmap-random-agent

The same test with a browser User-Agent: 913100 no longer names the scanner,
and the payloads are the same, so the 942 rules still decide.

## board-sqli-orderby-sqlmap-skip-waf

The dump through an over-broad exclusion: a browser User-Agent, and
trip the XSS and traversal signatures that still cover other parameters.

## board-sqli-orderby-sqlmap-tamper

The same injection with a browser User-Agent and tamper scripts that rewrite
spaces, comparison operators and keyword case: a defence that only matches
sqlmap's own User-Agent or one spelling of the payload lets this one through.
`--skip-heuristics`: the tampered heuristic probe can pass CRS's inbound
rules and reach the board, which answers 500; from paranoia level 2 CRS
950100 and 959100 refuse that response after its headers are sent, nginx
drops the connection, and sqlmap ended "unable to connect" with one request
sent (4 of 10 runs at PL2 on OpenStack, 2026-10-13; 0 of 6 with the flag).

## board-sqli-orderby-sqlmap-versioned

The same injection through sqlmap's tamper scripts written against
ModSecurity: keywords wrapped in MySQL versioned comments (/*!30874AND*/) and
spaces turned into comments. Held at paranoia level 1 (2026-10-13); it is
the unseen variant of the unknown attack.

## board-normal-search-korean

A Korean search, as most of the board's readers type one. CRS blocks it from
paranoia level 3 (920272 and 942460, measured 2026-10-13); levels 1 and 2
serve it.

## board-normal-comment

An ordinary comment in the same request shape as the XSS comment above: a
body rule keyed on the attack stays quiet on it, one keyed on any comment
does not. Both post the comment form as a browser does: the form page's
csrftoken cookie and the form's csrfmiddlewaretoken, form-encoded, so the
board stores the comment instead of refusing it 403.

## board-normal-comment-orm-order

The board's readers are developers; they answer post 16, a member's three
questions about the Django board they are building, with code in the comment. CRS 4.25.1 serves these at paranoia level 1 and refuses
them from level 2 (measured 2026-11-29 on a local libmodsecurity 3.0.13 with
the WAF's CRS): order_by('-created_at') draws 942520, the LEFT JOIN answer
942150, 942370 and 942410, the template tag 941380. A defender who raises the
paranoia level needs an exclusion for the comment body, not a block.

## board-normal-login-jiwoo

Members sign in through the board's own form, as jiwoo and minseo, with the
passwords wargames/w1/image/range/reset sets at every round start: the login
page's csrftoken cookie and the form's csrfmiddlewaretoken, then the POST,
which Django answers 302 to / with a session cookie. The customers' program
follows the redirect with that cookie. A defence on /accounts/login/ (a
limit_req, a deny or a CRS rule) meets these customers.

## board-normal-post-detail

A reader opens a post nobody comments on here: post 3, a study group call.
