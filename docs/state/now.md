# 지금 상태

클라우드에서 지금 도는 버전, 확인 결과, 남은 문제를 이 파일에만 적습니다.

- 남은 일 전체: `~/.cache/fsl-work/user-orders.md` (문서에서는 "user-orders #번호"로 부름)
- 지난 배포 기록: `docs/STATE.md`의 "Past deploys" 표
- 결정과 그 이유: `docs/DECISIONS.md` (지금 지키는 규칙은 맨 위)
- 설계: `docs/ARCHITECTURE.md`
- 장애 기록: `docs/TROUBLESHOOTING.md`
- 자세한 변경: `git log`

갱신: 2026-12-07 14:00 (UTC+9)

## 클라우드 현재 상태

range는 학습자 한 명에게 주는 kali, waf, infra, target VM 네 대이고, OpenStack Heat stack 하나로 만듭니다. 두 학습자가 공격과 방어를 나눠 맡는 `pvp` 라운드에서는 둘이 range 하나를 함께 씁니다. 미리 만들어 둔 range를 slot이라고 부릅니다.

| 항목 | 지금 값 |
|---|---|
| 코드 | `dev` 최신. 사이트 이름을 `board.fsl.aps.or.kr`, `corp.fsl.aps.or.kr`로 바꿔 slot cloud-init으로 넣음(굽기 없음, user-orders #163), probe 캡처가 짧은 요청도 담도록 고침, probes 다시 녹음. 2026-12-07 refresh로 배포 |
| `dev`와 VM | `dev`에 워게임 번호(w1, w2)와 range당 사이트 이름 하나(`w<n>.range.fsl.aps.or.kr`)가 들어감(user-orders #166). VM에는 배포 안 됨: waf와 target 이미지를 다시 굽기 전에는 새 slot이 뜨지 않으므로 `--refresh`로 올리지 말고, 굽기 뒤 `--replace`로 올림. 봇 동시 실행 한도 `CR_BOT_RUNS_MAX`는 `cr-bots`에서 5 |
| 플랫폼 VM | stack `cr-platform`, 내부 주소 http://192.168.2.247:8000 |
| slot | board 3개, corp 1개 |
| 역할 이미지 | `cr-kali-bake10`, `cr-waf-bake11`, `cr-infra-bake9`, `cr-target-bake5` (12-06 23:29 replace부터). slot 1은 replace 끝 무렵 열린 allocation 1138이 `cr-waf-bake10`, `cr-infra-bake8`로 쓰고 있고, 닫히면 새 이미지로 다시 만들어짐 |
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

워게임 번호와 사이트 이름 하나(12-07, user-orders #166) 때문에 waf와 target을 다시 구워야 함. 레포는 준비됨, 굽지는 않았음.
- waf `cr-waf-bake12`: server 블록 하나(`default_server`), 방어 파일 `/etc/nginx/defence/server.conf`, `slot-boot`가 `SITE`, `SITE_UPSTREAM`으로 `server_name.conf`, `upstream.conf`를 씀. 지금 이미지의 `slot-boot`는 새 slot env를 읽지 못함.
- target `cr-target-bake6`: compose 프로젝트 `w1`, `w2`, `SITE_ADDRESS`로 publish, `SITE_NAME`이 `extra_hosts`와 corp `CR_WP_URL`에 들어감. `apps/`에서 CI가 만든 dev 커밋의 이미지를 받고 그 태그를 `compute.target_tag`에 적음.
- 굽기 뒤: `cloud.yaml`의 `compute.images.waf`, `.target`, `target_tag`, `pool`(`w1: 3, w2: 1`)을 함께 바꾸고 `bin/cloud up --replace`. 공개 DNS에 와일드카드 A 레코드 `*.range.fsl` → 121.134.88.42(DNS only)가 있어야 함. 그다음 `bin/record-probes w1`, `w2`로 probes(pcap 포함)를 다시 녹음하고, 옛 사이트 이름을 쓰는 문제 16, 17, 19, 20, 41, 43을 스태프 API로 고침.

12-06에 구운 `cr-kali-bake10`, `cr-infra-bake8`, `cr-waf-bake10`에 그날 고친 것이 모두 들어 있습니다. `cr-waf-bake10`(18:29 replace)에 들어간 것: WAF 터미널의 `sed -i`(룰 폴더 쓰기 권한), reload 래퍼의 링크 거부, 막을 수 없는 nginx 지시어만 있을 때만 검사 건너뜀, `SecRuleEngine`을 ModSecurity처럼 읽음. 라운드에서는 아직 확인하지 않았습니다.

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

외부 학습자 개방(user-orders #27)은 그다음 마지막 작업입니다.

이 문서는 사용자 VPN으로 클라우드에 닿는 세션을 기준으로 씁니다(Keystone http://10.0.0.10:5000, 플랫폼 VM http://192.168.2.247:8000).
