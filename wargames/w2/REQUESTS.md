# w2: notes on the requests in wargame.json

The requests of w2 came from `cases/corp.yaml`; its comments are kept here, each under the request it
preceded. The document itself is JSON and holds no comments.

## corp-normal-registration

A registration waits on WordPress: 9.9 s and 16.8 s on a freshly built
slot, under 3 s once warm (the WAF access log's request_time,
2026-11-30); 30 s waits out the cold ones too.

## corp-normal-search-careers

Northwind's visitors are job seekers and Korean customers. CRS 4.25.1
serves these at paranoia level 1 and refuses them at a higher level
(measured 2026-11-29 on a local libmodsecurity 3.0.13 with the WAF's CRS):
the careers search from level 2 (942440), the Korean name from level 3
(920272 on the UTF-8 bytes) and the password with & and ! from level 3
(932331).
