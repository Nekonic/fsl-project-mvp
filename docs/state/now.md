# 지금 상태

클라우드에서 지금 무엇이 돌고, 무엇을 확인했고, 무엇이 남았는지 적는 곳입니다. 현재 상태는 이 파일에만 씁니다.

- 남은 일 전체: `~/.cache/fsl-work/user-orders.md` (문서에서는 "user-orders #번호"로 부름)
- 지난 배포 기록: `docs/STATE.md`의 "Past deploys" 표
- 결정과 그 이유: `docs/DECISIONS.md` (지금 지키는 규칙은 맨 위)
- 설계: `docs/ARCHITECTURE.md`, 장애 기록: `docs/TROUBLESHOOTING.md`, 자세한 변경: `git log`

갱신: 2026-12-05 22:45 (UTC+9)

## 클라우드에서 지금 돌아가는 것

range는 학습자 한 명에게 주는 VM 네 대(kali, waf, infra, target)입니다. 두 학습자가 공격과 방어를 나눠 맡는 `pvp` 라운드에서는 둘이 range 하나를 함께 씁니다. OpenStack Heat stack 하나가 range 하나이고, 미리 만들어 둔 range를 slot이라고 부릅니다.

| 항목 | 지금 값 |
|---|---|
| 코드 | `dev` 최신. 55차 리뷰 결함을 고친 상태. 2026-12-05 10:56 배포 |
| `dev`와 VM | 같은 커밋. 배포 안 된 커밋 0개. CI `tests` 통과 |
| 플랫폼 VM | stack `cr-platform`, 내부 주소 http://192.168.2.247:8000 |
| slot | board 3개, corp 1개 |
| 역할 이미지 | `cr-kali-bake9`, `cr-waf-bake8`, `cr-infra-bake6`, `cr-target-bake5` |
| `pvp` 라운드 시간 | 15분. 코드 기본값이고 VM에서 따로 정하지 않음 |
| 판정 대기 | 라운드가 끝나고 30초 뒤 판정. 코드 기본값 |
| 터미널 시계 | 웹 터미널은 `TZ='<+09>-9'`로 열려 `date`가 `+09`로 찍힘(`platform/vm-terminal.sh`). 학습자 PC에서 ssh로 들어가면 kali는 UTC+9(`Asia/Seoul`), waf와 infra는 UTC로 찍힘(12-05 `date`) |

## 학습자가 공개 주소로 들어오는 길

1. 학습자가 https://fsl.aps.or.kr 을 엽니다. 이 도메인은 Cloudflare 프록시를 거칩니다.
2. Cloudflare는 본 웹 서버(aps.or.kr)의 nginx로 보냅니다. 인증서는 이 nginx에 있습니다.
3. 본 웹 서버 nginx는 192.168.1.80에서 플랫폼 VM의 8000번으로 평문 HTTP로 넘깁니다.
4. 플랫폼은 192.168.1.80만 믿을 수 있는 프록시로 봅니다(`cloud.yaml`의 `platform.trusted_proxies`). 그래서 로그인 제한과 주소 차단이 학습자 주소별로 걸립니다.

공유기 설정 절차는 `docs/OPENSTACK.md` 5.7에 있습니다. 80과 443은 본 웹 서버로, tcp 2222와 udp 51820-51919는 플랫폼 VM으로 넘기게 되어 있습니다.

12-05 개발 VM에서 확인한 것:

- `timeout 10 nc -vz fsl.aps.or.kr 2222`는 두 번 모두 10초 안에 연결되지 않았습니다. 이 이름은 Cloudflare 주소(104.21.68.131, 172.67.195.141)로 풀립니다.
- 플랫폼 VM과 개발 VM이 인터넷으로 나가는 주소는 203.237.211.217입니다(`curl https://ifconfig.me`). `timeout 10 nc -vz 203.237.211.217 2222`도 두 번 모두 10초 안에 연결되지 않았습니다. 이 시험은 안에서 한 것이라, 공유기가 안에서 공인 주소로 되돌아오는 연결(hairpin NAT)을 받지 않아도 같은 결과가 나옵니다.
- `nc -vz 192.168.2.247 2222`는 연결되고 `SSH-2.0-OpenSSH_10.0p2`로 답합니다.
- 플랫폼에 `CR_JUMP_HOST`가 없어서, 접속 화면은 ssh 호스트로 요청의 호스트 이름을 보여 줍니다. 공개 주소로 들어온 학습자에게는 `fsl.aps.or.kr`입니다(`training/round/auth.py`의 `with_jump_host`).
- 로그인하지 않고 https://fsl.aps.or.kr/site/999999/board.com/ 을 열면 302의 `Location`이 `http://fsl.aps.or.kr:8000/login/?next=...`입니다. `curl -m 10 http://fsl.aps.or.kr:8000/login/`은 10초 안에 연결되지 않았습니다.

계정:

- 가입은 Cloudflare Turnstile을 통과해야 하고, 관리자가 승인해야 로그인됩니다.
- 누구나 상단 바의 비밀번호 변경에서 비밀번호를 바꿉니다.
- 스태프는 계정 관리에서 학습자 비밀번호를 초기화합니다. 임시 비밀번호는 한 번만 보이고, 학습자가 비밀번호를 바꾸기 전까지 다른 기능은 막힙니다.
- admin 비밀번호는 사용자가 직접 바꿉니다(user-orders #124).

## 12-02 이후 고친 것

리뷰 에이전트가 학습자처럼 화면을 돌며 결함을 찾고, 그 결함을 고친 뒤 다음 차수 리뷰를 돌립니다. 16차부터 56차까지 고친 것을 화면별로 묶었습니다.

| 화면 | 바뀐 것 |
|---|---|
| 결과 화면 | 목표마다 공격자 달성 여부와 탐지, 대응 O/X만 보임. 점수와 난이도는 안 보임 |
| 결과 화면 | 공격 행동은 출발지 IP로 목표에 묶음. 대응 시간은 첫 공격 행동부터 초 단위로 셈 |
| 라운드 시작과 끝 | 시작 버튼을 누른 순간부터 초를 셈. 기권하면 바로 결과 화면으로 감. 판정까지 남은 시간을 보여 줌 |
| range | 학습자는 range를 한 번에 하나만 가짐. 목표를 잃은 range에서는 다음 라운드를 열지 못하고 반납만 함 |
| 복기 | 친 명령 한 줄이 한 행이고, 그 줄이 보낸 요청과 알림이 그 아래에 붙음 |
| 복기 | `deny`와 `limit_req`가 막은 요청을 그 행에 보여 줌. 요청 경로는 디코드해서 보여 줌 |
| WAF와 IDS 룰 테스트 | 재생한 요청마다 결과, deny 결과, 재생하지 않은 이유를 보여 줌. 개수는 서버가 셈 |
| 탈취 데이터 제출 | sqlmap 출력 표, CSV, JSON을 그대로 붙여 넣어도 받음. 판정 기준은 그대로: 라운드 시작 때 저장한 원본과 정확히 일치해야 함 |
| 콘솔 | 첫 화면부터 칸 크기가 고정됨. 코드 글꼴은 JetBrains Mono를 제품에 넣어 씀 |
| 봇 | 거절당한 봇은 다시 시작함. 봇 메모는 복기 행에 붙음. 봇 라운드는 승인된 학습자 누구나 엶 |
| 계정 | Turnstile 가입, 비밀번호 변경과 초기화. 비밀번호 해시를 Argon2id로 바꿔 로그인이 빨라짐 |

결함마다 원인과 결정은 `docs/DECISIONS.md`의 해당 날짜 항목에 있습니다.

## 확인한 것

- 2026-12-05 22:22 `bin/facts`: `origin/dev`와 VM이 같은 커밋이고 CI `tests`가 통과했습니다. slot 상태는 admin 로그인이 `401 wrong_credentials`로 거절되어 읽지 못했습니다.
- 22:40 https://fsl.aps.or.kr/api/auth/csrf/ 가 Cloudflare를 거쳐 200으로 답합니다. `GET /api/auth/signup/`이 Turnstile 사이트 키를 주므로 Turnstile이 켜져 있습니다.
- 55차 리뷰는 라운드 1071-1079에서 했습니다. 결함 목록은 `~/.cache/fsl-work/review-r55-findings.md`에 있고, 56차에서 고쳤습니다.
- 57차 리뷰는 네 갈래(board-pvp, corp-defence, def-vs-ai, newcomer-staff)로 돌고 있고, 22:40에 결함 목록 파일은 없습니다.

## 역할 이미지를 다시 구울 때까지 남는 문제

아래 다섯 가지는 역할 파일에서 고쳤거나 이미지를 다시 구울 때 고치기로 미룬 것이고, 지금 이미지에는 들어 있지 않습니다. 리뷰에서도 결함으로 세지 않습니다. 이미지를 다시 구우면 `bin/cloud up --replace`로 VM을 다시 만듭니다.

| 이미지 | 증상 | 고친 곳 |
|---|---|---|
| kali | 복기에 친 줄 대신 실행된 프로그램을 이어 붙인 줄이 보임 | `deploy/roles/kali/bashrc` (12-03) |
| waf | WAF 터미널에서 `sed -i`가 실패함(디렉터리 쓰기 권한) | 아직 안 고침. 29차 리뷰에서 찾아 재굽기 때 고치기로 미룸 |
| waf, infra | 터미널 reload 문구, reload 시각이 늦게 찍힘 | 문구는 `deploy/roles/waf/nginx`, `deploy/roles/infra/suricatasc` (12-04) |
| waf | 1초 안의 요청 순서를 모름 → 접근 로그에 밀리초 시각을 남김 | `deploy/roles/waf/sites.conf` (12-04) |
| kali, waf, infra | rsyslog가 같은 줄이 반복되면 접어서 한 줄만 보냄 → 접기를 끔 | 세 역할의 `install.sh` (12-05) |

## main에 올리는 절차

`main`에는 게이트 2 전까지 옛 제품이 있습니다(user-orders #28).

1. 리뷰와 고치기를 반복합니다. 점수 결함과 고장 결함이 0건인 차수가 나오면 멈춥니다. 문구 결함도 태그 전에 고칩니다(사용자가 미룬 것은 제외).
2. 역할 이미지를 다시 굽고 `bin/cloud up --replace`로 배포합니다.
3. `release` 스킬을 따릅니다: 지시 목록 검사, 남은 결함 0건, 최종 검사(`bin/verify --fast`와 acceptance 전체), 문서 리뷰.
4. 태그(`v1.0.0`)를 달고 게이트 2 페이지로 사용자 승인을 받습니다.
5. `main`의 역사가 `dev`와 달라서 `merge -s ours`로 합친 뒤 fast-forward로 올립니다(사용자 11-30 승인).

외부 학습자 개방(user-orders #27)은 그다음 마지막 작업입니다.

이 문서는 사용자 VPN으로 클라우드에 닿는 세션을 기준으로 씁니다(Keystone http://10.0.0.10:5000, 플랫폼 VM http://192.168.2.247:8000).
