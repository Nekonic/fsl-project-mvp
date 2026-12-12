# 지금 상태

클라우드에서 지금 도는 버전, 확인 결과, 남은 문제를 이 파일에만 적습니다.

- 남은 일 전체: `~/.cache/fsl-work/user-orders.md` (문서에서는 "user-orders #번호"로 부름)
- 지난 배포 기록: `docs/STATE.md`의 "Past deploys" 표
- 결정과 그 이유: `docs/DECISIONS.md` (지금 지키는 규칙은 맨 위)
- 설계: `docs/ARCHITECTURE.md`
- 장애 기록: `docs/TROUBLESHOOTING.md`
- 자세한 변경: `git log`

갱신: 2026-12-12 18:50 (UTC+9)

## 클라우드 현재 상태

range는 학습자 한 명에게 주는 kali, waf, infra, target VM 네 대이고, OpenStack Heat stack 하나로 만듭니다. 두 학습자가 공격과 방어를 나눠 맡는 `pvp` 라운드에서는 둘이 range 하나를 함께 씁니다. 2026-12-09부터 range는 학습자가 워게임을 누를 때 만들고, 반납하면 지웁니다(user-orders #190). 미리 만들어 두는 range는 없습니다. stack 번호(`cr-slot-<n>`)를 slot이라고 부릅니다.

| 항목 | 지금 값 |
|---|---|
| 코드 | `dev` 최신. 누를 때 range를 만듦(user-orders #190). w1, w2 target은 워게임 이미지로 뜨고 워게임의 `reset`, `check` 파일로만 판정함(user-orders #184 P4, P5). P6로 손님이 워게임의 정상 요청을 그대로 보내고(쓰는 요청은 계획마다 한 번, 나머지는 읽기), w2에도 손님이 드나들어 방어자 실수를 셈(user-orders #189). 정상 요청이 없는 워게임은 실수를 세지 않고, 출발지가 다 막히면 바로 끝남(user-orders #187). w1 손님이 jiwoo, minseo로 로그인하고 3번 글을 읽음. `max_ranges`보다 높은 번호에 선 stack도 한도에 셈. P7로 워게임이 저장소의 버전 문서가 됨: w1, w2는 레포의 `wargames/w{1,2}/wargame.json`을 `bin/cloud`가 가져온 버전 1이고, 스태프 API로 만들기, 고치기(기준 revision), 지우기, 내보내기, 가져오기를 함. P8로 워게임 버전은 자기 점검(`staff_wargame_check`)을 통과해야 쓰임: 점검이 그 버전으로 range를 따로 만들어 기준을 줄마다 확인하고 probes를 `/data/probes/<id>/v<n>`에 남긴 뒤 range를 지움. 통과한 버전이 없는 워게임은 문제와 누르기에서 `wargame_not_checked`. w1, w2 버전 1은 12-10 점검으로 통과(w1 19분, w2 3분). 워게임 번호는 워게임마다 붙음(user-orders #191): 새 워게임은 비어 있는 가장 작은 번호를 받고, 문제·라운드에 한 번도 쓰이지 않은 워게임은 지우면 행이 없어져 번호가 다시 빔. P9로 스태프가 워게임마다 작업용 range를 열고(`staff_wargame_range`) 공격 요청이나 정상 요청을 하나씩 보내 봄(`staff_wargame_try`): 응답, 그 요청의 IDS·WAF 알림, 잃은 목표가 돌아옴. 한 range에서 보내 보기는 한 번에 하나(`409 try_running`), 열기나 보내 보기 없이 15분이 지나면 range를 닫음. P10으로 스태프 화면 `워게임 관리`가 생김: 목록(워게임마다 최신 버전과 점검 결과), 편집기(이름, 이미지, 포트, site, 시작 IDS 룰, 목표, 정상 요청, 공격 요청과 `보내 보기`, 샌드박스 미션 단계, 점검 줄). 보내 보기 응답은 알림을 엔진, 룰, signature로 묶고 건수를 붙임. P11로 `docs/WARGAME-GUIDE.md`가 빈 프로젝트에서 학습자가 한 판 하기까지(0-10절) 이어짐: 12-10 그대로 따라 한 실행이 찾은 문서 결함 11건을 고침. 그 실행에서 나온 화면 결함 셋도 고침: 보내 보기가 도는 동안 range 줄이 `반납까지 2분`으로 보이던 것(이제 15분 그대로), 저장 뒤 점검 줄이 앞 버전을 보이던 것, 직접 해보기를 다시 누르면 range를 하나 더 열던 것(이제 열린 그 range로 감). 2026-12-10 18:20-18:33 replace, 2026-12-11 01:14-01:15 refresh로 배포. user-orders #193로 탈취 목표가 털린 시각은 값을 제출한 시각이 아니라 데이터가 나간 시각: 제출한 값을 담은 응답 가운데 가장 이른 것이 끝난 시각(도구 실행은 WAF가 막지 않은 마지막 요청), 그런 응답이 없으면 제출 전 WAF가 403, 429, 503으로 막지 않은 마지막 공격 행동이 끝난 시각, 그것도 없으면 제출 시각. 그 뒤의 `deny`와 WAF 버전은 대응이 아님. 결과 화면에 탈취 시각, 복기에 데이터가 나간 뒤 들어온 차단이 보임. kali는 웹 요청을 프록시 없이 바로 보냄(`cr-kali-bake12`). 2026-12-11 04:33-04:46 replace로 배포. user-orders #195 제로 트러스트 점검의 수정 145건과 그 리뷰가 branch에서 찾은 결함 4건(branch `audit-1211`)을 2026-12-11 22:41-22:43 refresh로 배포함. 그중 w2 target 자체 `check` 수정 셋(승인된 댓글로 바뀐 원래 글을 글 변조로 세지 않음, `users_can_register`가 `1`이 아닌 참 값이어도 셈, binlog 읽기 실패를 변화 없음으로 넘기지 않음)은 w2 이미지를 다시 구워야 반영되므로, 지금 w2 range는 `w2-corp-v2`에 든 옛 check로 판정함. 점검이 결정으로 남긴 두 건을 기록된 규칙대로 고쳐 2026-12-12 17:02-17:04 refresh로 배포함: 봇 라운드의 사람 자리에는 만든 사람만 앉음(user-orders #199, 화면이 학습자에게 자기 이름만 보여 주듯 API로 다른 계정을 넣으면 `400 creator_unseated`). 세 번째 실수가 마지막 출발지가 막힌 시각보다 먼저였으면 그 실수를 마지막 읽기가 처음 셌어도 출발지 소진으로 끝난 라운드를 방어 실패로 바꾸고 남은 목표를 penalty로 적음(user-orders #200) |
| `dev`와 VM | VM은 12-12 17:04 refresh로 user-orders #199, #200 커밋까지의 `dev`를 돌림(그 뒤 `dev`에는 하네스와 문서 커밋만 더함). 봇 동시 실행 한도 `CR_BOT_RUNS_MAX`는 `cr-bots`에서 5. `cr-bots`는 `bots` 망에만 붙어 플랫폼에만 닿고 Elasticsearch, Kibana 이름은 풀리지 않음(12-11 22:44) |
| 플랫폼 VM | stack `cr-platform-b`(12-11 04:46 replace부터), 서버 이름은 `cr-platform`. 보안 업데이트는 매일 05:00(UTC+9)에만 돌고 재부팅하지 않음(`apt-daily.timer`는 mask, 12-11 05:06 확인), 내부 주소 http://192.168.2.247:8000 |
| 미리 만든 range | 0개(`cloud.yaml`의 `compute.pool` w1 0, w2 0). `compute.max_ranges` 4: 번호 1-4. Nova 한도로는 다섯이지만 compute 노드가 다섯 번째를 못 놓음. 플랫폼의 `CR_OPENSTACK_MAX_RANGES=4`(12-10 04:52 `bin/cloud up`) |
| 쓰는 VM | 아무도 range를 열지 않으면 `cr-platform`, `cr-dev` 두 대뿐(12-11 06:40 `openstack server list`). 열린 range마다 VM 네 대. 다섯 개를 한꺼번에 누르면 넷은 201, 하나는 503 `range_quota_full`(12-10 05:19) |
| 누른 뒤 준비까지 | w1 159초, w2 153초(혼자 누름, 12-09). acceptance가 w1 세 개를 한꺼번에 눌렀을 때 319-329초, 네 개는 437-455초. 반납 뒤 VM이 다 지워질 때까지 21초 |
| 역할 이미지 | `cr-kali-bake12`, `cr-waf-bake15`, `cr-infra-bake10` (kali는 12-11 04:46 replace부터, 웹 프록시 서비스와 로그인 셸의 `http_proxy` 없음; infra는 12-10 02:06부터, 손님 프로그램이 라운드의 정상 요청을 받아 prefetch 페이지를 먼저 읽고 보냄). target은 워게임 이미지 `w1-board-v3`(auth-users 경로 없는 게시판), `w2-corp-v2` |
| `pvp` 라운드 시간 | 15분. 코드 기본값이고 VM에서 따로 정하지 않음 |
| 판정 대기 | 라운드가 끝나고 30초 뒤 판정. 코드 기본값 |
| 터미널 시계 | 웹 터미널은 `TZ='<+09>-9'`로 열려 `date`가 `+09`로 찍힘(`platform/vm-terminal.sh`). 학습자 PC에서 ssh로 들어가면 kali는 UTC+9(`Asia/Seoul`), waf와 infra는 UTC로 찍힘(12-05 `date`) |

## 학습자가 공개 주소로 들어오는 길

1. 학습자가 https://fsl.aps.or.kr 에 접속함. 이 도메인은 Cloudflare 프록시를 거침.
2. Cloudflare는 본 웹 서버(aps.or.kr)의 nginx로 보냄. 인증서는 이 nginx에 있음.
3. 본 웹 서버 nginx는 192.168.1.80에서 플랫폼 VM의 8000번으로 평문 HTTP로 넘김.
4. 플랫폼은 192.168.1.80만 믿을 수 있는 프록시로 봄(`cloud.yaml`의 `platform.trusted_proxies`). 그래서 로그인 제한과 주소 차단이 학습자 주소별로 걸림.

공유기 설정 절차는 `docs/OPENSTACK.md` 5.7에 있습니다. 이 절차대로면 공유기가 80과 443은 본 웹 서버로, tcp 2222와 udp 51820-51919는 플랫폼 VM으로 넘깁니다.

12-05 개발 VM 확인 결과:

- `timeout 10 nc -vz fsl.aps.or.kr 2222`는 두 번 모두 10초 안에 연결되지 않았음. 이 이름은 Cloudflare 주소(104.21.68.131, 172.67.195.141)로 풀림.
- 플랫폼 VM과 개발 VM이 인터넷으로 나가는 주소는 203.237.211.217임(`curl https://ifconfig.me`). `timeout 10 nc -vz 203.237.211.217 2222`도 두 번 모두 10초 안에 연결되지 않았음. 이 시험은 안에서 한 것이라, 공유기가 hairpin NAT를 하지 않으면 포트 포워딩이 맞아도 같은 결과가 나옴.
- `nc -vz 192.168.2.247 2222`는 연결되고 `SSH-2.0-OpenSSH_10.0p2`로 답함.
- 플랫폼에 `CR_JUMP_HOST`가 없어서, 접속 화면은 ssh 호스트로 요청의 호스트 이름을 보여 줌. 공개 주소로 들어온 학습자에게는 `fsl.aps.or.kr`임(`training/round/auth.py`의 `with_jump_host`).
- 로그인하지 않고 https://fsl.aps.or.kr/site/999999/board.com/ 을 열면 302의 `Location`이 `http://fsl.aps.or.kr:8000/login/?next=...`임. `curl -m 10 http://fsl.aps.or.kr:8000/login/`은 10초 안에 연결되지 않았음.

계정:

- 가입은 Cloudflare Turnstile을 통과해야 하고, 관리자가 승인해야 로그인됨.
- 누구나 상단 바의 비밀번호 변경에서 비밀번호를 바꿈.
- 스태프는 계정 관리에서 학습자 비밀번호를 초기화함. 임시 비밀번호는 한 번만 보이고, 학습자가 비밀번호를 바꾸기 전까지 다른 기능은 막힘.
- admin 비밀번호는 사용자가 직접 바꿈(user-orders #124).

## 12-02 이후 수정 사항

리뷰 에이전트가 학습자처럼 화면을 돌며 결함을 찾고, 그 결함을 고친 뒤 다음 차수 리뷰를 돌립니다. 16차부터 56차까지의 수정을 화면별로 묶었습니다.

| 화면 | 변경 |
|---|---|
| 결과 화면 | 털린 목표에 "탈취" O와 탐지, 대응 O/X만 보임(털리지 않은 목표는 빈칸). 점수와 난이도는 안 보임 |
| 결과 화면 | 공격 행동은 출발지 IP로 목표에 묶음. 대응 시간은 첫 공격 행동부터 초 단위로 셈 |
| 라운드 시작과 끝 | 시작 버튼을 누른 순간부터 초를 셈. 기권하면 바로 결과 화면으로 감. 판정까지 남은 시간을 보여 줌 |
| range | 학습자는 range를 한 번에 하나만 가짐. 목표를 잃은 range에서는 다음 라운드를 열지 못하고 반납만 함 |
| 복기 | 친 명령 한 줄이 한 행이고, 그 줄이 보낸 요청과 알림이 그 아래에 붙음 |
| 복기 | `deny`와 `limit_req`가 막은 요청을 그 행에 보여 줌. 요청 경로는 디코드해서 보여 줌 |
| WAF와 IDS 룰 | 콘솔의 IDS 룰 패널, WAF 패널, 룰 테스트와 테스트 버튼을 없앰(12-06). 룰은 터미널에서 고침. reload는 nginx와 suricatasc가 찍는 것만 보여 주고, 거부는 limit_req 하한 하나뿐임. 라운드 중에는 룰 테스트 결과를 어디에도 보여 주지 않음 |
| 탈취 데이터 제출 | sqlmap 출력 표, CSV, JSON을 그대로 붙여 넣어도 받음. 판정 기준은 그대로: 라운드 시작 때 저장한 원본과 정확히 일치해야 함 |
| 콘솔 | 첫 화면부터 칸 크기가 고정됨. 코드 글꼴은 JetBrains Mono를 제품에 넣어 씀 |
| 봇 | 거절당한 봇은 다시 시작함. 봇 메모는 복기 행에 붙음. 승인된 학습자는 누구나 봇 라운드를 열 수 있음 |
| 계정 | Turnstile 가입, 비밀번호 변경과 초기화. 비밀번호 해시를 Argon2id로 바꿔 로그인이 빨라짐 |

결함마다 원인과 결정은 `docs/DECISIONS.md`의 해당 날짜 항목에 있습니다.

## 확인 결과

- 2026-12-11 22:30-12-12 00:09 user-orders #195 점검 수정(`audit-1211`) 배포와 라이브 확인. 배포 전 `bin/backup`(ssh)이 `store-20261211T223014+0900.pgdump`(3,153,565바이트)와 `probes-20261211T223014+0900.tar`(58,398,720바이트)를 받고 `backup-safe`에 복사. `dev`가 그대로라 `audit-1211`(153커밋)로 바로 fast-forward하고 push, pre-push `bin/verify --changed` 통과(단위 1,083+841+1,814+623+277, front 587), `images`, `tests` CI 통과. refresh 22:41:44-22:43:18, exit 0(역할 이미지, flavor, 템플릿, `platform.yaml`, `cloud.yaml` 변경 없음, 바뀐 `compose.yaml`은 refresh로 반영). 마이그레이션 `telemetry.0005`, `training.0032`, `training.0033` 적용. `cr-bots`는 `cr_bots` 망에만 있어 `http://platform:8000`은 200, `elasticsearch`는 이름이 풀리지 않음. `cr-platform`의 기본 게이트웨이는 `cr_mgmt`(`gw_priority` 1).
  - 점검 보고서가 live로 확인하라고 남긴 셋을 w1 라운드 1667(slot 4, 공격은 acceptance 도우미가 봇 토큰으로, 방어는 admin)에서 확인함.
  - `board-path-traversal-static`: 선언한 경로는 `/static/admin/%2e%2e%2f%2e%2e%2fetc/passwd`인데 WAF access 로그의 요청 줄은 `GET /static/admin/..%2F..%2Fetc/passwd HTTP/1.1`(404). `requests`가 보내기 전에 `%2e`를 `.`으로 풀고 `%2f`를 대문자로 바꿈. IDS 9000004 `path traversal attempt`와 CRS 930100, 930110, 949110 알림이 붙어 지금 점수에는 영향 없음.
  - 30초 넘게 걸린 요청의 ModSecurity 알림: kali에서 `/search/?q=<script>alert('slow1211')</script>`로 POST 헤더를 보내고 45초 뒤에 본문을 보냄(22:51:23.9-22:52:09.0, 응답 403은 Django CSRF). Elasticsearch에는 CRS 941100, 941110, 941160, 941390 기록이 `@timestamp` 22:51:23(트랜잭션 시작 시각)으로 들어감. 그런데 라운드 알림에는 IDS 9000001, 9000003 두 건만 있고, 라운드를 끝내고 판정한 뒤에도 CRS 알림은 없음. 같은 공격을 바로 보낸 대조 요청(`fast1211`)은 CRS 네 건과 IDS 두 건이 모두 라운드에 붙음. 알림 읽기는 커서보다 30초 앞(`LATE_SECONDS`)까지만 되돌아보므로, 30초 넘게 걸린 요청의 WAF 알림을 놓친다는 점검 결과가 맞음. 고치지 않았고 결정이 필요함.
  - `plays.score`의 300초 한도: WAF 버전 2(`SecRuleEngine On`)가 22:53:46에 적용된 뒤 `board-sqli-union-search`를 보내고 22:54:11에 끝냄. `pending: false` 점수는 끝내고 24.8초 뒤에 옴. 아래 acceptance에서도 300초 한도에 걸린 모듈은 없음.
  - acceptance 33개 모듈을 플랫폼 VM에서 `bin/acceptance --only`로 두 번 돌림. A(15개 모듈, `--workers 3`, 22:43:57-23:20:29): `43 passed, 1 failed, 0 errors, 0 skipped in 2190s across 8 processes`. B(18개 모듈, `--workers 4`, 23:20:46-23:52:53): `54 passed, 0 failed, 0 errors, 0 skipped in 1926s across 9 processes`.
  - A의 실패는 `test_objectives`의 `test_a_breach_is_scored_and_attributed_to_the_attack_that_took_it`(라운드 1677). 목표 셋의 `attributed_marker`가 WAF가 답한 `GET /`(action 7148)가 아니라 그 뒤 403으로 막힌 SQLi case(action 7149)였음. 탈취 시각은 7148의 WAF 로그 시각 23:11:50.358이고, 7149는 82ms 뒤인 23:11:50.440에 시작함. 플랫폼은 서로 다른 시계를 견주느라 손실 뒤 100ms 안에 시작한 행동도 손실 전으로 셈(`CLOCK_SKEW`). 그래서 7149가 마지막 공격 행동이 됨. 점검이 바꾼 코드 때문이 아니라 user-orders #193 드라이버가 두 요청을 바로 이어 보낸 탓이므로, 드라이버가 둘 사이에 1초를 두게 고침. 그 간격을 `CLOCK_SKEW`와 견주는 드라이버 테스트를 먼저 써서 실패를 확인함. push 뒤 `images`, `tests` CI 통과, refresh 23:53:36-23:55:00(exit 0). `test_objectives`만 다시 돌림(23:55:08-00:08:08): `3 passed, 0 failed, 0 errors, 0 skipped in 778s across 1 process`. 다시 돈 라운드 1695에서는 두 요청이 1.2초 떨어짐. 끝난 뒤 00:08 `openstack server list`에 `cr-platform`, `cr-dev`만 있음.
- 2026-12-11 03:37-06:40 user-orders #193 배포와 `cr-kali-bake12`. 배포 전 `bin/backup`(ssh)이 `store-20261211T033745+0900.pgdump`(3,119,643바이트)와 `probes-20261211T033745+0900.tar`(58,398,720바이트)를 받고 `backup-safe`에 복사. `r193`을 `dev`로 fast-forward(pre-push가 같은 트리의 `bin/verify --changed` 통과를 확인), `images`, `tests` CI 통과. 쓰지 않는 `cr-kali-bake9`를 지우고 `dev`에서 `cr-kali-bake12`를 구움(`install.sh` 34.5분, snapshot 9.5분, 12,996,575,232바이트; builder에 `/etc/profile.d/proxy.sh`, 옛 프록시 unit과 프로그램, 라벨 폴더 없음). replace 04:33-04:46(exit 0, stack `cr-platform-b`), `bin/cloud up`(exit 0, 바뀐 줄 없음), `arm.sh`. VM의 `CR_OPENSTACK_IMAGES`가 `kali=cr-kali-bake12`이고 그 뒤 만든 range의 kali VM이 모두 `cr-kali-bake12`. `staff_wargames`에서 w1, w2 모두 `passed_version` 1.
  - 라운드 1629(w1, slot 1): 공격 자리는 acceptance 도우미가 봇 토큰으로, 방어 자리는 admin이 WAF 터미널로 맡음. kali 셸과 로그인 셸 모두 `http_proxy`가 비어 있고, 옛 프록시 unit은 not-found, 8081에 듣는 것 없음. 출발지 5.188.10.189에서 sqlmap(`board-sqli-orderby-sqlmap`)이 04:57:35-05:00:57에 돌며 계정 셋의 해시를 읽음. 실행이 끝난 뒤 WAF 버전 2(그 출발지 `deny`, `SecRuleEngine On`)가 05:01:28에 적용되고, 다음 요청이 05:01:32에 403으로 막혀 출발지가 소진됨. 05:01:45에 해시 셋을 제출해 목표 셋을 모두 잃음: 탐지 O, 대응 X, 탈취 시각(`fell_at`) 05:00:54.379(`timed_by: answer`, WAF가 막지 않은 sqlmap의 마지막 요청), 제출 시각 05:01:45. 복기의 `blocked_after`가 05:01:32의 `deny`(`origin_spent_after_loss`, 버전 2)를 가리킴.
  - acceptance 33개 모듈을 플랫폼 VM에서 `bin/acceptance --only`로 두 번 돌림. 첫 번째(13개 모듈, 04:50-05:39): 40 passed, 1 failed, 1 error. 두 번째(20개 모듈과 `test_bot_rounds`, 05:47-06:30): 54 passed, 1 failed, 4 errors. 실패와 오류는 모두 라운드 시작이 `range_unavailable`, `ground_truth_unavailable`로 거절된 것으로, 바로 15초 안쪽에 `systemd-networkd`가 다시 시작됐음. 원인: replace로 새로 뜬 VM이 05:00 보안 업데이트 창에서 패키지 169개를 올림(05:07-06:09, CPU 25.8분). `systemd-networkd`가 05:19:42, 05:20:31, 05:25:30, 05:30:59, 05:54:15에, `ssh`가 05:31, 05:32, 05:55, 06:08에 다시 시작되며 range VM으로 가는 ssh가 끊김(DECISIONS 2026-12-10 「Platform VM updates run in a nightly window」와 같은 원인). 업데이트가 끝난 뒤 `test_bot_rounds`, `test_defence_shell` 을 다시 돌려 7 passed, 0 failed(06:31-06:39). 업데이트가 `/var/run/reboot-required`를 남겼고 VM은 재부팅하지 않음.
- 2026-12-10 23:49-12-11 00:52 `r184-p11`(user-orders #184 P11) 가이드 E2E: `docs/WARGAME-GUIDE.md`를 0절부터 10절까지 차례로 따라 함. 앞부분에서 w1, w2를 화면에 새 워게임으로 다시 넣어 보고(w3, w4로 저장, 내보내기 뒤 지움), 셋째 워게임(나 방식, 443)을 빈 작업용 VM에서 만들어 한 판까지 하고 지움. 걸린 시간: 0-1절 3분(작업용 VM ACTIVE, `HTTP/2`), 2.4절 apt update 23초·설치 3분 31초·pip부터 seed 64초, 4.3절 reset 1.8초, 5절 재부팅 userspace 23.2초, 6절 이미지 `w3-board-v1` 2분 5초(3.33 GB, min_disk 30 = flavor 30), 7절 작성용 range 약 234초 뒤 준비·정상 요청 셋 O(각 18초쯤)·sqlmap 172초에 목표 셋 탈취(WAF 알림 14,213건, IDS 0건), 8절 점검 306초에 `버전 2 점검 통과`(모든 줄 O), 9절 문제 71과 직접 해보기 range 128초 뒤 준비, 라운드 1628(15분, 시간 종료, admin 방어, 1단계 공격 봇): 게시판 계정 일부 탈취 O, 탐지 O, 대응 X, 나머지 둘은 털리지 않음, 9.3절 `remove_scratch_wargame w3`.
  - 찾은 문서 결함 11건(0.2절 네트워크 이름, 3절 없는 회원가입, 5절 확인 순서와 `head -4`, 7.5절 답이 편집기를 떠나면 사라짐, 8절 정상 요청 줄의 `기대 200`, 9.2절 range URL·화면을 열어 둘 것·`crs-setup.conf` 경로와 sudo, 9.3절 `삭제 확인`, 2.4절 낡은 문장)은 `r184-p11b`에서 고침. 화면 결함 셋(보내 보기 중 `반납까지 2분`, 저장 뒤 점검 줄의 앞 버전, 직접 해보기가 range를 하나 더 엶)은 코드로 고치고 테스트를 먼저 실패시킨 뒤 통과시킴.
  - 대응 X의 이유: WAF 버전의 replay는 도구 요청을 다시 보내지 않으므로(DECISIONS 2026-12-10 「A check reads a tool attack's WAF alerts live」), 공격이 sqlmap 실행뿐인 목표는 출발지 IP의 `deny`로만 대응 O가 됨. `SecRuleEngine On`(00:35:50 적용)이 탈취 데이터 제출(00:36:47)보다 앞섰고 봇의 두 번째 sqlmap 2,065건을 다 막았지만 대응 X. 가이드 9.2절과 10절에 적음. WAF 버전이 도구 공격을 실제로 막은 것을 대응으로 셀지는 사용자 결정으로 남음.
  - 정리 확인(12-11 01:20 무렵): `openstack server list`에 `cr-platform`, `cr-dev`만, `openstack image list`에 `w3-` 이미지 0개, keypair `cr-platform dba-key fsl-claude`, `build` 보안 그룹 0개, floating IP .247과 .241만, `staff_wargames`(지운 것 포함)에 w1, w2만, `/data/probes`에 w1, w2만.
- 2026-12-11 01:09-01:20 `r184-p11b` 배포와 라이브 확인: 위 문서 결함과 화면 결함 셋의 수정. `bin/verify --changed` 통과(단위 1,273+175+177+143, front 566). 배포 전 `bin/backup`(ssh)이 `store-20261211T011107+0900.pgdump`(3,117,884바이트, 워게임 버전 2, 문제 25)와 `probes-20261211T011107+0900.tar`(58,398,720바이트)를 받고 `~/.cache/fsl-work/backup-safe/`에 복사함. `dev`를 fast-forward로 push(pre-push `bin/verify --changed` 통과), `images`, `tests` CI 통과. refresh 01:14:20-01:15:35, exit 0(역할 이미지, flavor, 템플릿, `cloud.yaml` 변경 없음).
  - 보내 보기 중 반납 시간: w1 작성용 range(allocation 1604)가 144초 뒤 준비, 정상 요청 보내 보기 25초 동안 4초마다 읽은 남은 시간이 896, 892, 888, 884, 879, 896초(고치기 전에는 120초 이하), 답이 온 뒤 896초, 닫기 204.
  - 저장 뒤 점검 줄: 새 워게임(w3)을 저장하면 `버전 1 점검 전`, 목표 이름을 고쳐 저장하자 PUT 200 뒤 131 ms에 새로고침 없이 `버전 2 점검 전`. 이름만 고친 저장은 버전을 만들지 않아 `버전 1`이 그대로임. w3은 삭제 확인으로 지움(204), 지운 것 포함 목록에 w1, w2만.
  - 직접 해보기: 문제 17에서 첫 누름이 `POST /api/allocations/`로 allocation 1605를 열고 `/allocations/1605?problem=17`로 감. 편집기로 돌아가 다시 누르자 POST 없이 같은 `/allocations/1605?problem=17`로 감. 반납 확인으로 닫음(200). 끝난 뒤 `openstack server list`에 `cr-platform`, `cr-dev`만.
- 2026-12-10 17:45-19:50 `r184-p10`(user-orders #184 P10, #188) 배포와 라이브 확인: 스태프 화면 `워게임 관리`와 리뷰에서 나온 결함 11건의 수정. 배포 전 `bin/backup`(ssh)이 `store-20261210T174543+0900.pgdump`(3,057,058바이트, 사용자 8, 워게임 2, 문제 25)와 `probes-20261210T174543+0900.tar`(58,398,720바이트)를 받고 `~/.cache/fsl-work/backup-safe/`에 복사함. `dev`를 fast-forward로 push(pre-push `bin/verify --changed` 통과).
  - 첫 push의 `images` CI가 플랫폼 이미지에서 실패함: `front/mock/fixtures/staff-wargames.ts`가 `wargames/w1/wargame.json`, `wargames/w2/wargame.json`을 import하는데 Dockerfile의 node 단계에 그 파일이 없어 `tsc`가 TS2307. `bin/verify`는 저장소 전체에서 빌드해서 못 잡음. node 단계가 두 문서를 복사하고 `images.yml`의 sources에 넣음. `front/`가 node 단계에 없는 파일을 import하면 실패하는 테스트를 더함. 다시 push한 뒤 `images` 통과, `tests`는 `test_bots.py`의 `test_a_session_left_refused_by_a_safeguard_stop_is_replaced_by_a_fresh_one_that_writes_the_closing`이 한 번 실패하고 다시 돌려 통과(이 변경과 상관없는 테스트, 개발 VM에서 여섯 번 모두 통과).
  - `deploy/openstack/platform.yaml`(보안 업데이트 시간, 12-10 16:23 커밋)이 VM을 만든 뒤에 바뀌어 replace로 배포함. 첫 replace(18:01-18:13)는 새 VM에 저장소를 되살린 뒤 probes에서 실패함(`tar: This does not look like a tar archive`). 재구축 스크립트가 floating IP를 옛 VM에 돌려주고 `platform`, `refill`을 다시 켠 뒤 새 stack을 지움. 옛 VM의 저장소는 건드리지 않음. 원인: `bash -s`는 읽은 줄을 바로 실행하므로, `tar -xf -`가 돌 때 그 뒤 세 줄이 아직 stdin에 남아 tar가 그 줄부터 읽음. 저장소 복원 프로그램은 `{ ... }` 한 덩어리라 괜찮았음. `bin/backup`의 probes 복원 프로그램도 한 덩어리로 바꾸고, 실제 `bash -s`로 돌리는 테스트를 더함(고치기 전 같은 tar 메시지로 실패). P8 뒤 첫 replace라 이 경로가 라이브로 돈 적이 없었음.
  - 두 번째 replace(18:20:24-18:33:02, exit 0), `bin/cloud up`(18:33:10-18:33:35, exit 0, 지은 stack 없음), `arm.sh`. 새 VM의 호스트 키는 `openstack console log show cr-platform`의 cloud-init 지문(ED25519 `SHA256:hk4SurJQ0dbaMjC+gFGxdsWoaZ9l1XeipTt7VX1q730`)과 맞춰 `known_hosts`에 넣음. `/data/probes/w1/v1` 61개, `/data/probes/w2/v1` 31개 파일이 되살아남. `apt-daily.timer`는 `masked`, `apt-daily-upgrade.timer` 다음 실행 05:00(UTC+9), `Automatic-Reboot "false"`. `CR_OPENSTACK_MAX_RANGES=4`, `cr-bots`의 `CR_BOT_RUNS_MAX=5`. `staff_wargames`에 w1, w2 버전 1이 둘 다 `passed`.
  - 브라우저로 admin 확인(18:34-18:38): `/staff/wargames`에 `w1 커뮤니티 게시판`, `w2 기업 사이트`가 `버전 1 점검 통과`로 보임. w2 편집기에서 정상 요청 `메인 페이지 접속`의 보내 보기가 range를 열고(allocation 1530, 18:34:56 POST 201) 만들어진 뒤 보냄: 누르고 174초 뒤 응답 코드 200, 기대 응답 O, 알림 0건(알림 기다림 15.3초). 공격 요청 `회원가입 요청에 관리자 권한을 끼워 넣는 권한 상승`은 18초에 응답 코드 302, 알림 1건(IDS 9000201 `WordPress privilege escalation - wp_capabilities[administrator] ...` 1건, 응답 421바이트), 탈취된 목표 `무단 관리자 계정 생성`. `반납`이 DELETE 204, 줄이 `range 반납됨`으로 바뀜. 18:38:22 `openstack server list`에 `cr-platform`, `cr-dev`만 있음. w1, w2는 저장하지 않음.
  - 보내 보기를 누르고 range POST가 답하기까지 7초 동안 range 줄에 `range 열기` 버튼만 보임. range가 만들어지는 동안 화면이 3초마다 GET을 두 번 보냄(3분 동안 102번).
  - acceptance 33개 모듈 전부(`bin/verify --changed`가 고른 것)를 플랫폼 VM에서 `bin/acceptance --only --workers 4`로 두 번 차례로 돌림. 15개 모듈(18:38-19:11): `43 passed, 0 failed, 0 errors, 0 skipped in 1951s across 10 processes`. 18개 모듈(19:11-19:49): `55 passed, 0 failed, 0 errors, 0 skipped in 2282s across 10 processes`. 합쳐 98개 통과. 끝난 뒤 19:49:54 `openstack server list`에 `cr-platform`, `cr-dev`만 있음.
- 2026-12-10 14:05-16:16 `r184-p9`(user-orders #184 P9) 배포와 라이브 확인: 스태프가 워게임의 작업용 range를 열고(`staff_wargame_range` POST, GET, DELETE) 공격 요청이나 정상 요청을 하나 보내 봄(`staff_wargame_try`). 한 range에서 보내 보기는 한 번에 하나(다른 것은 `409 try_running`), GET은 range가 만들어지는 동안만 시간을 늘리고, 열기나 보내 보기 없이 15분이면 닫음. 보내 보기는 끝나기 전에 heartbeat를 멈춘 뒤 시간을 늘림. 배포 전 `bin/backup`(ssh)이 `store-20261210T140526+0900.pgdump`(3,320,258바이트)와 `probes-20261210T140526+0900.tar`(58,398,720바이트)를 받고 `~/.cache/fsl-work/backup-safe/`에 복사함. 개발 VM의 `~/.ssh/known_hosts`에 12-10 04:51 replace 전 플랫폼 VM의 키가 남아 있어, `openstack console log show cr-platform`의 cloud-init 지문(ED25519 `SHA256:3VUB8MuqwGLvUF7Hiv/16VUBhIhevQE6o5fGMJ/L2sc`)과 맞는 키로 바꾼 뒤 백업함. `dev`를 fast-forward로 push(pre-push: 같은 트리가 이미 `bin/verify --changed` 통과), `images`, `tests` CI 통과. 역할 이미지, flavor, stack 템플릿, `cloud.yaml`이 바뀌지 않아 refresh(14:10:31-14:11:48, exit 0, "refreshed ... in 60s"). `staff_wargames`에 w1, w2 버전 1이 둘 다 `check_state: passed`.
  - `bin/acceptance --only test_wargame_try`(14:12-14:15): `1 passed, 0 failed, 0 errors, 0 skipped in 196s across 1 process`.
  - w1 손으로 보내 보기(`bots/rest.py`, admin): `staff_wargame_range` 201(allocation 1488, 14:16:19), 150초 뒤 `ready`. 정상 요청 `board-normal-post-detail`은 21.4초에 `status` 200, `answered: true`, 알림 0개, 알림 기다림 15.3초(알림이 없어 상한 15초까지 기다림), 잃은 목표 없음. 공격 요청 `board-sqli-orderby-sqlmap`은 205.2초(sqlmap이 admin, jiwoo, minseo의 해시를 덤프), 알림 16,204개(IDS 2,082개: `SQLi attempt - URI` 2,080, `XSS attempt - script tag or event handler` 1, `path traversal attempt` 1; 나머지는 WAF로 `Found User-Agent associated with security scanner` 2,200, `SQL Injection Attack Detected via libinjection` 2,182 등), 알림 기다림 5.6초, 잃은 목표 셋(게시판 계정 일부 탈취, 게시판 관리자 계정 탈취, 게시판 전체 계정 탈취), `judge_error` 없음. 닫기 204, 그 뒤 GET `closed`. 14:22:58 `openstack server list`에 `cr-platform`, `cr-dev`만 있음.
  - 보내 보기 응답은 알림을 묶지 않고 한 건씩 모두 담아, sqlmap 한 번에 16,204개가 한 응답에 들어감. P10에서 알림을 엔진, 룰, signature로 묶어 건수를 붙이게 바꿈.
  - 나머지 32개 모듈을 플랫폼 VM에서 `bin/acceptance --only --workers 4`로 차례로 돌림(처음에 개발 VM에서 돌렸더니 `docker exec cr-platform`이 없어 중단함). 14개 모듈(14:49-15:23): `50 passed, 0 failed, 0 errors, 0 skipped in 2044s across 4 processes`. 18개 모듈(15:24-16:04): `37 passed, 0 failed, 10 errors, 0 skipped in 2406s across 12 processes`. 오류 난 `test_corp_authz`, `test_origins`, `test_tool_cases`, `test_pvp`만 다시 돌림(16:04-16:16): `10 passed, 0 failed, 0 errors, 0 skipped in 677s across 3 processes`. 합쳐 97개 통과. 끝난 뒤 `openstack server list`에 `cr-platform`, `cr-dev`만 있음.
  - 오류 10개의 원인: 플랫폼 VM의 `unattended-upgrades`가 15:26(UTC+9)부터 systemd, openssh, libc 등 167개 패키지를 올리면서 15:30:05와 15:55:44(UTC+9)에 `systemd-networkd`를 다시 시작함. 그 순간 range VM에 붙어 있던 ssh가 끊겨 라운드 1543의 `/opt/range/check`가 `never reported the command finishing`, 라운드 1552, 1553의 시작이 503(`range_unavailable`, `ground_truth_unavailable`), allocation 1522가 `range_build_failed`로 끝남. 16:12-16:14에는 openssh 업그레이드로 플랫폼 VM의 22번이 잠깐 `Connection refused`. 플랫폼 VM은 `unattended-upgrades`와 `apt-daily-upgrade.timer`가 켜져 있음(`systemctl is-enabled`가 둘 다 `enabled`). P9와는 상관없는 운영 문제이고 고치지 않았음.

- 2026-12-10 13:29-13:40 `r191`(user-orders #191) 배포와 라이브 확인: 문제·라운드 기록·라운드용 할당이 한 번도 없던 워게임은 지우면 버전, 닫힌 점검 할당, posture, `/data/probes/<id>/`와 함께 행이 없어지고 그 번호가 다시 빔. 새 워게임은 비어 있는 가장 작은 번호를 받고, 만들 때 그 번호의 `/data/probes/<id>/`에 남은 폴더를 지움. 마이그레이션 0030이 이미 지운 워게임 가운데 같은 조건인 것을 지움. 배포 전 `bin/backup`(ssh)이 `store-20261210T132917+0900.pgdump`(7,048,944바이트)와 `probes-20261210T132917+0900.tar`(58,398,720바이트)를 받고 `~/.cache/fsl-work/backup-safe/`에 복사함. 그때 지운 w3(커뮤니티 게시판, 12-09 22:51 UTC 지움)에는 문제, 라운드 기록, 할당, posture가 없었고 `/data/probes/w3`도 없었음. `dev`를 fast-forward로 push(pre-push `bin/verify --changed` 통과), `images` CI 통과. 역할 이미지, flavor, stack 템플릿, `cloud.yaml`이 바뀌지 않아 refresh(13:31:05-13:32:17, exit 0, 57초).
  - 마이그레이션: 컨테이너 로그에 `Applying training.0030_unused_deleted_wargames_removed... OK`. `staff_wargames`(지운 것 포함)에 w1, w2만 있음.
  - 번호 돌려받기: w2를 내보낸 문서로 `staff_wargame_create` 201 → w3, `staff_wargame_delete w3` 204, 지운 것 포함 목록에 w1, w2만. 한 번 더 만들어도 201 → w3, 지우기 204, 목록에 w1, w2만. 끝난 뒤 저장소의 `training_wargame`에 w1, w2만 있고 w3의 버전·할당 행은 0개, `/data/probes`에는 w1, w2만 있음.
  - acceptance는 돌리지 않음: `bin/verify --changed origin/dev`가 32개 모듈 전부를 골랐고, 바뀐 것은 저장소 쪽(워게임 지우기와 번호)뿐임.

- 2026-12-10 07:40-09:13 `r184-p7`(user-orders #184 P7) 배포와 라이브 확인: 워게임을 저장소의 버전 문서로 옮김(마이그레이션 0028), 스태프 워게임 API, 가져오기가 revision을 올림, 스태프가 워게임을 다 지운 저장소에는 예제를 다시 넣지 않음, 지우기와 range 열기·문제 저장이 워게임 행을 잠금. 배포 전 `bin/backup`(ssh로 VM 저장소에 붙음)이 `store-20261210T074008+0900.pgdump`(2,963,550바이트, 사용자 7, 문제 25)를 받고 `~/.cache/fsl-work/backup-safe/`에 복사함. `dev`를 fast-forward로 push(pre-push `bin/verify --changed` 통과), `images`, `tests` CI 통과. 역할 이미지, flavor, stack 템플릿, `cloud.yaml`이 바뀌지 않아 refresh(07:50-07:51, exit 0, 63초).
  - 마이그레이션: 컨테이너 로그에 `Applying training.0028_wargame_versions... OK`. refresh가 "imported the example wargames into a store that held none: w1, w2"를 찍고, `staff_wargames`에 w1 커뮤니티 게시판, w2 기업 사이트가 둘 다 revision 2, 버전 1(`passed`, `passed_by: import`).
  - 지난 라운드 기록: 배포 전에 고른 기록 1348(라운드 1370, w1), 1265(라운드 1287, w2), 1434(라운드 1455, w1)를 `record_read`로 읽은 score와 debrief의 md5가 배포 뒤에도 같음(admin, `r49-newcomer` 둘 다 200, 남의 기록 1434는 `r49-newcomer`에게 그대로 403).
  - 내보내기와 가져오기: `staff_wargame_export w1`(200)을 `staff_wargame_import`로 넣으니 201로 w3이 생기고, w3을 내보낸 문서와 이름·설명이 w1과 같음. `staff_wargame_delete w3` 204, 그 뒤 `staff_wargame w3` 404, 학습자 목록에는 w1, w2만. 그때 규칙으로는 번호를 다시 쓰지 않아 w3이 지운 행으로 남았고, 이 행은 12-10 13:32 배포의 마이그레이션 0030이 지움(아래).
  - `r49-newcomer`로 누름: w1 allocation 1413이 151초 만에 준비, w2 allocation 1414가 160초 만에 준비, 둘 다 반납 200.
  - acceptance 32개 모듈을 플랫폼 VM에서 `bin/acceptance --only --workers 4`로 두 번 차례로 돌림: 14개 모듈 55개 통과, 실패 0(07:57-08:39, 2500초); 18개 모듈 42개 통과, 실패 0(08:39-09:12, 2008초). 합쳐 97개 통과. 끝난 뒤 `openstack server list`에 `cr-platform`, `cr-dev`만 있음.
- 2026-12-10 04:22-06:29 `r184-p6b` 배포와 라이브 확인: w1 손님 로그인 정상 요청 둘과 3번 글 읽기, `max_ranges`보다 높은 번호의 stack을 한도에 세는 수정, `max_ranges` 4. `dev` push 뒤 `images`, `tests` CI 통과. `cloud.yaml`의 `max_ranges`가 바뀌어 replace(04:39-04:51, exit 0), `bin/cloud up`(exit 0, 지은 stack 없음), `arm.sh`. 플랫폼 컨테이너의 `CR_OPENSTACK_MAX_RANGES`가 4.
  - `bin/record-probes w1`(04:52-05:12): 24/24 녹음, 새 probe 셋(`board-normal-login-jiwoo`, `board-normal-login-minseo`는 `POST /accounts/login/` 302, `board-normal-post-detail`은 `GET /posts/3/` 200)을 `dev`에 커밋하고 05:17-05:18 refresh.
  - w1 라운드 1429(admin 방어, slot 2, 15분): infra의 `/var/lib/cr-users/records.jsonl`에 `board-normal-login-jiwoo`의 `POST /accounts/login/` 302(106.128.0.29)와 `/`로의 redirect 200이 남음. WAF access log에는 손님 주소 79.192.0.251, 88.0.0.55의 `POST /accounts/login/` 302도 1분 남짓마다 찍힘(플랫폼이 정상 요청을 돌려 보내는 것). `/accounts/login/`을 막는 WAF 버전(2번)을 올리자 실수 하나(`customer_refused`, 88.0.0.55, 남은 기회 3에서 2).
  - 한도: w1을 한꺼번에 다섯 번 누르니 slot 1-4는 201, 하나는 503 `range_quota_full`.
  - acceptance 32개 모듈을 플랫폼 VM에서 `bin/acceptance --only`로 두 번에 나눠 함께 돌림: 14개 모듈 51개 통과, 실패 0(`--workers 4`, 05:19-05:57); 18개 모듈 46개 통과, 실패 0(`--workers 3`, 05:40-06:29). 끝난 뒤 `openstack server list`에 `cr-platform`, `cr-dev`만 있음.
- 2026-12-10 01:40-03:54 user-orders #184 P6, #187, #189 배포와 라이브 확인. `r184-p6`에서 `cr-infra-bake10`을 구움(`install.sh` 2분 23초, 스냅샷 1분 34초, 3,078,488,064바이트). `dev` push 뒤 `images`, `tests` CI 통과. replace(01:54-02:06, exit 0), `bin/cloud up`(exit 0, 지은 stack 없음), `arm.sh`. 플랫폼의 `CR_OPENSTACK_IMAGES`가 `infra=cr-infra-bake10`, 마이그레이션 0026, 0027 적용.
  - w2 라운드 1398(admin 방어, slot 1): 손님 주소에서 `corp-normal-*` 요청이 WAF access log에 찍힘(`GET /wp-login.php?action=register` 302, `GET /register/` 200, `GET /?s=...` 200, `POST /register/` 첫 회 302). infra의 `/var/lib/cr-users/records.jsonl`에 `action`이 `corp-normal-registration-page`, `corp-normal-search-careers` 같은 case 이름으로 남음. `/wp-login.php`를 막는 WAF 버전(2번)을 올리자 손님 요청이 403을 받고 실수 하나가 셈(`customer_refused`, 175.192.0.169, 남은 기회 3에서 2).
  - w1 라운드 1397(slot 2): 손님이 `/posts/7/`, `/posts/16/`을 읽고 댓글을 씀(`POST /posts/7/comments/` 302). `/posts/7/`을 막는 버전에서 실수 하나(175.192.0.196, 73.0.0.13).
  - acceptance 32개 모듈을 플랫폼 VM에서 `bin/acceptance --only`로 두 번 돌림. 첫 번째(14개 모듈, 02:30-03:06): 44개 통과, 1개 실패. 실패는 `test_bot_rounds`가 range 다섯 개를 한꺼번에 누를 때 slot 5가 `No valid host was found`로 못 만들어진 것. 두 번째(나머지 18개 모듈과 `test_bot_rounds`, `--workers 4`, 03:07-03:37): 54개 통과, 1개 실패. 실패는 `test_range_isolation`의 refill 검사로, 반납하면 range를 지우는 #190 이후 오지 않는 refill을 기다렸음. 다음 allocation의 WAF를 보도록 고쳐 refresh(03:44-03:45) 뒤 그 모듈만 다시 돌려 12개 통과.
  - w2의 회원가입 정상 요청은 아이디가 고정이라 첫 회만 가입되고(302), 1분마다 다시 보내는 것은 사이트가 200 오류 페이지로 돌려보냄. WAF가 막은 것이 아니므로 실수가 아님.
- 2026-12-09 23:42-12-10 00:53 user-orders #184 P5 배포와 라이브 확인. `w1-board-v3`를 `docs/WARGAME-GUIDE.md` 0-6단계대로 구움(작업용 VM에서 `/internal/auth-users`가 404, reset이 `3 ['admin', 'jiwoo', 'minseo']`과 서로 다른 해시 두 줄, 재부팅 뒤 `board-up.service`까지 52초, 스냅샷 2분 50초, 4,411,031,552바이트). w2 이미지는 바뀐 것이 없어 그대로 둠. `cr-waf-bake15`는 `install.sh` 12분 39초, 스냅샷 2분, 4,063,821,824바이트. `dev` push 뒤 `images`, `tests` CI 통과. replace(00:06-00:18, exit 0), 이어 `bin/cloud up`(exit 0, 지은 stack 없음), `arm.sh`로 봇 토큰을 넣고 `cr-bots`를 다시 시작. 플랫폼의 `CR_OPENSTACK_IMAGES`가 `waf=cr-waf-bake15`. acceptance를 플랫폼 VM에서 `bin/acceptance --only`로 두 번 돌림: `test_board_loot`, `test_board_exfil`, `test_objectives`, `test_judge_isolation` 14개 통과, 실패 0, 19분 15초. `test_corp_authz`, `test_bot_rounds`, `test_topology` 7개 통과, 실패 0, 13분 32초. `test_board_exfil`이 range 안팎에서 `/internal/auth-users` 404를 확인함. 끝난 뒤 `openstack server list`에 `cr-platform`, `cr-dev`만 있음.
- 2026-12-09 21:01-22:10 user-orders #184 P4, #190 배포와 라이브 확인, `r49-newcomer`. `compute.pool`을 w1 0, w2 0으로 바꾸고 replace(21:01-21:14, exit 0), 이어 `bin/cloud up`(exit 0, "compute.pool keeps no range ready"). `openstack server list`에 `cr-slot-*` VM이 없고 `cr-platform`, `cr-dev`만 있음. w1을 누름(allocation 1320): 21:15:19 누름, `allocation_open` 201(`ready: false`, slot 1), target VM 생성 21:15:35, 21:17:58 `ready`(159초). def_vs_bot 라운드 1370(문제 17): 공격 봇 1단계가 SQL 인젝션 case 하나를 보내 WAF 알림 넷(CRS libinjection, 949110 등)과 IDS `SQLi attempt - URI` 알림이 옴, 방어 기권 뒤 판정에서 잃은 목표 없음, 실수 0. 반납 21:32:34, 21초 뒤 `cr-slot-*` VM 없음. w2를 누름(allocation 1321): 21:45:34 누름, 21:48:06 `ready`(153초), 반납 21초 뒤 VM 없음. replace 뒤 `/opt/cr/claude-oauth-token`이 0바이트여서 봇 실행이 13분 `queued`로 남음: `arm.sh`로 토큰을 넣고 `cr-bots`를 다시 시작한 뒤 바로 claim함(launcher는 시작할 때만 토큰을 읽음).
- 같은 날 21:49-22:36 acceptance를 플랫폼 VM에서 `bin/acceptance --only`로 두 번 돌림. 미리 만든 range가 없어 모듈마다 range를 눌러 만듦. 첫 번째(`test_acceptance`, `test_objectives`, `test_board_loot`, `test_board_exfil`, `test_judge_isolation`, `test_concurrent_rounds`): 25개 통과, 실패 0, 29분. 처음 세 개를 한꺼번에 눌러 319-329초 기다렸고, 그 뒤 하나씩 누른 range는 156-202초. 두 번째(`test_corp_authz`, `test_bot_rounds`, `test_score_reveal`): 11개 통과, 실패 0, 18분. 처음 네 개(w2 둘, w1 둘)를 한꺼번에 눌러 437-455초 기다림. 끝난 뒤 `cr-slot-*` VM 없음, `bin/facts` 22:37에 번호 1-5 모두 free, refill idle.
- 2026-12-08 18:33-19:33 시큐어 코딩 수정(user-orders #181) 라이브 확인, `r49-newcomer`. refresh 뒤 라운드 1323(w1 샌드박스, range 1273): 로그인 첫 시도 200, Kali 터미널에서 Ctrl-b `:new-window`는 bash의 `:new-window: command not found`, Ctrl-b `c`/`s`도 셸로 들어감, `TMUX` 빈 값, 호스트 kali, 새로고침 뒤 앞의 출력이 남음, WAF `sudo nginx -s reload`는 nginx 출력만. 19:07 `--replace`가 give-back의 `server add port`에서 Nova 504로 멈추고 기존 플랫폼 VM이 SHUTOFF로 남음(약 10분 접속 불가): VM 시작, 관리 포트 다시 붙임, `docker compose up -d`, 반쯤 만든 stack `cr-platform` 삭제로 복구, 계정 7개·기록 1111개 그대로. `/opt/cr/openstack.env`의 waf 이미지를 `cr-waf-bake14`로 바꾸고 `bin/cloud up`으로 slot 네 개를 다시 만듦. 라운드 1324(range 1274): `"limit_req" zone=slow;`(1r/m)와 따옴표 없는 형태 모두 하한 rate=90r/m burst=4로 거부, 남은 기회 3/3, 하한에 맞춘 limit은 적용됨. 스크린샷은 `~/.cache/fsl-work/fix-1208/secure-live/`.
- 2026-12-07 19:46-21:23 레드팀 미션(user-orders #170), 샌드박스 콘솔 합치기(#171), WAF 감사 기록(#172) 라이브 확인, `r49-newcomer`. w1 range 1236. def_vs_bot 라운드 1284: 블루팀 콘솔에 오른쪽 칸이 없고, 왼쪽 아래 메모에 문제 제목과 요약, 본문 보기로 본문 전체, ×로 닫힘. Kibana, 구성도, 터미널 어디에도 목표 이름이 없음(판정 규칙 문장의 "목표"만 있음). atk_vs_bot 라운드 1285: 메모는 목표 셋만 보이고 단계 묶음이 없음, 닫으면 버튼 옆에 `0 / 3`. kali에서 curl 200을 보낸 뒤에도 `attack_state.missions`는 목표 셋뿐. 샌드박스 라운드 1286: 머리줄에 콘솔 전환 버튼이 없고 경로 이름이 `콘솔`, 레일은 블루팀(Kibana, 구성도, 터미널)이 위, 구분선 아래 레드팀(Kali, 사이트, 출발지 IP, 탈취 데이터). curl과 nmap 뒤 단계 1, 2가 초록 체크, 3-5와 목표 셋은 열린 채. Kibana로 바꾸면 메모가 워게임 설명으로 바뀌고 미션이 사라짐. w2 range 1237, 샌드박스 라운드 1287: kali에서 `?s=1' UNION SELECT 1,2,3-- -`가 200, 71,246바이트. 라운드 알림에 CRS 942100, 942190, 942360, 949110이 오고 Kibana에서 `"942100"`으로 한 건이 보임(#172가 고쳐짐). acceptance 32개 모듈(플랫폼 VM에서 `bin/acceptance --only`, 두 번에 나눔): 61개 통과(37분), 36개 통과(38분), 실패 0. 스크린샷은 `~/.cache/fsl-work/fix-1207/red-missions/live/`.
- 2026-12-07 18:51-19:42 `cr-waf-bake13`을 굽고 replace(19:19-19:42, exit 0). WAF 감사 기록에서 응답 본문(part E)을 빼고 32 KiB 넘는 요청 본문(part C)도 빼서, 응답이 큰 페이지의 CRS 알림 한 줄이 rsyslog 64k 안에 들어감(user-orders #172). builder에서 `nginx -t` 통과, `SecAuditLogParts ABCFHJZ`. `bin/facts`: VM이 `origin/dev`와 같은 커밋, slot 1-3 w1과 slot 4 w2 모두 free, refill idle, secret 파일 넷 모두 uid 10001 소유. slot 네 개의 waf가 모두 `cr-waf-bake13`으로 뜬 것을 `openstack server list`로 확인함. 라운드와 acceptance는 돌리지 않음(확인은 위 19:46 줄).
- 2026-12-07 15:51-17:38 워게임 번호(user-orders #166) 라이브 확인, `r49-newcomer`. 메인의 문제 목록에 w1 커뮤니티 게시판, w2 기업 사이트와 한국어 설명. w1 range 1202, 샌드박스 라운드 1248: 내 PC 접속 화면에 `w1 커뮤니티 게시판 http://w1.range.fsl.aps.or.kr/`, kali에서 `getent hosts w1.range.fsl.aps.or.kr`은 121.134.88.42이고 board.com, board.fsl은 빈 결과, curl 200, WAF 터미널 `/etc/nginx/defence`에는 `http.conf`와 `server.conf`만 있음, Kibana에서 `vhost:"w1.range.fsl.aps.or.kr"` 394건이고 `status:403`은 0건, 레드팀 콘솔의 UNION SQL 인젝션은 CRS 942100과 IDS 9000001 알림으로 남음, 끝낸 뒤 결과와 복기가 열림. 라운드 1249에서 WireGuard 프로필을 이 호스트의 network namespace에 올려 `curl http://w1.range.fsl.aps.or.kr/`이 200(이름은 호스트 DNS로 121.134.88.42), 이 요청은 복기에 kali 출발지 5.188.10.252의 행동으로 잡힘. 끝난 뒤 namespace와 프로필을 지움. w2 range 1203, 샌드박스 라운드 1250: kali에서 w2 이름은 121.134.88.42, corp.com·corp.fsl·board.com은 빈 결과, curl 200, WAF 파일은 같은 두 개, Kibana `vhost:"w2.range.fsl.aps.or.kr"` 42건, 403 0건, 결과와 복기가 열림. 옮기기 전 라운드 1222(기록 1201)는 스태프 기록 목록에서 `w2 기업 사이트`로 열림. acceptance 32개 모듈(`bin/acceptance --only`, 두 번에 나눔): 56개 통과(43분), 41개 통과(35분), 실패 0. 새로 찾은 결함: w2 검색 `?s=x' UNION SELECT ...`에 CRS가 942100 등 네 룰로 반응했지만(WAF `audit.log`에 있음) 알림이 Elasticsearch와 라운드에 오지 않음. 감사 기록에 응답 본문(part E)이 들어가 한 줄이 77,457바이트가 되고, rsyslog `maxMessageSize`가 64k라 잘림. 응답이 큰 페이지(WordPress 검색 71 KB)에서 난 CRS 알림은 탐지로 세지 않음. 이번 변경 전부터 있던 결함임. 스크린샷은 `~/.cache/fsl-work/fix-1207/wnum-live/`.
- 2026-12-07 14:10-15:44 `cr-kali-bake11`, `cr-waf-bake12`, `cr-target-bake6`을 굽고 replace(15:13-15:44, exit 0). 열린 allocation이 없어 굽기 전에 slot 네 개를 지움(`staff_pool_empty`). `bin/facts`: VM이 `origin/dev`와 같은 커밋, slot 1-3 w1과 slot 4 w2 모두 free, refill idle, secret 파일 넷 모두 uid 10001 소유. slot 1: waf `server_name w1.range.fsl.aps.or.kr`, upstream은 target의 8000, `/etc/nginx/defence`에 `http.conf`와 `server.conf`만 있고 `nginx -t` 통과, kali `/etc/hosts`에 `121.134.88.42 w1.range.fsl.aps.or.kr` 한 줄(board, corp 줄 없음), target에 board와 board-db가 healthy. slot 4: waf `server_name w2.range.fsl.aps.or.kr`, `Host: w2.range.fsl.aps.or.kr`로 200, corp-wp와 corp-db가 healthy. 라운드와 acceptance는 돌리지 않음.
- 2026-12-07 01:35-03:36 사이트 이름 변경(user-orders #163) 확인. `--refresh`만으로는 slot이 다시 만들어지지 않아 `bin/cloud up`으로 pool을 맞춤(stack 템플릿이 바뀌어 slot 네 개를 새로 만듦, 01:49 끝). board 라운드 1220(`r49-newcomer` 공격, `r49-joiner` 방어): kali에서 `getent hosts board.com`은 빈 결과, `board.fsl.aps.or.kr`은 121.134.88.42, curl 200. WAF `server_name`에 새 이름이 붙고 `nginx -t` 통과. Kibana에서 고객 요청 368건의 `vhost`가 모두 `board.fsl.aps.or.kr`이고 다른 vhost나 403은 0건. 사이트 창에서 로그인 POST(틀린 계정이라 200)와 댓글(302, 화면에 보임)이 새 이름으로 감. corp 라운드 1222: 홈과 `/register/` HTML에 `corp.com`이 없고, 가입이 1초 안에 끝나 프로필 화면으로 감. 라운드 1221에서 WireGuard 프로필을 이 호스트의 network namespace에 올려 `curl http://board.fsl.aps.or.kr/`이 200, 제목 "커뮤니티 게시판"(이름은 호스트 DNS로 121.134.88.42, 접속 지점은 내부 주소 192.168.2.247:51821). probes 다시 녹음: 처음엔 요청 하나짜리 probe가 모두 24바이트(헤더만)로 나와, 캡처를 `--immediate-mode`로 고치고 다시 녹음해 모든 pcap이 새 Host를 담음. 문제 16, 17, 19, 20, 41, 43 본문의 사이트 이름을 staff API로 바꿈(백업 `~/.cache/fsl-work/backup-safe/problem-texts-1207/`). acceptance 32개 모듈(`bin/acceptance --only`, 두 번): 97개 통과, 실패 0(60개 50분, 37개 31분). 스크린샷은 `~/.cache/fsl-work/fix-1207/names-live/`.
- 2026-12-06 22:05-12-07 00:51 주소 무작위 추첨(user-orders #164) 확인. 라운드 1170(slot 1)과 1171(slot 2)에서 kali NIC에 그 라운드에 뽑힌 /32 30개가 붙고, WAF access 로그의 출발지는 모두 그 라운드 추첨값이자 선언된 대역 안임. 러시아 출발지 5.188.10.154 → 5.188.10.30, 한국 고객 175.192.0.170 → 175.192.0.99, Googlebot(/27) 66.249.64.6·.14 → .12·.3. Kakao(/31)와 UptimeRobot(/32)은 대역이 꽉 차 그대로. 미국 고객은 254개 중 34개를 뽑아 두 라운드에 2개가 우연히 겹침. 라운드 1170 복기는 끝난 뒤에도 5.188.10.154를 보여 줌. acceptance에서 kali의 `nmap -sS`가 80번을 `filtered`로 읽는 결함이 나와(기본 경로 `src`가 고정 주소로 남아 SNAT 전 응답을 못 알아봄) 출발지를 쓸 때 경로 `src`도 바꾸도록 고침. 라운드 1189에서 5.188.10.19와 다음 IP 181.8.0.7 모두 `open`. acceptance 32개 모듈 전부 통과(실패 5건은 이 수정과 다른 갈래의 ssh·nginx 알림 수정 뒤 재실행 통과). 스크린샷은 `~/.cache/fsl-work/fix-1206/random-live/`.
- 2026-12-06 23:05-23:29 `cr-waf-bake11`, `cr-infra-bake9`로 replace(exit 0, 24분). reload 래퍼(`nginx`, `suricatasc`)가 정상 요청에 대한 플랫폼의 답을 기다리거나 보여 주지 않음. 굽기 전 builder에서 `/usr/local/bin/suricatasc`에 경고 부분이 없고, WAF의 `nginx -t`가 통과함. `bin/facts`: slot 2-4 free, refill idle, secret 파일 넷 모두 uid 10001 소유. slot 2-4의 waf, infra가 새 이미지로 뜬 것을 `openstack server show`로 확인함. 라운드에서는 아직 확인하지 않음.
- 2026-12-06 20:31 refresh 뒤 `r49-newcomer`로 board range 1119를 열어 1:1 대전에서 공격 r49-newcomer, 방어 r49-joiner를 골라 라운드 1169를 만듦. 라운드 행에 두 이름이 보임. `r49-joiner`의 메인에 그 라운드가 보이고, 시작 뒤 블루팀 콘솔이 열림. 기권하면 결과 화면으로 가고 range를 반납함. 공격 봇 상대 방어와 방어 봇 상대 공격에서는 사람 자리에 `r49-newcomer`가 보임. admin으로 문제 관리 목록에 번호가 없고, 편집기에 검사 버튼이 없으며, 문제 17, 20, 43 본문은 터미널 reload 명령을 쓰고 참고 자료가 없음. 스크린샷은 `~/.cache/fsl-work/fix-1206/lobby-live/`.
- 2026-12-06 18:03-18:29 `cr-waf-bake10`으로 replace(exit 0, 25.6분). `bin/facts`에서 slot 네 개 모두 free, refill idle이고 secret 파일 넷 모두 uid 10001 소유. slot 네 개의 waf VM이 모두 `cr-waf-bake10`으로 뜬 것을 `openstack server list`로 확인함.
- 2026-12-06 05:27-05:40 라운드 1095(board 샌드박스, `r49-newcomer`)에서 터미널만으로 룰을 고침. 블루팀 콘솔 왼쪽은 Kibana, 구성도, 터미널이고 오른쪽은 적용 기록. WAF: 작은따옴표 검색을 막는 룰과 `SecRuleEngine On`은 "정상 요청을 막음", 막힌 요청 한 줄, "실수 1/3"으로 거절(4초), `SecRuleEngine On`만은 검사 뒤 적용(8.5초), `DetectionOnly`는 검사 없이 적용(2.3초), `rate=30r/m burst=2`는 "하한 rate=90r/m burst=4"로 거절함(실수 아님). IDS: `/search/`에 걸리는 룰은 적용되고 경고 줄을 보여 줌(같은 날 저녁 판정으로 경고를 뺌, user-orders #162). Kibana에 공격자 IP의 WAF 차단(403, CRS 942100 등)과 IDS 알림이 보임. 결과 화면은 "방어자 실수 1/3회". 스크린샷은 `~/.cache/fsl-work/fix-1206/term-live/`.
- 같은 라운드에서 infra의 `/home/analyst`가 다른 uid(1001) 것이라 IDS 터미널이 홈에 못 들어가고 `sudo tcpdump -w ~/cap.pcap`이 쓰지 못했음. `analyst.sh`를 고치고 `cr-infra-bake8`을 구워 06:14 replace(exit 0, 24.5분). 라운드 1096에서 `sudo tcpdump -i br0 -w ~/attack.pcap`으로 레드팀 콘솔의 SQL 인젝션 요청을 잡고, 새 룰을 넣은 뒤 `sudo suricata -r ~/attack.pcap`의 `~/replay/attack/eve.json`에서 새 룰 알림을 확인, reload 뒤 Kibana에 그 룰의 알림이 뜸.
- 06:25-07:38 이 변경이 닿는 acceptance 32개 모듈을 플랫폼 VM에서 돌림(`bin/acceptance --only`, 두 번에 나눔). 실패 4건은 모두 테스트가 낡은 탓이었음: 플레이어가 받는 점수에는 난이도와 합이 없는데(12-03) `test_bot_rounds`와 `test_pvp`가 스태프 점수와 비교했고, `test_operator_log`는 `cr-kali-bake10` 전의 명령 기록(프로그램별)을 기대했음. 테스트를 고쳐 07:42 refresh 뒤 세 모듈 6개 모두 통과.
- 05:43 오래된 테스트 계정 90개를 지움. 남은 계정은 admin, pvp-defender, r49-newcomer, r49-joiner, r32-board-pvp, r32-board-pvp-def, r32-corp-defence 일곱 개.
- 2026-12-06 03:55 열린 allocation이 없어서 slot 네 개를 모두 지우고(`staff_pool_empty`) kali, waf, infra 이미지를 동시에 구웠음. 05:22 replace가 exit 0으로 끝났고, `bin/facts`에서 VM이 `origin/dev`와 같은 커밋이고 slot 네 개 모두 free, refill idle임. slot 1의 VM 네 대가 새 이미지로 뜬 것을 `openstack server show`로 확인함.
- 2026-12-05 22:22 `bin/facts`: `origin/dev`와 VM이 같은 커밋이고 CI `tests`가 통과했음. slot 상태는 admin 로그인이 `401 wrong_credentials`로 거절되어 읽지 못했음.
- 22:40 https://fsl.aps.or.kr/api/auth/csrf/ 가 Cloudflare를 거쳐 200으로 답함. `GET /api/auth/signup/`이 Turnstile 사이트 키를 주므로 Turnstile이 켜져 있음.
- 55차 리뷰는 라운드 1071-1079에서 했음. 결함 목록은 `~/.cache/fsl-work/review-r55-findings.md`에 있고, 56차에서 고쳤음.
- 57차 리뷰는 네 갈래(board-pvp, corp-defence, def-vs-ai, newcomer-staff)로 돌고 있고, 22:40에 결함 목록 파일은 없음.

## 역할 이미지에 남은 문제

워게임 번호와 사이트 이름 하나(user-orders #166)는 이미지까지 들어감. 남은 일:
- 옛 사이트 이름을 쓰는 문제 16, 17, 19, 20, 41, 43을 스태프 API로 고침.
- w2 target 자체 `check` 수정(user-orders #195)은 w2 이미지를 다시 구워야 반영됨. 지금은 굽지 않고, user-orders #196(HTTPS IDS L5) 배포 때 w1, w2 이미지와 역할 이미지를 함께 다시 구움.
- user-orders #196(사이트 HTTPS, IDS는 edge와 WAF 사이, DECISIONS 2026-12-11)은 브랜치 `r196`에 있고 아직 배포하지
  않음. 배포하려면 infra, waf 역할 이미지와 w2 target 이미지를 다시 굽고, 플랫폼 VM에 Cloudflare 토큰을 넘기고 사이트
  인증서를 받아야 함(`docs/OPENSTACK.md` §5.8). `bin/cloud up`은 워게임이 하나도 없는 저장소에만 예제를 가져오므로
  저장소의 w1(버전 1, `http://{site}` 헤더 16개)과 w2(옛 이미지)는 배포로 바뀌지 않음. 배포 뒤 w1은
  `wargames/w1/wargame.json`의 문서를 `staff_wargame_update`로 새 버전으로 저장하고, w2는 새로 구운 이미지의 id를
  `wargames/w2/wargame.json`에, 이름을 `docs/ARCHITECTURE.md`에 적은 뒤 같은 방법으로 저장함. 둘 다
  `staff_wargame_check`로 점검해 통과를 확인함. 점검이 probes를 dmz 구간에서 다시 녹음함. 이 배포 전 라운드는 IDS가
  WAF 뒤에 있을 때 채점됐으므로 WAF가 막은 공격에는 IDS 알림이 없음. 그 라운드 기록은 구글 드라이브 폴더 "fsl-project-mvp 라운드 기록 백업 2026-12-11"에 있음.
  `r196`에는 user-orders #203의 수정(DECISIONS 2026-12-12 "The re-sorted audit's items")도 들어 있어 함께 나감. 점수
  수정 c6, c7, r1, r2, r3, r4와 그 리뷰 수정(nginx 자신의 400은 다시 알림, 끝을 누르기 전에 시작한 읽기도 끝 시각으로
  저장, 30초 넘게 남은 끝내기는 range 닫기가 이어받음)은 라이브 확인이 따로 필요하지 않고, 이미 기록된 라운드는 기록에
  남은 점수를 그대로 보임.
  나머지 항목 때문에 `r196` 배포에 더하는 단계:
  - 요청 이름과 도구 규칙(h2, s2): 새 규칙(이름은 소문자, 숫자, `-`만; 도구 요청은 `curl`, `sqlmap`만)은 저장할 때뿐
    아니라 저장된 버전을 읽을 때마다 걸림(`catalog.built`). 살아 있는 워게임의 최신 통과 버전 하나라도 어기면 워게임
    목록(`GET /api/wargames/`)과 문제 읽기가 모든 회원에게 500이고, 통과 전 최신 버전으로 요청 시험도 500임. 그래서
    배포 직전에 플랫폼 VM에서 살아 있는 워게임마다 최신 버전과 최신 통과 버전의 문서를 꺼내
    (`docker exec cr-platform python manage.py shell -c "import json; from training.content.wargames import stored, latest, latest_passed; print(json.dumps({w.pk: [v.document for v in (latest(w), latest_passed(w)) if v] for w in stored()}))" > stored-wargames.json`)
    `r196` 작업 트리의 `platform/`에서 새 규칙으로 봄
    (`../.venv/bin/python -c "import json, sys; from cr.config import SITE_PORTS; from domain.wargames import document_errors; [print(w, [(e.path, e.code) for e in document_errors(d, SITE_PORTS)]) for w, ds in json.load(sys.stdin).items() for d in ds]" < stored-wargames.json`).
    빈 목록이 아닌 워게임이 있으면 배포를 멈추고 그 워게임을 먼저 고침. 꺼내는 명령은 테스트 저장소에서만 돌려 봄. 12-12
    19:54에 `staff_wargames`(지운 것 포함)와 `staff_wargame`으로 본 결과: 저장소에는 w1, w2뿐이고 둘 다 버전 1이 최신이자
    통과 버전, 이름은 모두 맞고(w1 24개, w2 10개) 도구 요청은 w1의 `sqlmap`뿐임. 마이그레이션
    `0034_posture_revision`이 모든 방어 설정에 revision 1을 붙임(s1).
  - waf 역할 이미지를 다시 구울 때 `deploy/roles/waf/nginx`의 `too_large` 줄(`적용하지 않음. 200000자보다 긴 방어 파일이
    있음.`)이 함께 들어감(c10). IDS 룰 파일 상한(2000000바이트)은 플랫폼 쪽이라 굽지 않아도 됨.
  - w1 점검(`staff_wargame_check`)이 probes를 다시 녹음할 때 공격 요청의 경로가 적힌 그대로 나감(l2). 점검 뒤
    `board-path-traversal-static` probe의 요청 줄이 `/static/admin/%2e%2e%2f%2e%2e%2fetc/passwd`인지 확인함.
  - acceptance `test/test_origin_spend.py`를 라이브로 돌려 새 단언(deny 뒤 출발지를 바꿀 때까지 열어 둔 연결이 403을
    받음)이 통과하는지 봄(f7).
  - h1: 라이브 range에서 긴 16진 SQL 인젝션 값 하나가 만드는 가장 큰 ModSecurity 감사 기록의 크기를 잼. 64KB를 넘으면
    `platform/tests/test_kibana_setup.py`의 64k 단언을 먼저 바꿔 실패하게 하고, waf와 infra의 rsyslog
    `maxMessageSize`를 잰 크기보다 크게, infra에서 수집기로 가는 구간을 UDP에서 TCP로, filebeat 입력 상한을 그에 맞게
    고친 뒤 waf와 infra를 `r196`과 함께 굽음.

## main에 올리는 절차

`main`에는 게이트 2 전까지 옛 제품이 있습니다(user-orders #28).

1. 리뷰와 고치기를 반복함. 점수 결함과 고장 결함이 0건인 차수가 나오면 멈춤. 문구 결함도 태그 전에 고침(사용자가 미룬 것은 제외).
2. 역할 이미지를 다시 굽고 `bin/cloud up --replace`로 배포함.
3. `release` 스킬을 따름.
   - 지시 목록 검사
   - 남은 결함 0건
   - 최종 검사: `bin/verify --fast`와 acceptance 전체
   - 문서 리뷰
4. 태그(`v1.0.0`)를 달고 게이트 2 페이지로 사용자 승인을 받음.
5. `main`의 역사가 `dev`와 달라서 `merge -s ours`로 합친 뒤 fast-forward로 올림(사용자 11-30 승인).

이 문서는 사용자 VPN으로 클라우드에 닿는 세션을 기준으로 씁니다(Keystone http://10.0.0.10:5000, 플랫폼 VM http://192.168.2.247:8000).
