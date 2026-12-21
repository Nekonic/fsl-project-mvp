# 지금 상태

클라우드에서 지금 도는 버전, 확인 결과, 남은 문제를 이 파일에만 적습니다.

- 남은 일 전체: `~/.cache/fsl-work/user-orders.md` (문서에서는 "user-orders #번호"로 부름)
- 지난 배포 기록: `docs/STATE.md`의 "Past deploys" 표
- 결정과 그 이유: `docs/DECISIONS.md` (지금 지키는 규칙은 맨 위)
- 설계: `docs/ARCHITECTURE.md`
- 장애 기록: `docs/TROUBLESHOOTING.md`
- 자세한 변경: `git log`

갱신: 2026-12-21 (UTC+9)

## 클라우드 현재 상태

range는 학습자 1명에게 주는 kali, waf, infra, target VM 4대이고, OpenStack Heat stack 하나로 만듭니다. 학습자 2명이 공격과 방어를 나눠 맡는 1:1 라운드에서는 둘이 range 하나를 함께 씁니다. 2026-12-09부터 range는 학습자가 워게임을 누를 때 만들고, 반납하면 지웁니다(user-orders #190). 미리 만들어 두는 range는 없습니다. stack 번호(`cr-slot-<n>`)를 slot이라고 부릅니다.

| 항목 | 지금 값 |
|---|---|
| 코드 | `dev` 최신. 누를 때 range를 만듦(user-orders #190). w1, w2 target은 워게임 이미지로 뜨고 워게임의 `reset`, `check` 파일로만 판정함(user-orders #184 P4, P5). P6로 정상 고객이 워게임의 정상 요청을 보내고(쓰는 요청은 계획마다 한 번, 나머지는 읽기), w2에도 정상 고객이 드나들어 방어자 실수를 셈(user-orders #189). 정상 요청이 없는 워게임은 실수를 세지 않고, 출발지가 다 막히면 바로 끝남(user-orders #187). w1 정상 고객이 jiwoo, minseo로 로그인하고 3번 글을 읽음. `max_ranges`보다 높은 번호에 선 stack도 한도에 셈. P7로 워게임이 저장소의 버전 문서가 됨: w1, w2의 첫 버전은 `bin/cloud`가 레포의 `wargames/w{1,2}/wargame.json`을 가져와 만들었고, 관리자 API로 만들기, 고치기(기준 revision), 지우기, 내보내기, 가져오기를 함. P8로 워게임 버전은 자기 점검(`staff_wargame_check`)을 통과해야 쓰임: 점검이 그 버전으로 range를 따로 만들어 기준을 줄마다 확인하고 probes를 `/data/probes/<id>/v<n>`에 남긴 뒤 range를 지움. 통과한 버전이 없는 워게임은 문제와 누르기에서 `wargame_not_checked`. w1은 버전 10(`w1-board-v9`, 12-21 점검 통과), w2는 버전 5(`w2-corp-v6`, 12-20 점검 통과)가 쓰임. 워게임 번호는 워게임마다 붙음(user-orders #191): 새 워게임은 비어 있는 가장 작은 번호를 받고, 문제나 라운드에 한 번도 쓰이지 않은 워게임은 지우면 행이 없어져 번호가 다시 빔. P9로 관리자가 워게임마다 작업용 range를 열고(`staff_wargame_range`) 공격 요청이나 정상 요청을 하나씩 보내 봄(`staff_wargame_try`): 응답, 그 요청의 IDS, WAF 알림, 잃은 목표가 돌아옴. 한 range에서 보내 보기는 한 번에 하나(`409 try_running`), 열기나 보내 보기 없이 15분이 지나면 range를 닫음. P10으로 관리자 화면 `워게임 관리`가 생김: 목록(워게임마다 최신 버전과 점검 결과), 편집기(이름, 이미지, 포트, site, 시작 IDS 룰, 목표, 정상 요청, 공격 요청과 `보내 보기`, sandbox 미션 단계, 점검 줄). 보내 보기 응답은 알림을 엔진, 룰, signature로 묶고 건수를 붙임. P11로 `docs/WARGAME-GUIDE.md`가 빈 프로젝트에서 학습자가 한 판 하기까지(0-10절) 이어짐. user-orders #193로 탈취 목표가 털린 시각은 데이터가 나간 시각: 제출한 값을 담은 응답 가운데 가장 먼저 끝난 응답의 끝난 시각(도구 실행은 WAF가 막지 않은 마지막 요청), 그런 응답이 없으면 제출 전 WAF가 403, 429, 503으로 막지 않은 마지막 공격 행동이 끝난 시각, 그것도 없으면 제출 시각. 그 뒤의 `deny`와 WAF가 막은 요청은 대응이 아님. 결과 화면에 탈취 시각이 보임. kali는 웹 요청을 프록시 없이 바로 보냄(`cr-kali-bake12`). Agent 라운드에서 사람 플레이어는 라운드를 만든 사람만 맡음(user-orders #199, 화면이 학습자에게 자기 이름만 보여 주듯 API로 다른 계정을 넣으면 `400 creator_unseated`). 세 번째 실수가 마지막 출발지가 막힌 시각보다 먼저였으면 그 실수를 마지막 읽기가 처음 셌어도 출발지 소진으로 끝난 라운드를 방어 실패로 바꾸고 남은 목표를 penalty로 적음(user-orders #200). user-orders #196으로 사이트는 HTTPS만 받음: range의 infra VM에서 nginx(edge)가 공인 인증서 `*.range.fsl.aps.or.kr`로 TLS를 풀고 평문 HTTP를 WAF로 넘기며, IDS는 edge와 WAF 사이의 평문 구간(dmz)을 봄. 그래서 WAF가 막은 공격에도 IDS 알림이 남고 탐지 O가 됨. 30초 넘게 걸린 요청의 WAF 알림도 라운드에 들어옴(user-orders #198). 2026-12-12 23:03 배포 전 라운드는 IDS가 WAF 뒤에 있을 때 채점됐으므로 WAF가 막은 공격에는 IDS 알림이 없고, 이미 기록된 라운드는 기록된 점수를 보임. 그 라운드 기록은 구글 드라이브 폴더 "FSL/라운드 기록 백업 (2026-12-11)"에 있음. user-orders #210으로 라운드 끝과 플랫폼 후속 일이 5초 읽기 루프 없이 아는 쪽의 알림과 타이머로 돎: 기권, 마지막 loot 제출, 판정 파일 목표, 시간 초과(재시작 때 다시 걺)는 바로 끝내고, kali, waf, infra는 infra를 거쳐 플랫폼의 5141/tcp(`cr-senders`에서만)로 알림을 보냄. 실수와 출발지 소진은 WAF reload 때 정하고, 실수가 난 버전은 앞 버전으로 되돌림. 판정은 WAF 로그 대신 infra edge가 남기는 모든 요청 기록(`edge-record`, WAF의 `X-Upstream-Status`)을 읽음. 대기실, 관리자 range 화면, 워게임 편집기는 폴링 대신 SSE로 받음. `refill` 서비스는 없음. user-orders #211로 공격 콘솔의 공격 요청 칸(관리자 전용)을 뺌(공격 요청 API는 Agent와 acceptance용으로 남음). user-orders #216으로 플랫폼 VM이 매일 04:00(UTC+9)에 저장소를 덤프해 14개를 남기고(`cr-backup.timer`), Elasticsearch가 로그 data stream을 7일마다 새 인덱스로 넘기고 넘긴 지 30일 뒤 지우며(ILM 정책 `logs-retention`), kali, waf, infra의 rsyslog가 받는 쪽이 멈춘 동안 줄마다 자기 큐에 쌓아 두었다가 다시 보냄. Agent 안내문은 워게임 이름 없이 `attack_state`의 목표를 말하고, Agent 동시 실행이 다 찬 동안 Agent 라운드 시작은 `409 bot_runs_full`. user-orders #217로 판정은 range의 로그가 라운드 끝까지 Elasticsearch에 들어온 뒤에 함: 끝난 뒤 읽기가 kali에서 heartbeat 프로그램을 한 번 돌려 명령 기록에 끝난 뒤의 줄을 남기고, infra가 collector로 보내는 모든 줄(WAF 감사 기록, Suricata, edge 기록, kali 명령 기록)을 큐 하나에 받은 순서대로 넣으므로, 그 줄이 Elasticsearch에 있으면 끝나기 전 줄도 다 들어왔음. 아직이면 판정 타이머가 5초마다 다시 보고, 300초(`CR_LOGS_WAIT_SECONDS`)를 더 기다려도 안 들어오면 로그 없이 판정하며 `round.judged`에 `logs_caught_up: false`를 남김(관리자만 봄). 반납도 판정 전 라운드의 로그가 들어올 때까지(같은 상한) stack을 지우지 않음 |
| `dev`와 VM | VM은 12-21 11:12 refresh로 user-orders #242 wave 4의 DECISIONS 커밋까지의 `dev`를 돌림. 목표마다 3가지 사실로 판정하는 wave 4 코드는 그 앞 10:47 refresh에서 처음 VM에 들어갔고, 이 코드로 진행한 라운드는 아직 없음. 10:55 refresh는 user-orders #226 후보 6을 재려고 작업 브랜치를 올린 배포였고, 11:12 refresh가 그 변경 없는 `dev`로 되돌림. 복기 삭제(user-orders #242)와 워게임마다 미리 켜 둘 range를 1개로 올리는 마이그레이션 0037(user-orders #244)은 09:57 refresh에서 처음 VM에 들어감. ready 알림 줄에 상자가 찍은 시각부터 걸린 초는 12-21 04:06 refresh부터 남음(user-orders #226). slot 만들기의 ready 알림, 단계, 다음 단계 시각은 12-21 03:12 refresh부터 플랫폼 로그에 남음. Heat가 target의 망, 서브넷, 포트, 서버를 먼저 만드는 변경은 12-21 01:41 refresh부터 돎. 역할 이미지는 12-20 17:11 `up`에서 바꿈. VM은 12-16 00:42 replace로 만듦. 관리자가 워게임 관리 화면의 "미리 켜 둘 range"에서 워게임마다 미리 켜 둘 range 수를 정하고, 바꾸면 바로 만들거나 지움. 학습자가 미리 켜 둔 range를 받으면 그 자리에서 보충 빌드를 시작함. 모든 워게임을 합친 수는 slot 수보다 1개 적게까지. Elasticsearch, Filebeat, Kibana는 12-16 10:05부터 8.19.26(그 전 8.15.0). 사이트 인증서 `*.range.fsl.aps.or.kr`(Let's Encrypt, 2027-03-12 만료)는 VM의 `cr-certbot.timer`가 갱신하고 replace가 옮겨 줌. Agent 동시 실행 한도 `CR_BOT_RUNS_MAX`는 5이고 `cr-bots`와 `cr-platform`이 모두 읽음. `cr-platform`의 `CR_SLOT_BUILD_DIR`는 `/data/refill`이고 `CR_REFILL_DIR`는 없음(12-16 00:43 `docker exec cr-platform env`). `cr-bots`는 `bots` 망에만 붙어 플랫폼에만 닿고 Elasticsearch, Kibana 이름은 풀리지 않음(12-11 22:44). 12-16 replace 뒤 컨테이너는 `cr-bots`, `cr-collector`, `cr-elasticsearch`, `cr-kibana`, `cr-platform`, `cr-postgres`뿐이고 `cr-refill`은 없음 |
| 플랫폼 VM | stack `cr-platform-b`(12-16 00:42 replace부터), 서버 이름은 `cr-platform`. 저장소, probes, 인증서 백업은 매일 04:00(UTC+9) `/var/backups/cr`(root만 읽음)에 14개까지 남음. 한 번에 85 MB, 디스크 58 GB 중 14 GB 씀(12-16 00:43). 보안 업데이트는 매일 05:00(UTC+9)에만 돌고 재부팅하지 않음(`apt-daily.timer`는 mask, 12-11 05:06 확인), 내부 주소 http://192.168.2.247:8000 |
| 미리 만든 range | 2개(w1 1, w2 1, 12-21 11:14에 다시 정함). 09:57 refresh의 마이그레이션 0037이 둘 다 0에서 1로 올렸고, 누른 뒤 준비까지를 잴 때만 0으로 내렸음. `compute.pool`은 더 읽지 않음. `compute.max_ranges` 4: 번호 1-4. Nova 한도로는 5개이지만 compute 노드가 5번째를 놓지 못함. 플랫폼의 `CR_OPENSTACK_MAX_RANGES=4`(12-10 04:52 `bin/cloud up`) |
| 쓰는 VM | 아무도 range를 열지 않으면 `cr-platform`, `cr-dev` 2대뿐(12-11 06:40 `openstack server list`). 열린 range마다 VM 4대. 5개를 한꺼번에 누르면 4개는 201, 1개는 503 `range_quota_full`(12-10 05:19) |
| 누른 뒤 준비까지 | 미리 켜 둔 w1 range를 받으면 1.69초(12-20 04:48, 응답에 `ready: true`), 보충 빌드는 누른 뒤 2.3초에 보였고 169초 뒤 준비됨. 미리 켜 둔 range가 없으면 w1 96.1, 97.1, 96.5초, w2 111.0초(12-21 09:01-09:15, com01에서 다른 range를 만들지 않을 때, target `w1-board-v9`). `w1-board-v9`는 부팅 디스크의 read-ahead를 128 KiB에서 4 MiB로 늘린 이미지임. w1 target에서 containerd, dockerd, docker compose가 시작한 뒤 첫 로그를 찍기까지 12.7, 9.7, 11.8초(12-21 08:10에 누른 1번)에서 1.1-1.6, 1.4-1.6, 2.2-2.7초로, target의 부팅부터 ready 파일까지가 79.3-80.4초에서 59.7-62.2초로 줄었음. 이제 target보다 kali가 0.5-4.6초, infra가 2.7-4.0초 늦게 준비됨(user-orders #226). `w1-board-v8`로는 w1 109.9, 108.4, 108.2초, w2 111.2초(12-21 07:34-07:48). 그때 w1 target의 `board-up.service`는 중앙값 35.7초에서 28.9초로 줄었지만, 그 앞의 containerd가 9.0-11.6초에서 14.1-15.8초로 늘어 target의 부팅부터 ready 파일까지는 중앙값 81.4초에서 79.3초로 줄었음. containerd가 늘어난 원인은 확인 못 함. WAF는 target의 사이트 포트가 일찍 열려 누른 뒤 104.3-105.7초에서 98.4-100.0초에 준비됨(user-orders #226). `w1-board-v7`로는 w1 109.7, 111.6, 110.6초, w2 116.3, 116.8초(12-21 04:45-06:26), 그 전에는 w1 109.6, 107.4, 108.1초, w2 111.2초, 중앙값 108.8초(12-21 01:43-01:56). 12-21 03:12 배포 뒤 w1을 8번 이어 눌러 109.4, 105.9, 109.1, 111.1, 107.8, 109.8, 108.6, 107.5초(중앙값 108.9초), 이어서 w2 112.7초(12-21 03:12-03:46). Heat가 target의 망, 서브넷, 포트를 먼저 만들고, target 서버는 다른 LAN의 서브넷을 기다리지 않음. 그래서 stack이 생긴 뒤 target 서버를 요청하기까지 6-9초에서 2-4초로, 누른 뒤 target이 ACTIVE가 되기까지 중앙값 34.2초에서 29.8초로 줄었음(user-orders #226). 그 전에는 w1 115.2, 113.3, 114.7초, w2 116.3초, 중앙값 114.9초(12-20 22:26-22:40). range VM은 cloud-init의 부팅 명령에서 timesyncd 설정을 쓰고 timesyncd를 다시 시작함. 그래서 target 시계가 0.34초 어긋난 채 부팅한 range도 target의 마지막 단계(`runcmd`)가 1.44초였음. 바꾸기 전에는 이 단계가 6.7-10.9초 걸린 range가 있었음. 그 range들은 시계 기록을 남기지 않았고, 걸린 시간은 다른 VM에서 잰 slew 속도와 맞음(user-orders #226). 그 전에는 w1 122.7, 126.5, 126.5, 114.0, 115.0, 113.2초, w2 121.5, 116.4초, 중앙값 118.9초(12-20 21:05-21:42). target의 ready 파일부터 준비까지는 바꾸기 전후 처음 4번끼리 중앙값 3.79초에서 0.35초로 줄었음(바꾸기 전 6번은 4.16초, 바꾼 뒤 8번은 0.33초). slot 만들기가 다른 VM 3대의 ready 알림 뒤 slot을 먼저 설정하고, target에 최대 5초짜리 ssh 명령을 이어 걸어 ready 파일을 0.2초마다 봄(user-orders #226). 그 전에는 w1 122.9, 118.2, 121.8초, w2 126.1초, 중앙값 122.3초(12-20 18:55-19:09, target `w1-board-v6`, `w2-corp-v5`). `w1-board-v8` 앞의 `w1-board-v7`과 지금 쓰는 `w2-corp-v6`은 이 둘에서 `/etc/hosts`의 작업용 VM 줄만 지운 이미지임. 그 전 target `w1-board-v3`, `w2-corp-v4`로는 w1 144.5, 131.9, 135.7초, w2 130.7초, 중앙값 133.8초(12-20 17:23-17:38, `cr-kali-bake16`, `cr-waf-bake21`, `cr-infra-bake17`). 그 전 `cr-kali-bake15`, `cr-waf-bake20`, `cr-infra-bake16`으로는 w1 138.5, 153.4, 135.6, 138.5, 141.0초, w2 135.5, 139.3, 137.4, 136.4초(12-20 10:13-15:03). 그때도 target이 가장 늦게 준비됐지만, target의 부팅부터 준비까지가 중앙값 99.5초에서 83.9초로 줄었음. 다른 세션이 com01에서 range를 만드는 동안 누른 w2는 162.9초(12-20 11:58). user-orders #226을 시작하기 전 중앙값은 w1 158.5초, w2 151.3초였음. 30초 목표에는 못 미치고 150초를 넘는 경우가 남음. 새 이미지를 처음 띄운 range는 699.6초(12-20 09:57). 새 WAF, infra 이미지를 처음 띄운 range는 305.1초(12-20 16:40), 새 kali 이미지는 452.6초(12-20 17:11). 12-16에는 w1 162초(혼자 누름, 12-16 00:59, 이미지가 compute 노드에 캐시된 뒤). 새로 구운 `cr-kali-bake14`를 처음 띄운 range는 w1 730초, w2 696초(12-16 00:43에 w1과 w2를 함께 누름). 12-14에는 w1 145초. 새로 구운 `cr-kali-bake13`을 처음 띄운 range는 kali가 10분 넘게 `spawning`에 머물러 679초(12-14 23:24). 12-09에는 w1 159초, w2 153초. acceptance가 w1 3개를 한꺼번에 눌렀을 때 319-329초, 4개는 437-455초(12-09). 반납 뒤 마지막 VM이 `DELETED`가 될 때까지 11.5-14.6초, stack이 Heat 목록에서 빠질 때까지 14.2-18.1초(12-20 23:41부터 12-21 00:48까지 10번). 그중 5번은 kali, WAF, infra가 ready를 알린 뒤 range가 준비되기 전, slot 설정이나 target 대기 도중 반납함. 12-21 00:39 배포부터는 그때 진행 중이던 slot 설정이나 최대 5초짜리 target 대기 한 번만 마저 끝나고(대기 중 반납한 1번은 반납 1.21초 뒤 끝남), 그 뒤로는 target을 기다리지 않음(user-orders #226). target이 준비된 뒤에 도는 마지막 slot 설정은 그 전에 반납을 확인하지 않음. 그 5번 중 12-20 23:44에 누른 1번은 kali, WAF, infra에 보낸 상태 확인이 누른 뒤 97.7초에 끝난 뒤 164.6초까지 플랫폼이 그 range에 보낸 명령이 없었고(0.27초마다 본 기록), 그 뒤 slot 설정이 시작됨. 그 전에 target 대기는 없었음. 이 설정이 target이 준비된 뒤 도는 마지막 설정이었는지와 67초가 빈 원인은 확인 못 함. 코드로 보면 마지막 ready 알림이 그때 왔거나, 그 전에 시작한 단계가 그때까지 끝나지 않았음. 그 사이 0.27초보다 오래 돈 ssh 명령이 없었으므로 ssh 명령에서 멈추지는 않았음. 12-21 03:12 배포부터 플랫폼 로그(`docker logs cr-platform`)에 상자마다 ready 알림을 받은 시각, slot 만들기 단계마다 시작과 끝, 다음 단계 시각, 5초 넘게 걸린 OpenStack 호출이 남으므로 다시 생기면 둘 중 어느 쪽인지 보임. 04:06 배포부터는 알림 줄에 상자가 찍은 시각부터 플랫폼이 받기까지 걸린 초도 남으므로, 알림이 늦었다면 상자가 늦게 보냈는지 가는 길에 묶였는지도 보임. 그 뒤 9번 누르는 동안 알림은 상자가 보낸 뒤 0.00-0.10초 안에 플랫폼에 닿았고 150초를 넘은 경우는 없었음. 반납 직후 다시 누른 range는 다른 slot에서 114.7-118.8초 뒤 준비됨. Heat가 stack을 만드는 도중에 w1 range를 3번 반납함(12-21 04:20-04:28): stack만 생기고 서버가 없을 때(누른 뒤 6.5초), 서버 4대가 모두 `BUILD`일 때(17.6초), target만 `ACTIVE`이고 stack이 `CREATE_IN_PROGRESS`일 때(29.5초). 3번 모두 플랫폼이 반납 1.8-2.2초 뒤 slot 파일을 `deleting`으로 바꾸고 Heat에 삭제를 요청했고, 반납 뒤 그 range에 보낸 ssh 명령은 없었으며 플랫폼 로그에 `building` 단계가 시작된 줄도 없음(17.6초 때 1번은 반납 0.40초 뒤 `refilling` 상태의 단계가 0.03초 만에 아무것도 하지 않고 끝남). slot마다 stack 생성은 1번뿐이었음. stack이 Heat 목록에서 빠지기까지 33.0, 40.2, 29.1초, slot이 `idle`이 되기까지 35.5, 43.3, 31.9초 걸림. 삭제를 요청할 때 `BUILD`였던 서버 7대 중 6대는 `ACTIVE`가 된 뒤 `DELETED`가 됐고, 1대(17.6초 때의 infra)는 `BUILD`에서 바로 `DELETED`가 됨. 준비된 뒤 반납한 4번은 stack이 15.0-17.4초, slot이 14.9-19.1초 뒤 비었음. stack만 생긴 뒤 반납한 range에서도 Nova가 target 서버 1대를 만들고 지움. Heat 기록에서 이 서버의 생성 시작과 stack 삭제 시작은 같은 초(04:20:34)여서 어느 쪽이 먼저인지는 모름. w2는 target 대기 도중 1번 반납함(누른 뒤 109.9초): 반납 0.05초 전에 시작한 5초짜리 target 대기는 반납 4.2초 뒤 target의 ready 파일을 보고 끝났고(플랫폼 로그 `cr-target is set up`), 그 뒤 slot 설정이나 다른 명령은 없었으며, stack은 18.5초, slot은 16.7초 뒤 비었음. 이 4번의 반납 직후 다른 slot에서 다시 누른 range는 w1 110.7, 114.0, 111.0초, w2 119.8초 뒤 준비됨 |
| 역할 이미지 | `cr-kali-bake16`, `cr-waf-bake21`, `cr-infra-bake17` (WAF와 infra는 12-20 16:40 `up`부터, kali는 17:11 `up`부터. WAF와 infra는 range에서 쓰지 않는 패키지를 지우고, cloud-init은 slot의 user data에 필요한 모듈만 한 프로세스로 돌리며, 커널을 initramfs 없이 `quiet`로 부팅함. kali는 같은 cloud-init 설정과 `quiet`만 받고 initramfs는 남김, user-orders #226. kali의 rsyslog는 auditd의 `audit.log`를 직접 읽어 보내고 syslog 플러그인은 끔, user-orders #241. 그 전 12-20 09:56 `up`부터 `cr-kali-bake15`, `cr-waf-bake20`, `cr-infra-bake16`: 굽는 단계에서 첫 부팅의 갱신 작업을 끝내 두고 range에서 쓰지 않는 unit과 timer를 mask함, user-orders #226. 그 전 12-16 03:19 `up`부터 `cr-kali-bake14`, `cr-waf-bake19`, `cr-infra-bake15`: infra가 collector로 보내는 줄을 큐 하나에 넣음, user-orders #217. 그 전 12-16 00:42 replace부터 `cr-infra-bake14`에 user-orders #216의 rsyslog 전달 큐와 재시도. 그 전 `bake13`, `bake18`, `bake13`에 user-orders #210의 상자 알림, infra edge의 요청 기록, WAF의 `X-Upstream-Status`가 들어감). target은 워게임 이미지 `w1-board-v9`(12-21 09:01부터), `w2-corp-v6`(12-20부터). 둘 다 WAF, infra와 같은 부팅 설정으로 뜨고(initramfs 없는 커널, slot의 user data에 필요한 모듈만 한 프로세스로 돌리는 cloud-init), w1 게시판은 부팅 때 `migrate`와 `seed`를 돌리지 않으며 글 날짜는 라운드 시작 때 `reset`이 옮김(user-orders #226). `w1-board-v9`는 `w1-board-v8`에 부팅 디스크의 read-ahead를 4 MiB로 정하는 udev 규칙만 더함. `w1-board-v8`은 `board-db`와 `board`를 함께 띄우고, `board-db`는 MySQL 이미지의 entrypoint 없이 `mysqld`를 바로 띄우며 binary log를 끄고, `board`의 health check는 curl로 봄(user-orders #226). 바로 앞 `w1-board-v8`(w1 버전 9)과 그 앞 `w1-board-v7`(w1 버전 8)은 되돌릴 때를 위해 남음. 그 전 `w1-board-v3`(auth-users 경로 없는 게시판), `w2-corp-v4`(HTTPS 뒤의 WordPress, 12-12)는 되돌릴 때를 위해 남음. 되돌릴 때는 이 이미지로 새 버전을 저장하고 점검함. 처음 구운 `w1-board-v6`, `w2-corp-v5`는 지웠으므로 w1 버전 7과 w2 버전 4가 가리키는 이미지는 없음. user-orders #226에서 시험하고 되돌린 `w1-board-v4`, `w1-board-v5`는 w1의 버전 3, 5가 가리켜 Glance에 남고, 바로 앞 역할 이미지 `cr-kali-bake15`, `cr-waf-bake20`, `cr-infra-bake16`은 되돌릴 때를 위해 남고, 그 전 `cr-kali-bake14`, `cr-waf-bake19`, `cr-infra-bake15`는 12-20에 지움 |
| 문제 없이 워게임으로 연 라운드 시간 | 15분, 1:1과 sandbox 모두. 코드 기본값 `CR_PVP_TIME_LIMIT_SECONDS`이고 VM에서 따로 정하지 않음 |
| 판정 대기 | 라운드가 끝나고 30초가 지나고, range의 로그가 끝까지 들어온 뒤 판정. 로그가 늦으면 5초마다 다시 보고 300초를 더 기다림. 둘 다 코드 기본값(`CR_JUDGE_AFTER_SECONDS`, `CR_LOGS_WAIT_SECONDS`) |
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
- 관리자는 계정 관리에서 학습자 비밀번호를 초기화함. 임시 비밀번호는 한 번만 보이고, 학습자가 비밀번호를 바꾸기 전까지 다른 기능은 막힘.
- admin 비밀번호는 사용자가 직접 바꿈(user-orders #124).

## 12-02 이후 수정 사항

리뷰 에이전트가 학습자처럼 화면을 돌며 결함을 찾고, 그 결함을 고친 뒤 다음 차수 리뷰를 돌립니다. 16차부터 56차까지의 수정을 화면별로 묶었습니다.

| 화면 | 변경 |
|---|---|
| 결과 화면 | 털린 목표에 "탈취" O와 탐지, 대응 O/X만 보임(털리지 않은 목표는 빈칸). 점수와 난이도는 안 보임 |
| 결과 화면 | 12-21부터 판정은 목표마다 3가지 사실임: 털렸는지(target이 판정), 털리기 전에 알림이 났는지, 털리기 전에 막았는지. 막았다는 것은 공격 출발지 IP를 `deny`로 막았거나 WAF가 공격 요청을 라이브에서 막은 것이고, 대응을 보려고 공격 요청을 WAF 버전에 다시 보내지 않음(user-orders #242). 대응 시간은 첫 공격 행동부터 초 단위로 셈 |
| 라운드 시작과 끝 | 시작 버튼을 누른 순간부터 초를 셈. 기권하면 바로 결과 화면으로 감. 판정까지 남은 시간을 보여 줌 |
| range | 학습자는 range를 한 번에 하나만 가짐. 목표를 잃은 range는 `check`로만 판정하는 워게임(w2)이면 다음 라운드를 열지 못하고 반납만 함. `reset`이 있는 워게임(w1)은 라운드마다 값을 다시 정하므로 다음 라운드를 열 수 있음 |
| 복기 | 12-21에 화면과 API를 삭제함(user-orders #242). 라운드가 끝나면 결과 화면을 보고, 지난 라운드의 결과는 내 기록에서 다시 봄 |
| WAF와 IDS 룰 | 콘솔의 IDS 룰 패널, WAF 패널, 룰 테스트와 테스트 버튼을 없앰(12-06). 룰은 터미널에서 고침. reload하면 터미널에는 nginx, suricatasc의 출력과 래퍼의 거절 줄만 나옴. 래퍼는 하한보다 엄격한 limit_req, 플랫폼 기록을 바꾸는 설정(access_log, SecAuditLog, include 등)과 IDS의 `config: logging` 룰, 200000자를 넘는 방어 파일을 적용하지 않음. 라운드 중에는 룰 테스트 결과를 어디에도 보여 주지 않음 |
| 탈취 데이터 제출 | sqlmap 출력 표, CSV, JSON을 붙여 넣어도 받음. 탈취 데이터는 라운드 시작 때 대상의 `reset`이 찍은 값과 정확히 같아야 인정됨 |
| 콘솔 | 첫 화면부터 칸 크기가 고정됨. 코드 글꼴은 JetBrains Mono를 제품에 넣어 씀 |
| Agent | 거절당한 Agent는 다시 시작함. 승인된 학습자는 누구나 공격 Agent, 방어 Agent 라운드를 열 수 있음 |
| 계정 | Turnstile 가입, 비밀번호 변경과 초기화. 비밀번호 해시를 Argon2id로 바꿔 로그인이 빨라짐 |

결함마다 원인과 결정은 `docs/DECISIONS.md`의 해당 날짜 항목에 있습니다.

## 확인 결과

- 2026-12-20 01:03 user-orders #238: 브라우저로 admin 확인. range 1963에서 공격 Agent를 고른 라운드 만들기 화면과 문제 편집기에 봇 칸 이름이 없음(확인 뒤 반납). 화면 캡처는 `~/.cache/fsl-work/shots-238/`.

지난 배포와 그때 확인한 결과는 `docs/STATE.md`의 "Past deploys" 표에 있고, 그 가운데 남겨 둘 측정값은 `docs/TROUBLESHOOTING.md`에 있습니다.

## 남은 문제

- 미리 켜 둔 range가 없을 때 누른 뒤 준비까지 30초 목표에 못 미침(user-orders #226): 지금 w1 96.1, 97.1, 96.5초, w2 111.0초(12-21 09:01-09:15). w1에서는 target이 누른 뒤 89.1-90.9초에 준비되고, kali가 그보다 0.5-4.6초, infra가 2.7-4.0초 늦게 준비되며, 둘 중 늦은 쪽이 준비된 뒤 1.7-3.0초에 range가 준비됨. w2에서는 target이 가장 늦게 준비됨(누른 뒤 110.6초). Heat는 누른 뒤 3-4초에 stack을 만들고, target의 망, 서브넷, 포트를 먼저 만든 뒤 6-8초에 target 서버를 Nova에 요청함. Nova는 요청부터 18-22초 뒤, 누른 뒤 28-32초에 target을 ACTIVE로 만듦. Heat와 Nova의 시각은 초 단위로만 남음. target은 부팅부터 ready 파일까지 w1이 59.7-62.2초, w2가 82.9초 걸림. w1 target은 부팅 디스크의 read-ahead가 4 MiB이고(`w1-board-v9`), w2 target과 역할 이미지는 커널 기본값 128 KiB임. kali의 부팅부터 ready 파일까지는 56.0-57.7초(w2를 누른 1번은 60.4초)로, 12-21 07:34-08:10의 45.5-49.0초보다 길었음. 앱 없이 부팅만 다듬은 Ubuntu VM 하나를 혼자 만들어도 준비까지 33.8, 58.2, 37.4초였고, 58.2초인 1번은 IO pressure 35.6%에서 부팅함. 플랫폼에서 눌러 30초 안쪽으로 잰 길은 미리 켜 둔 range(1.69-2.29초)뿐임. suspend해 둔 range는 만들지 않기로 함(DECISIONS 2026-12-20 「No suspended ranges」). 그 방식은 개발 VM에서 손으로 한 번 resume해 사이트 200과 시계 맞춤까지 23.6초였고, 부분 측정으로는 12-16초로 추정했음. resume 직후 시계가 늦은 동안 찍힌 kali 명령 기록과 Suricata 줄이 예전 시각으로 Elasticsearch에 들어갔음. 누를 때 같은 OpenStack 목록을 두 번 읽지 않고 여러 읽기를 동시에 보내는 변경은 Heat가 stack을 만든 시각을 중앙값 1.3초 앞당겼지만, w1 중앙값은 96.51초에서 95.85초로 0.66초만 줄어 되돌림(12-21 10:01-10:12, DECISIONS 2026-12-21). Heat가 WAF 서버를 Nova에 마지막으로 요청해 infra를 네 번째에서 세 번째로 올린 변경은 infra가 준비되는 시각을 중앙값 2.7초 앞당겼지만, w1 중앙값이 96.72초에서 97.28초로 늘어 되돌림(12-21 10:56-11:08, DECISIONS 2026-12-21). 아직 재지 않은 후보는 kali의 `networking.service` 다듬기(12-20 22:26부터 잰 kali 부팅 9번에서 12.1-14.3초), 역할 이미지에 같은 read-ahead 규칙 넣기임. com01의 디스크 캐시 설정은 관리자 작업이라 사용자가 정함. acceptance는 아직 돌리지 않음.
- 공개된 문제 4개("방어 봇이 지키는 게시판에서 회원 계정 빼내기", "커뮤니티 게시판 방어: Django SQL 인젝션 공격 대응", "방어 봇이 지키는 기업 사이트 장악하기", "기업 사이트 방어: WordPress 플러그인 취약점 공격 대응")의 제목이나 요약은 아직 봇이라고 써 있어, 다음에 저장하려면 Agent로 고쳐야 함.
- `board-path-traversal-static`(user-orders #203 l2): 플랫폼은 선언한 경로를 소문자 그대로 kali의 curl에 넘기고
  (`written_url`), `%2e`는 이제 `.`으로 풀리지 않음. kali의 curl 8.23.0이 16진 글자를 대문자로 바꿔 보내서 probe 요청
  줄은 `/static/admin/%2E%2E%2F%2E%2E%2Fetc/passwd`임. 고치지 않기로 함(DECISIONS 2026-12-13 「Percent-escapes go out
  in the case the attacker's curl writes」): RFC 3986 2.1절이 두 표기를 같은 URI로 보고 대문자를 권하며, 학습자는 화면과
  Kibana에서 실제로 나간 대문자 요청을 보고 룰을 씀.
- w2의 `corp-warm-up`과 점검의 `benign_answered`는 회원가입 응답이 302이기만 하면 가입된 것으로 봄. 그래서
  `w2-corp-v3`에서 회원가입이 모두 `?err=invalid_nonce`로 돌아갔을 때도 부팅 유닛과 정상 요청 줄은 통과했고,
  `corp-rogue-admin` 목표 줄만 실패함(DECISIONS 2026-12-12 「The corp site installs over http」). user-orders #197에
  따라 w2는 동아리 웹사이트로 바뀔 때까지 고치지 않음.

## main에 올리는 절차

main으로 올리는 절차는 `release` 스킬을 따름(user-orders #28). `main`에는 게이트 2 전까지 옛 제품이 있음.

이 문서는 사용자 VPN으로 클라우드에 닿는 세션을 기준으로 씁니다(Keystone http://10.0.0.10:5000, 플랫폼 VM http://192.168.2.247:8000).
