# 아키텍처

이 문서는 지금 코드가 어떻게 나뉘어 있고 한 라운드가 어떻게 흘러가는지 설명합니다.

## 다른 문서는 무엇을 다루나

| 내용 | 볼 곳 |
|---|---|
| 점수 정의 | `docs/DECISIONS.md` 맨 위 "Scoring"과 "Defence" |
| 지켜야 할 것, 작업 방식 | `CLAUDE.md` |
| 설치, 사용법, 운영 명령, 백업과 복원 | `README.md` |
| 클라우드 준비, 역할 이미지 만들기, 플랫폼 VM의 설치와 복구 | `docs/OPENSTACK.md` |
| 워게임 만들기: target 이미지(서비스, 판정 스크립트, Glance 저장), 워게임 화면, 점검, 문제와 직접 해보기, 트러블슈팅 | `docs/WARGAME-GUIDE.md` |
| 클라우드 현재 상태 | `docs/state/now.md` |
| 지난 배포 | `docs/STATE.md` |
| 결정과 그 이유 | `docs/DECISIONS.md`(지금 다섯 단위 구조는 2026-11-21 항목) |
| 2026-11-19 설계. 지금 구조와 다른 부분이 있음 | [specs/2026-11-19-side-split-design.md](specs/2026-11-19-side-split-design.md) |

## 한눈에 보기

### 무엇이 어디서 도나

| 부분 | 어디서 | 하는 일 |
|---|---|---|
| 플랫폼 | 플랫폼 VM 하나. `compose.yaml`의 서비스 `platform`, `bots`, `postgres`, `elasticsearch`, `collector`(filebeat), `kibana` | API와 콘솔, range 준비, Agent 실행, 기록, 로그 수집 |
| range | 할당마다 Heat stack 하나. VM 4개 | 공격과 방어가 실제로 일어나는 곳 |
| `kali` | range의 VM | 공격 박스. 공격 쪽 터미널과 도구, 출발지 주소 |
| `waf` | range의 VM | nginx와 ModSecurity(CRS). 방어 쪽이 WAF 파일을 고침 |
| `infra` | range의 VM | edge 라우터와 그 요청 기록, Suricata 센서, 로그 중계, 정상 트래픽을 보내는 Locust |
| `target` | range의 VM | 워게임의 대상 앱. 목표를 잃었는지 이 앱의 데이터가 정함 |

### 한 라운드의 흐름

할당, posture, 출발지 같은 낱말의 뜻은 아래 "용어" 절에 있습니다.

1. 운영자가 문제를 눌러 그 워게임의 할당을 열고(`POST /api/allocations/`) range 하나를 받음. 준비된 range가 없으면 그때
   만들기 시작하고 할당은 `ready: false`로 열림(걸리는 시간은 `docs/state/now.md`).
2. 운영자가 그 할당 위에 라운드를 만듦. 문제, 매치업, 플레이어를 정함(문제는 Agent 매치업에 꼭 있어야 함).
3. 운영자가 라운드를 시작하면 플랫폼이 다음을 준비함.
   - 라운드가 쓸 문제를 고정함. 문제 없이 연 `pvp`와 `sandbox`는 워게임을 고정함.
   - posture를 적용함. posture가 WAF 엔진 모드를 정하지 않으면 WAF는 `DetectionOnly`로 시작함.
   - 워게임의 판정 스크립트를 돌려 baseline을 읽음. `reset`은 지킬 값(w1은 회원 비밀번호)을 새로 정해 출력하고, `check`는
     시작 때 이미 바뀌어 있던 목표를 출력함. 이미 바뀌어 있던 목표는 그 라운드에서 세지 않음.
   - 출발지 주소를 채우고, 정상 트래픽을 시작하고, Kibana space를 만듦.
4. 라운드가 도는 동안 공격자는 kali에서 대상을 공격하고, 방어자는 WAF 파일과 IDS 룰을 고침.
   - 고친 파일은 reload하면 바로 적용됨. 가상 사용자의 요청량으로 정한 하한보다 낮은 `limit_req`와 플랫폼 기록을 가리는
     변경(로그 설정, 다른 파일 include, `config: logging` 룰)은 거부됨. 정상 요청을 막았는지는 터미널에 나오지 않음.
   - 플랫폼은 사람 방어자가 reload한 WAF 버전에 정상 요청을 다시 보내 봄(replay). 그 버전이 정상 요청을 막거나 `deny`로
     가상 사용자 주소를 막으면 실수로 세고 직전 버전으로 되돌림.
5. 라운드 상태를 주기적으로 확인하는 루프는 없음. 제한 시간과 정상 요청은 플랫폼 안의 타이머가 처리함. 목표를 잃었는지는
   loot를 제출했을 때와 공격 요청 뒤에 확인하고, 새 알림은 정상 요청을 보낼 때와 방어 쪽이 알림이나 상태를 요청할 때 수집함.
6. 제한 시간, 방어 실패(사람 방어자의 실수 3회), 모든 목표 공격 성공, 출발지 소진, 운영자 종료, 기권, 할당 만료,
   Agent 실행 실패로 라운드가 끝남. 어느 이유든 플랫폼은 공격자의 연결을 끊고 `ended`로 바꾼 뒤(`close_round`) 가상 사용자
   트래픽을 멈추고 로그와 대상 데이터를 마지막으로 읽음(`end_reads`).
7. 종료 뒤 `CR_JUDGE_AFTER_SECONDS`(기본 30초)가 지나고 종료 시각까지의 로그가 Elasticsearch에 들어오면 플랫폼이
   판정함. 로그가 늦으면 5초마다 다시 보고, `CR_LOGS_WAIT_SECONDS`(기본 300초)를 더 기다려도 안 들어오면 로그 없이
   판정함. 그 전까지 점수는 `pending`임.
8. 할당이 닫히거나 만료되면 그 range의 stack을 뒤에서 지움. 판정을 기다리는 라운드가 있으면 7번과 같은
   조건으로 로그를 기다린 뒤 지우고, 종료 시각에서 `CR_RETAIN_CLOSED_MINUTES`(기본 60분)가 지나면 더 기다리지 않고 지움.
   워게임의 대기 range가 정한 수보다 모자랄 때만 다시 만듦.

자세한 순서와 조건은 "라운드 흐름" 절에 있습니다.

## 용어

| 용어 | 뜻 |
|---|---|
| range | 할당 하나에 주는 VM 묶음. `pvp`면 두 플레이어가 함께 씀. VM 4개(kali, waf, infra, target)와 LAN 4개로 된 Heat stack `cr-slot-N` 하나 |
| slot | `cr-slot-N`의 N. range를 다시 만들어도 다시 쓰는 번호. Kibana space `soc-logs-N`, 로그 인덱스 `logs-N-*`도 이 번호를 씀 |
| pool | 누르기 전에 워게임별로 켜 두는 range. 수는 워게임 행의 `ready_ranges`(관리자 화면 `/staff`의 "대기 range", 기본 1개, 0도 됨). 있으면 할당을 열 때 여기서 먼저 줌 |
| 할당(`Allocation`) | 운영자에게 range 하나를 내준 기록. KYPO의 sandbox allocation에서 온 이름. 용도는 `round`(라운드), `check`(워게임 버전 점검), `try`(요청 테스트의 작성용 range). 닫히거나 만료되면 stack을 지움 |
| 운영자 | 할당을 연 사람(`Allocation.opened_by`)이나 관리자 |
| 워게임 | target 이미지 하나 위에 목표, 정상 요청, 공격 요청, 초기 IDS 룰을 얹은 번호 붙은 구성. id는 `w1`~`w50`(지금 `w1` 게시판, `w2` 동아리 웹사이트)이고 새 워게임은 비어 있는 가장 작은 번호를 받음. 라운드에 한 번도 쓰이지 않은 워게임은 지우면 행이 없어져 번호가 다시 비고, 쓰인 적 있는 워게임은 지워도 행이 남아 번호를 다시 쓰지 않음. DB의 `Wargame`(이름, 한 줄 소개, 설명, `revision`)과 그 버전 `WargameVersion`(문서 하나, 점검 상태)이 정의함. 문제와 학습자 목록은 통과한(`passed`) 마지막 버전을 씀 |
| 워게임 문서 | 한 버전의 JSON 문서. `image`, `port`, `judge_files`, `ids_rules`, `objectives`, `benign_requests`, `attack_requests`, `missions`. 검사는 `domain/wargames.py`. 내보내기 형식은 `{"wargame": {이름, 한 줄 소개, 설명}, "document": {…}}`이고 예제가 `wargames/w1/wargame.json`, `wargames/w2/wargame.json`. |
| 목표(objective) | 대상 앱에서 공격자가 가져가거나 바꾸려는 데이터. 워게임 문서의 `objectives`에 선언. 잃었는지는 대상의 정답 데이터가 정함. w1은 비밀번호 해시, w2는 비밀번호 해시와 DB trigger가 적은 변경 기록 |
| 문제(`Problem`) | 관리자가 DB에 쓰는 라운드 문제. 라운드 설정(`RoundSetup`)을 가짐. 어느 매치업으로든 열 수 있음. Agent 매치업에는 꼭 있어야 하고, `pvp`와 `sandbox`는 문제 없이도(`Round.problem`이 비어 있음) 워게임의 목표와 케이스로 진행함 |
| 라운드(`Round`) | 용도가 `round`인 할당 위에서 도는 한 판. 단계는 `created → starting → running → ended` |
| 플레이어(`Player`) | 라운드의 공격 쪽이나 방어 쪽을 맡은 사람(`human`)이나 Agent(`bot`). Agent 플레이어는 플레이어 토큰을 가짐 |
| 매치업 | `pvp`는 사람끼리, `def_vs_bot`은 사람이 방어하고 공격 Agent가 공격, `atk_vs_bot`은 사람이 공격하고 방어 Agent가 방어, `sandbox`는 한 사람이 공격과 방어를 모두 맡음 |
| 케이스 | 워게임 문서의 공격 요청(`attack_requests`, 이 요청이 성공했을 때 달성하는 목표를 `objectives`에 적음)이나 정상 요청(`benign_requests`). 라운드는 시작 때 고정한 버전의 요청을 씀 |
| 자유 행동 | 선언된 케이스가 아닌 요청, 도구 실행, 명령, 사이트 패널 요청. 출발지와 시간으로 목표에 묶음. 결과 화면에는 따로 보여 줌 |
| 출발지(`Origin`) | 공격 박스가 요청을 보내는 주소 하나. 방어자가 reload한 WAF 버전의 nginx `deny`가 그 주소를 덮으면 그 버전이 적용된 시각에 소진됨. 가상 사용자 주소도 덮어 되돌리는 버전은 소진하지 않음 |
| 마커 | 요청의 `X-Request-ID` 값. API로 보낸 요청과 케이스에는 플랫폼이 붙임. 알림과 행동을 이 값으로 맞춤. 누구나 이 헤더를 붙일 수 있으므로 알림의 출발지가 그 행동을 보낸 주소일 때만 맞춤(`correlate._sent_from`) |
| loot | 공격자가 대상에서 빼내 플랫폼에 제출한 값. 콘솔의 메뉴 이름은 데이터 제출 |
| baseline | 라운드 시작 때 판정 스크립트가 출력한 내용(`Round.baseline`). 제출한 값을 맞춰 볼 정답과, 시작 때 이미 바뀌어 있던 목표가 들어 있음 |
| edge | infra VM의 라우터와 그 위의 nginx. 공격자와 가상 사용자의 요청이 모두 여기를 지나 WAF로 감 |
| replay | 플랫폼이 WAF 버전에 정상 요청을 다시 보내 막히는지 보는 시험. 실제 WAF가 아니라 cr-waf에 따로 띄운 임시 nginx(scratch)에서 함 |
| posture | 라운드 시작 때의 Suricata 룰과 WAF 파일 텍스트. 문제 행의 `Problem.start_posture`(JSON `{"suricata_rules", "waf_files"}`)에 있음. 비어 있거나 한쪽이 비면 그쪽은 워게임의 초기 IDS 룰과 이미지 그대로의 WAF 파일로 시작함 |
| probes | 룰 테스트에 쓰는 케이스별 요청, 응답, pcap. 워게임 버전의 점검이 `/data/probes/<id>/v<n>/`에 남기고 `bin/backup`이 함께 보관함. 점검이 끝날 때마다 방금 점검한 버전, 통과한 버전 중 최근 2개, 아직 판정하지 않은 라운드가 쓰는 버전만 남기고 삭제함(`wargames.probes_trimmed`) |
| 점검 | 워게임 버전 하나로 range를 새로 띄워 정상 요청, 공격 알림, 목표별 공격 성공을 확인하는 관리자 작업. 기준마다 한 줄(`code`, `subject`, `passed`, `detail`)을 남기고 모든 줄이 통과해야 그 버전이 `passed`가 됨(DECISIONS 2026-12-10 「A wargame version passes only its own check」). 문서에 정상 요청이 없으면 가상 사용자가 볼 페이지를 모아 채우고(`pages_collected`), 공격 요청이 없으면 목표마다 `not_tried`를 적고 통과시킴. 추가 화면으로 만든 워게임이 처음 통과하면 문제 하나를 공개함(DECISIONS 2026-12-24 「A wargame from a name and an image」) |

## 매치업과 문제

### 라운드

라운드 한 판은 range 하나에서 진행됩니다. range에는 kali, waf, infra, target VM 4대가 있습니다.
공격 플레이어와 방어 플레이어가 하나씩 붙고, 플레이어는 사람이거나 Agent입니다.

| 매치업 | 공격 | 방어 | 라운드 내용 |
|---|---|---|---|
| `pvp` | 사람 | 사람 | 관리자가 만든 문제. 문제 없이 열면 워게임의 목표와 케이스 전부이고 시간 제한은 `CR_PVP_TIME_LIMIT_SECONDS`(기본 900초) |
| `def_vs_bot` | 공격 Agent | 사람 | 관리자가 만든 문제 |
| `atk_vs_bot` | 사람 | 방어 Agent | 관리자가 만든 문제 |
| `sandbox` | 사람(만든 사람) | 같은 사람 | `pvp`와 같음. 화면 이름은 Sandbox |

- 메인 화면은 문제마다 카드 3개(1:1, Agent, Sandbox)를 보여 줌. 학습자가 누른 카드의 대전 방식이 다음 화면에 골라져 있고, 거기서 바꿀 수 있음. 문제 없는 `pvp`와 `sandbox`는 API와, 문제가 아직 없는 워게임의 고급 설정에서만 엶.
- `sandbox`는 라운드를 만든 사람이 공격과 방어를 모두 맡아 혼자 함.
- 학습자가 만드는 `sandbox`와 Agent 매치업에서 사람 플레이어는 만든 사람 자신임. 비워 보내면 만든 사람이 맡고, 다른
  계정을 넣으면 `400 creator_unseated`임. 관리자는 어느 계정이든 넣을 수 있음.
- Agent 매치업은 문제가 있어야 함. 없으면 `400 required`임.

### 공격 플레이어와 방어 플레이어가 하는 일

| 쪽 | 도구 | 하는 일 |
|---|---|---|
| 공격 | Kali 터미널, 대상 사이트 창, 공격 API | 사이트를 공격하고, 빼낸 값을 loot로 제출 |
| 방어 | Kibana, WAF 터미널, IDS 터미널, 구성도, 방어 API | WAF 파일과 IDS 룰을 터미널에서 고쳐 공격을 막음 |

- 콘솔에는 맨 위 한 줄, 왼쪽 메뉴, 메모가 있음. 왼쪽 메뉴는 방어가 Kibana, 구성도, WAF, IDS이고 공격이 Kali, 사이트,
  출발지 IP, 데이터 제출임. Sandbox 콘솔에는 두 메뉴가 모두 있음.
- 맨 위 한 줄에는 메인으로 가는 DBA, 상대, 남은 시간, 남은 기회, 기권이 있음. 공격 콘솔에는 남은 기회 대신 지금 쓰는 IP가
  차단됐을 때 그 IP와 "차단됨"이 나옴.
- 콘솔을 열어 둔 동안 라운드가 끝나면 결과 화면으로 넘어감. 이미 끝났거나 끝나는 중인 라운드의 콘솔을 열면("로그 보기") 넘어가지 않음.
- IDS 룰은 IDS 터미널에서 룰 파일을 고친 뒤 `sudo suricata -T`로 검사하고 `sudo suricatasc -c reload-rules`로 적용함.
- WAF 파일은 WAF 터미널에서 고친 뒤 `sudo nginx -t`, `sudo nginx -s reload`로 적용함.
- 결과는 Kibana에서 봄. 라운드가 진행되는 동안에는 목록이 10초마다 새로고침됨. 라운드가 끝나도 그 라운드의 로그를 계속 볼 수
  있고, range가 반납되거나 새 라운드가 시작되면 Kibana 접속을 닫음.
- 라운드가 끝난 뒤에 여는 Kibana는 자동 새로고침을 멈춘 상태로 열림. Discover는 자동 새로고침이 켜져 있으면 Load more를
  막아 최근 500건까지만 보여 줌.
- 끝난 라운드의 Kibana를 열어 두면 콘솔이 10초마다 접속 상태를 확인하고, 접속이 닫히면 Kibana 대신 닫힌 이유를 한 줄로 보임.
- Kibana나 터미널 자리에 오류 페이지가 뜨면 콘솔이 2초 뒤 다시 엶. Kibana가 90초, 터미널이 30초 안에 열리지 않으면 "다시 열기",
  "다시 연결" 버튼이 나옴.
- 방어자의 결과 화면에는 그 라운드의 Kibana를 볼 수 있는 동안 "로그 보기" 버튼이 있음.
- 남의 range에서 플레이한 사람의 결과 화면에는 그 사람이 들어간 새 라운드의 번호와 상태, 콘솔 버튼이 나옴.
- 라운드가 데이터베이스에서 지워진 뒤 결과 주소를 열면 그 라운드의 기록으로 넘어감.
- 라운드 내내 플랫폼이 정상 트래픽을 보냄. 가상 사용자는 워게임의 정상 요청을 되풀이하고, 정상 요청이 없는 워게임에는
  가상 사용자가 없음.

### reload 검사

WAF와 IDS의 reload 명령은 래퍼 스크립트를 거칩니다. 래퍼는 파일을 스냅샷으로 복사해 검사하고, 통과하면 reload합니다.
거부하는 기준(`limit_req` 하한, 로그 설정 변경)과 실수(가상 사용자를 막는 WAF 버전)를 세는 규칙은
[DECISIONS.md](DECISIONS.md) "Current rules"의 Defence에 있습니다. 정상 요청을 막았는지는 터미널에 나오지 않습니다.

- reload 래퍼는 로그 설정을 건드린 파일을 reload 전에 거부함. reload가 도는 동안은 그 파일을 저장할 수 없음.
- 터미널 reload는 스냅샷을 남기고 알림(WAF는 `waf-reload`, IDS는 `ids-reload`)을 보냄. 플랫폼은 알림을 받으면 그
  스냅샷을 새 버전으로 기록함. 알림 하나가 빠져도 그 slot의 다음 알림이 두 스냅샷을 다시 읽음.

자세한 규칙은 아래 "방어 API와 룰 테스트"에 있습니다.

### 라운드가 끝나는 경우

- 시간 제한이 지남
- 목표를 모두 잃음
- 공격 출발지 IP를 모두 소진함(정상 케이스가 한 바퀴 이상 돈 뒤에만)
- 운영자가 끝냄
- 한쪽이 기권함
- 사람 방어자가 실수를 3번 해 방어 실패로 끝남(`defender_failed`)
- range의 반납 기한이 지남(`allocation_expired`)
- 라운드가 도는 중에 Agent 실행이 실패함(`bot_failed`)

### 문제(관리자)

문제에는 워게임, 학습자가 고를 수 있는 Agent 난이도(공개하려면 1개 이상), WAF와 IDS 설정(posture), 제한 시간(화면은 분,
문서는 `time_limit_s`), 제목과 설명, 미션이 들어 있습니다. 문제에는 역할이 없고, 모든 문제를 공격과 방어 양쪽에서 할
수 있습니다. 문제는 워게임의 목표를 모두 쓰고, 가상 사용자와 룰 테스트는 워게임의 정상 요청을 보냅니다. 규칙은
`docs/DECISIONS.md` 2026-12-08 「A problem names wargame, learner seat, bot step, ...」와 2026-12-26 「One problem a wargame, and the learner picks how to play it」에 있습니다.

제목, 요약, 본문에는 공격과 방어가 함께 읽는 상황만 씁니다. 목표 목록, 실수 규칙, WAF가 DetectionOnly로 시작한다는 안내는
range 화면이 플랫폼 문구로 보여 줍니다. 어떤 안내를 보일지는 `wargame_shown.customers`, 문제 목록의
`sets_rule_engine`(문제의 WAF 파일에 `SecRuleEngine`이 있는지), 대전 방식으로 정합니다. 라운드에 문제가 없거나 그 문제에
`SecRuleEngine`이 없으면, 라운드가 시작할 때까지 방어 콘솔의 맨 위 한 줄에도 DetectionOnly 안내가 나옵니다. 다른 사람의
range에 방어로 들어간 사람은 range 화면을 열 수 없으므로, 라운드가 시작할 때까지 콘솔의 Kibana 자리에서 실수 규칙을 읽습니다.

저장할 때 `domain/problems.text_errors`가 제목 줄, 의존 명사 '것',
'-하되', 가운뎃점, 화면에 없는 낱말, 60자 넘는 요약과 500자 넘는 본문을 거절합니다(DECISIONS 2026-12-19).

- 문제 본문은 DB에만 있고 git 저장소에는 없음. 다른 환경으로 옮길 때는 내보내기(`/api/staff/problems/<id>/export/`)와
  가져오기(`/api/staff/problems/import/`)만 씀.
- 관리자 화면(`/staff`)이 아래 API를 그대로 씀. 상단 메뉴의 관리자로 들어가고, 왼쪽 메뉴에 워게임, 계정, range가 있음.
  워게임 화면은 왼쪽 목록에 워게임과 그 문제를 두고, 연 워게임의 이름과 설명 아래 "고급 설정"을 펼치면 사이트, 목표, 요청,
  IDS 룰, 미션, 점검, 문제 탭이 나옴. 연 탭과 문제는 주소에 있음(`/staff/wargames/w1?tab=problems&problem=12`). 문제를 고르지 않고 문제
  탭을 열면 그 워게임의 첫 문제가, 문제가 없으면 새 문제가 열림. 문제 가져오기는 왼쪽 목록의 문제 줄에 있고, 파일에 적힌 워게임과 상관없이 그 줄의 워게임에 넣음. 저장하지 않은 변경은 탭을 옮길 때는
  남고, 다른 문제, 워게임, 화면으로 갈 때는 물어봄(`staff.unsaved`, `router.ts`의 `useLeaveGuard`). 직접 해보기, 워게임 삭제,
  로그아웃은 요청을 보내기 전에 먼저 물어봄(`askToLeave`). 저장하는 동안에는 칸을 고칠 수 없음(`Fields`).
- 문제 편집기는 연 워게임의 문제를 고침. WAF와 IDS 설정은 문제에 값이 없으면 워게임 목록의 `ids_rules`를 읽기 전용으로
  보이고, 수정을 누르면 `CodeEditor`와 `FilePane`으로 고침. 기본값 복원은 `start_posture`를 `null`로 되돌림. 공개는
  지금 쓴 내용을 `published: true`로 한 번에 저장함.
- 비공개 문제는 워게임에 통과한 버전이 없어도 저장됨. `published: true`는 `problem.wargame`에 `wargame_not_checked`로
  거절되고, 화면이 워게임 이름과 점검 탭 링크를 보여 줌.
- 저장한 문제의 직접 해보기는 그 관리자가 연 그 워게임의 range가 있으면 그 range 화면으로, 없으면 range를 열어 그 화면으로 감.
  대전 방식은 Agent, 역할은 방어로 골라 둠.
  `GET /api/problems/<id>/`는 관리자에게 공개 전 문제도 답함.

| 관리자 API | 용도 |
|---|---|
| `GET\|POST /api/staff/problems/`, `GET\|PUT\|DELETE /api/staff/problems/<id>/` | 문제, 라운드 설정, 시작 posture(`start_posture`: `suricata_rules`, `waf_files`)를 한 문서로 저장. `base_revision`이 최신이 아니면 `PUT`은 `409 stale_revision`이고, 문제의 `revision` 하나가 세 부분을 모두 지킴. `DELETE`는 이 문제의 라운드가 끝나지 않았으면 `409 in_use`이고, 끝난 라운드와 기록은 남고, 기록은 문제 제목을 간직함. IDS 룰은 워게임의 룰과 같은 형식 검사(`ids_rule_errors`)를, WAF 파일은 `crs.refusals`를 거치고 거절되면 `line`을 답함. IDS 룰의 `line`은 잘못된 룰이 시작하는 줄 |
| `GET /api/staff/problems/<id>/export/`, `POST /api/staff/problems/import/` | 문제 내보내기와 가져오기. 2026-12-22 전에 내보낸 파일이면 `start_posture`의 `name`을 버리고, `round.posture`는 비었거나 같은 파일의 `start_posture.name`과 같을 때만 버림. 다르면 그 이름의 설정이 파일에 없으므로 `unknown_field`로 거절함 |
| `GET\|POST /api/staff/wargames/`, `GET\|PUT\|DELETE /api/staff/wargames/<id>/` | 워게임 목록(`include_deleted=true`면 지운 것도, `deleted`에 지운 시각, 사이트 주소 `site`, 라운드가 시작할 때의 IDS 룰 `ids_rules`, 방어자가 고치는 WAF 파일 `waf_files`), 만들기, 읽기, 고치기, 지우기. 만들거나 문서를 바꾸면 버전이 하나 늘고 그 버전은 `unchecked`. `base_revision`이 최신이 아니면 `PUT`은 `409 stale_revision`. `image`를 바꾸면, 정상 요청이 모두 점검이 모은 페이지일 때 그 요청을 문서에서 빼서 다음 점검이 다시 모음. 열린 할당이 있거나 그 문제의 라운드가 끝나지 않은 워게임은 `409 in_use`로 지우지 않음. 지우면 그 워게임의 문제도 함께 지움. 라운드 기록도 라운드용 할당도 없던 워게임은 버전, 닫힌 점검 할당, `/data/probes/<id>/`와 함께 행을 지워 번호를 돌려주고, 쓰인 적 있는 워게임은 `deleted`에 시각만 찍음 |
| `GET /api/staff/wargames/<id>/export/`, `POST /api/staff/wargames/import/` | 워게임 내보내기와 가져오기. 가져온 문서는 다음 번호를 받고 `unchecked` 버전으로 저장됨. `?into=<id>`는 버전이 없는 워게임에 첫 버전을 넣음 |
| `GET /api/staff/images/` | target으로 고를 Glance 이미지, 새로 만든 순서. 프로젝트의 `active` 이미지에서 다른 이미지를 만들 때 쓴 이미지(`base_image_ref`가 가리키는 이미지)와, 숫자를 뺀 이름이 역할 이미지(`compute.images`의 이름과 `cr-<역할>-bake1`)와 같은 이미지를 뺌 |
| `POST\|GET /api/staff/wargames/<id>/check/` | 마지막 버전의 점검 시작(`202`, 이미 돌고 있으면 `409 check_running`, range를 더 띄울 수 없으면 `503 range_quota_full`, 비어 있는 range를 만들거나 지우는 중이면 `503 range_not_free_yet`)과 진행 읽기(`state`, 줄 목록). 줄마다 `note`와 `params`가 찾은 것을 값으로 담고 화면이 한국어로 씀. `detail`은 `bin/cloud`가 찍는 영어 한 줄이고 화면은 `note`가 `raw`인 줄(오류, 판정 스크립트 `stat`, `note` 이전에 저장된 줄)에서만 그대로 보여 줌 |

### 사람과 Agent가 쓰는 API

공격 API는 `/api/rounds/<id>/attack/`, 방어 API는 `/api/rounds/<id>/defence/` 하나씩입니다. Agent는 사람과 같은 endpoint를 같은
권한으로 부르고, 터미널도 같습니다. Agent는 Claude Code가 맡고 `bots/cli.py`로 API를 부릅니다.

## 단위

`platform/`은 5개 단위와 함께 쓰는 모듈 3개로 나뉩니다. `training`은 KYPO의 Training Service를 따른
이름입니다(`docs/DECISIONS.md` 2026-11-21).

| 단위 | Django 앱 | 맡는 일 | 모델 |
|---|---|---|---|
| `users/` | `users` | 계정, 로그인, 가입, 승인, 비밀번호 변경, 차단, 플레이어 토큰 | `SignInBlock`, `SignInCount`, `DisabledAccount`, `PasswordChangeRequired` |
| `sandbox/` | `sandbox`(모델 없음) | range: pool, Heat stack, edge, 점프 접속, 바깥 장치를 아는 파일 전부 | 없음 |
| `telemetry/` | `telemetry` | Elasticsearch, 이벤트, 알림, edge 요청 기록 | `Event`, `Detection`, `AlertCursor`, `AccessCursor`, `KeptRequests` |
| `training/` | `training` | 워게임, 문제, 할당, 라운드, 정상 트래픽, 공격 API, 방어 API | `Wargame`, `WargameVersion`, `Problem`, `RoundSetup`, `Allocation`, `Round`, `Player`, `BotRun`, `BotNote`, `RoundRecord`, `CustomerRequest`, `Action`, `ToolRun`, `Origin`, `RuleTest`, `RuleSet`, `Mistake` |
| `scoring/` | `scoring` | 대상의 정답 데이터, baseline, 목표, 점수 | `ObjectiveLoss` |

공통 모듈: `cr/`(설정, 오류, URL, 스키마), `domain/`(Django 없는 규칙 함수), `testing/`(가짜 클라우드, 가짜
range, 문제 팩토리). `training/`은 앱 하나이고 그 안이 `content/`, `round/`, `traffic/`, `attack/`, `defence/`로
나뉩니다.

## 계층

모듈은 자기 계층이나 그보다 낮은 계층만 import합니다(HTTP 계층 제외). `platform/tests/seams/test_imports.py`가 AST로
검사하고, 모델 FK 대상과 마이그레이션 의존성도 같은 순서를 따르는지 봅니다. `platform/` 아래 모듈은 모두 계층이
있어야 하고, 없으면 테스트가 실패합니다.

이름은 그 이름을 정의한 모듈에서 import합니다. 제품 코드는 다른 모듈이 import해 온 이름을 그 모듈을 거쳐 읽지
않고, 테스트의 `monkeypatch.setattr`는 대상 모듈이 정의하거나 자기 코드에서 부르는 이름만 바꿉니다. 이 규칙이 없으면
함수를 다른 모듈로 옮긴 뒤에도 테스트가 옛 모듈의 이름을 바꾸고, 옮긴 코드는 바뀌지 않은 채 돕니다.

| 계층 | 모듈 |
|---|---|
| L0 순수 | `domain/**` |
| L1 경계와 라이브러리 | `cr/changes.py`, `cr/clock.py`, `cr/config.py`, `cr/errors.py`, `cr/logtime.py`, `cr/strings.py`, `sandbox/*`, `telemetry/elastic.py`, `training/attack/cases.py`, `training/attack/tools.py`, `scoring/loot.py`, `scoring/effect.py`, `testing/*`, 모든 `__init__.py` |
| L2 | `users/*` |
| L3 훈련 기록 | `training/background.py`, `training/models.py`, `training/round/player_tokens.py` |
| L4 | `telemetry/*` |
| L5 | `scoring/*` |
| L6 | `training/round/auth.py`, `training/content/catalog.py`, `training/content/problems.py`, `training/content/bot_catalog.py`, `training/content/wargames.py` |
| L7 양쪽 | `training/attack/actions.py`, `training/attack/origins.py`, `training/attack/missions.py`, `training/defence/*` |
| L8 조정 | `training/round/lifecycle.py`, `training/round/allocation.py`, `training/round/site.py`, `training/round/retention.py`, `training/traffic/customers.py`, `training/content/checks.py`, `training/content/trials.py`, `training/content/scratch.py`, `training/round/bot_runs.py`, `training/round/records.py`, `training/round/debrief.py`, `training/round/deadlines.py`, `training/round/due.py`, `training/round/notices.py`, `training/round/reloads.py`, `training/round/watch.py` |
| HTTP | `views*.py`, `serializers.py`, `urls.py`, `cr/urls.py`, `cr/handler.py`, `cr/schema.py`, `cr/settings.py`, `cr/wsgi.py`, `cr/slow_requests.py`, `cr/secure_cookies.py`, `cr/passwords.py`, `terminal_shell.py`, `manage.py`, `management/commands/*`, `apps.py`, 마이그레이션 |

주요 규칙(번호는 `docs/specs/2026-11-19-side-split-design.md` §2의 번호):

1. `domain/`은 표준 라이브러리와 `domain`만 import함.
2. L1은 Django, DRF, 앱을 import하지 않고 서드파티는 `requests`, `yaml`만 씀. 예외는 설정을 읽어 frozen
   dataclass를 만드는 `cr/config.py` 하나임. 원격 실행은 주입받은 runner(`sandbox/runner.py`,
   `sandbox/substrate.py`)로 함.
3. `training/attack`과 `training/defence`는 서로 import하지 않음.
4. 대상의 정답 데이터(`scoring/loot.py`, `scoring/effect.py`)와 `scoring/models.py`는 `scoring/` 안에서만 씀.
   다른 단위는 `scoring/baseline.py`, `losses.py`, `score.py`만 씀.
5. `scoring/`은 `training/models.py` 말고 `training/`을 import하지 않음. 행동과 탐지는 호출하는 쪽이
   `domain.types` 레코드로 넘김.
7. 양쪽 서비스를 함께 import하는 것은 L8 조정 모듈뿐임.
8. HTTP 계층을 빼면 `telemetry/`는 `training/models.py` 말고, `users/`는 `sandbox/` 말고 다른 단위를
   import하지 않음. 두 단위의 view(`telemetry/views.py`, `users/views.py`)는 규칙 10대로 `training/round/auth.py`를 씀.
9. 단위나 `training/`의 부분 경계를 넘을 때는 그쪽의 공개 모듈(테스트의 `SURFACES`)이나 낮은 계층의 모델만
   import함.
10. view와 serializer는 자기 부분, DRF, 모델 파일 `training/models.py`, `telemetry/models.py`, 그리고 테스트의
    `SHARED_TO_VIEWS`인 `cr/errors.py`, `training/round/auth.py`, `training/round/views_base.py`,
    `users/permissions.py`만 import함. 테스트의 `VIEWS_ALONE`대로 관리자 range view(`training/round/views.py`)만
    `sandbox/service.py`를, Kibana 게이트 view(`training/defence/views_kibana.py`)만 `cr/strings.py`를 더 씀.
11. `objective.lost` 이벤트는 `scoring/`에서만 남김(종류 선언은 `telemetry/events.py`).
12. `bots/`, `test/`, `bin/`, `front/`는 `platform/`을 import하지 않음. `/api/`의 클라이언트임.
15. 모델 FK와 마이그레이션 의존성은 같은 앱이나 아래로만 향함: `auth` < `users` < `training` < `telemetry` <
    `scoring`.

서비스는 `cr/errors.py`의 도메인 오류를 던지고 응답을 만들지 않습니다. `cr/handler.py` 하나가 상태 코드와 오류
형태로 바꿉니다.

## 파일 지도

```
openapi/schema.yaml           커밋하는 API 계약(유일하게 커밋하는 생성물)
strings/console.json          콘솔이 보여 주는 한국어(front/에 묶임)
strings/server.json           서버가 쓰는 한국어(Kibana 게이트 페이지, 점검이 공개하는 첫 문제의 요약). 번들에 넣지 않음
bin/
  verify                      schema.yaml 내보내기 → 단위 테스트(프로세스 4개, tests/durations.json의 파일별 시간으로 나눔) → front 타입 검사, 빌드, vitest. 문서만 바뀌었으면 문서를 읽는 테스트만
  acceptance                  test/ 실행. --only로 모듈을 고름
  cloud                       플랫폼 VM의 /opt/cr에서 돌림. up은 그 VM을 체크아웃한 버전과 cloud.yaml대로 맞추고 range를 채움. down은 백업하고 range를 지운 뒤 컨테이너를 멈춤. 관리자 range API를 bots/rest.py로 부르고, 로그인은 `manage.py staff_session`이 만든 1시간짜리 세션으로 함
  bake                        폴더 하나로 이미지를 만듦. `cr_image` property를 단 빌더 VM에서 설치하고 확인한 뒤 Glance 이미지를 만들고 빌더를 지움. 역할이면 install.sh를 돌리고 이름을 cloud.yaml에 적음. target이면 compose.yaml이나 install.sh의 앞뒤로 deploy/image/의 prepare.sh와 finish.sh를 돌리고, 재부팅 뒤 사이트가 답하는지 보고, reset을 2번 돌려 값이 나오는지 확인하고(바뀐 값이 없으면 한 줄로 알림), seal.sh로 흔적을 지운 뒤 id를 찍음. 실패하면 빌더를 남기고, 남은 빌더는 DELETE /leftovers/가 지움. 키 페어와 보안 그룹 cr-bake, Glance에 없는 처음 이미지(deploy/bases.yaml)는 스스로 만듦
  backup  prune               DB 백업(pg_dump custom format), 복원(--restore), 복원할 백업 찾기(--owed), 닫힌 할당 정리
  facts                       origin/dev, 플랫폼 VM, API에서 지금 상태를 읽어 ~/.cache/fsl-work/facts.txt에 씀
  orders-check                user-orders.md와 user-orders-archive.md의 끝남 줄마다 적힌 검사를 돌림
  release-check               release 스킬을 거치지 않은 버전 태그를 거부함
  fetch-geoip                 Elasticsearch ingest-geoip DB(GeoLite2-City)를 deploy/elastic/ingest-geoip/에 받음
  pick-origins                platform/sandbox/declaration.yaml의 internet origins 블록 중 ranking 줄과 나라별 출발지 줄을 Cloudflare Radar 비율로 다시 만들어 출력. 크롤러와 스캐너 운영사 줄(`operator`가 있는 줄)은 만들지 않으므로 붙여 넣을 때 declaration.yaml에 있는 그 줄은 지우지 않음. 비율을 새로 받을 때만 돌리고 출력은 손으로 붙여 넣음
platform/                     패키지 아님. manage.py와 pytest의 작업 디렉터리
  cr/          settings.py(CR_DB_HOST가 있으면 PostgreSQL, 없으면 SQLite)  logtime.py(로그 시각 UTC+9)  slow_requests.py(3초 넘은 요청을 로그에 남김)  passwords.py(비밀번호 해시, OWASP 최소 설정 Argon2id; 예전 PBKDF2 해시는 다음 로그인 때 바꿈)  urls.py  wsgi.py  schema.py(모든 API의 오류 응답 형태)
               secure_cookies.py(HTTPS 요청의 응답 쿠키에 secure를 붙임)
               clock.py     타이머 스레드 하나(heap). 같은 키를 다시 걸면 바뀌고, 지난 시각은 바로 울림. wsgi.py가 띄움
               changes.py   키마다 바뀐 횟수와 condition 하나. 알리는 쪽이 tell, 기다리는 쪽은 본 횟수가 바뀔 때까지 wait(라운드, slot, 할당)
               config.py    경계마다 넘기는 frozen 설정, topology의 센서 목록. 설정을 읽는 유일한 경계 모듈
               errors.py    DomainError와 하위 클래스, 오류 코드
               handler.py   DRF 예외 처리기. 오류 형태 하나
               strings.py   strings/server.json 읽기
  domain/      types.py  traffic.py(공용 가상 사용자 파일 검사, 가상 사용자 배분, limit_req 하한)  verdicts.py(룰 테스트 결과표, 저장만 함)  ids_rules.py(Suricata 룰 형식 검사, 이어지는 줄 합치기)
               wargames.py(워게임 문서와 내보내기 형식 검사)
               collect.py(사이트의 링크를 따라가 정상 요청 만들기. 최대 12쪽, 두 번 물어 같은 2xx를 끝까지 답한 페이지만)
               problems.py(문제 검증)  round_rules.py(매치업, 단계, 종료 조건)
               missions.py(미션의 검사 형식, 기록으로 미션 완료 판정, 워게임의 미션은 Sandbox에서만, 문제가 정한 미션은 모든 대전 방식에서 보임)
               addresses.py(라운드마다 출발지 주소와 가상 사용자 주소를 무작위로 뽑음)
               bots.py(Agent 난이도)
               scoring/  correlate.py  metrics.py(케이스별 알림과 corroborated, 출발지별 자유 행동)  corroborate.py  objectives.py
                         fall.py(loot로 잃은 목표의 시각: 값이 담긴 응답, 고른 행동, 제출 순)
  users/       accounts.py(로그인, 가입, 승인, 삭제. 가입은 이메일 필수이고 `CR_SIGNUP_FROM`에 적은 대역에서 온 요청만, 사용 중지는 DisabledAccount로 승인 대기와 구분)  turnstile.py(Cloudflare Turnstile siteverify 호출 하나, 키가 없으면 꺼짐)  permissions.py(SessionAuthentication, CsrfChecked, IsStaff)
               blocks.py(로그인 차단, SignInBlock. 실패와 가입 횟수는 한 시간짜리 SignInCount 행이고, 셀 때마다 지난 행을 지움)
               관리자 계정 API, 초기 계정 admin(마이그레이션 0002)
  sandbox/     range. 바깥 장치를 아는 파일이 모두 여기 있음
               openstack.py 경계: Keystone/Heat/Neutron REST, 실제 배선 읽기, 재생성 때 기본 룰 적재,
                            target으로 고를 이미지 목록
               suricata.py  경계: 룰 파일, -T 검사, 오프라인 -r 실행, 적용, 기본 룰 적재, 패킷 캡처,
                            터미널 reload 스냅샷 읽기, 로그를 끄는 룰(config: logging) 찾기,
                            통과한 테스트 목록 쓰기, 비우기
               crs.py       경계: WAF 파일 5개 읽기, 검사, 쓰기, nginx -t, reload, 되돌리기, limit_req의 rate와 키 읽기,
                            deny가 덮는 주소(nginx_denied, denied_addresses),
                            터미널 reload 스냅샷 읽기, limit_req 하한 답을 파이프에 쓰기, 임시 인스턴스로 검사와 테스트,
                            통과한 테스트 목록 쓰기, 비우기
               kibana.py    경계: Kibana API, space, 거부 규칙, 초기 설정, 로그 인덱스 패턴
               edge.py      경계: infra nftables pool, spent 집합, conntrack 정리, 사이트 인증서를 edge에 넘기고 그 CA를 kali와 infra의 시스템 CA 저장소에 넣기
               jump.py      경계: 플랫폼 sshd 점프 권한(플레이어와 박스 쌍마다 하나), 키 생성과 보관(같은 박스 주소면 같은 키), 박스 계정의 authorized_keys
               attacker.py  경계: 공격 박스(출발지, set-origin, 명령 기록, 도구 이미지, 실행 중지)
               customers.py 경계: 정상 트래픽을 보내는 infra VM의 Locust(cr-customers.service)와 가상 사용자 주소
               terminals.py 웹 터미널의 tmux 서버(`-L <쪽>-<라운드>`, vm-terminal.sh가 띄움)를 라운드가 끝날 때 닫음
               notices.py   경계: 박스 알림 줄(`cr_notice`). 줄 읽기, 박스가 돌릴 logger 명령, 5141/tcp 리스너
               cloud_config.py  stack_plan.py  declaration.py(+declaration.yaml)  fabric.py
               targets.py(워게임 문서의 image, port, ids_rules로 워게임마다 공용 range 템플릿을 계획에 넣음)
               wiring.py(배선 파싱)  topology.py(구성도: 실제 포트를 `topology.yaml`의 `map` 자리에 그림, 쪽별 필터)  pool.py
               slot_builds.py  slot 빌드와 삭제의 상태 기계(slot마다 JSON 파일 하나, 프로세스 안의 잠금). slot의 타이머가 진행함
               runner.py  substrate.py(runner 묶음. 범위는 range 전체, slot별, 할당별)
               service.py   다른 단위가 쓰는 pool, fabric, slot 호출
               management/commands/  run_on_role
  telemetry/   Event, Detection, AlertCursor, AccessCursor, KeptRequests(판정한 라운드의 edge 요청 기록: 출발지 요청과 행동 마커가 붙은 요청)
               events.py    종류별 스키마와 보는 쪽, append, after, 라운드마다 condition 하나(append가 commit 뒤 깨움)
               stream.py    SSE 스트림의 틀(state, 이벤트 id, 30초 keep-alive. settled를 보내거나 읽는 쪽이 끊으면 끝). 라운드 이벤트 스트림과,
                            바뀔 때마다 state 하나만 보내는 할당 스트림, 관리자 range 스트림, 계정의 라운드 스트림(watched)
               elastic.py   경계: 커서 읽기(ingest 파이프라인이 붙인 `event.ingested`, 곧 Elasticsearch가 문서를 받은 시각 순서로 읽고, 받았지만 아직 검색되지 않은 문서를 위해 30초를 되돌아 읽음. `@timestamp`는 계속 사건이 난 시각. 트래픽은 `@timestamp`로 15초 전까지만), 검색마다 읽는 모듈을 `event.module`로 거름(WAF 접근 로그와 오류 로그는 읽지 않음), edge 요청 기록(`logs-edge-<slot>`), 정규화, ingest 파이프라인 등록
               alerts.py    라운드마다 AlertCursor 하나로 알림 수집과 읽기. 라운드 시작 30초 전부터 끝난 뒤 30초까지 찍힌 알림만 그 라운드에 두고(앞 라운드가 끝난 뒤 30초, 다음 라운드의 시작과는 겹치지 않음), 끝난 라운드는 그 끝까지 쪽수 제한 없이 읽음
               edge_log.py  edge 요청 기록(트래픽, 판정이 쓰는 출발지 요청과 행동 마커가 붙은 요청)
               command_log.py  kali에서 보내 온 명령 기록(auditd)을 commands-<slot> 인덱스에서 읽음
               views.py     이벤트 피드와 그 스트림, 방어 쪽 알림 API와 트래픽 API(Agent, 관리자, 테스트용)   management/commands/  set_up_elasticsearch
  training/    Django 앱 하나. models.py에 Wargame부터 Mistake까지 모든 훈련 기록
               background.py  일을 자기 스레드에서 돌리고 실패를 로그에 남긴 뒤 DB 연결을 닫음. 단위 테스트는 그 자리에서 돌림
    content/   wargames.py(워게임과 버전 저장, revision, 내보내기, 가져오기, 지우기, 통과한 버전 고르기)
               catalog.py(워게임 문서에서 목표, 케이스, 판정을 만들고 공용 가상 사용자 파일 읽기, limit_floor_rpm)  problems.py(중첩 문서, revision,
               내보내기, 가져오기, posture)  checks.py(점검: 자기 range를 띄워 기준마다 줄을 남기고 probes를 남김)
               trials.py(요청 테스트: 워게임마다 작성용 range 하나, 요청 하나를 보내 응답, 표식으로 찾은 알림, 공격에 성공한 목표를 돌려줌)
               scratch.py(관리자 계정과 Agent만 플레이한 워게임을 라운드와 기록까지 통째로 지움. manage.py remove_scratch_wargame)
               관리자 문제와 워게임 API, 학습자 읽기 API
               bot_catalog.py(steps.yaml Agent 난이도 3개 읽기)
    round/     allocation.py  할당 열기, 하트비트, 닫기, 만료(만료 타이머, 하트비트와 열기 때도 만료된 할당 닫기)
               lifecycle.py   라운드 만들기, 참가, 시작, end_if_due(끝낼 조건을 보고 끝냄), 종료와 끝난 뒤 읽기(FINAL_READS), 판정, 기권, 점수
               auth.py        PlayerTokenAuthentication, IsPlayer(side), InRound, IsOperator, OnAllocation
               player_tokens.py  플레이어 토큰 해시, 발급, 회수
               views_base.py  RoundAPIView: view마다 reads_on_demand에 적은 읽기(알림 등)만 그 요청에서 하고, reads_behind에 적은 읽기는 별도 스레드에서 함
               deadlines.py   타이머(cr/clock.py)를 거는 곳: 라운드 제한 시간, 정상 요청 pass, 판정, 할당 만료, 끝나지 않은 시작 되돌리기, 멈춘 range 반납 이어받기, 점검 만료, 보관 기간, slot 만들기와 지우기, Agent가 라운드 뒤에 쓰는 마지막 메모 대기(660초).
                              타이머마다 종류(KINDS)가 있고, 그 종류를 맡은 함수가 등록되지 않았으면 걸지 않고 LookupError를 냄.
                              slot, 할당, range 전체가 바뀐 것을 알리는 곳(cr/changes.py: slot_changed, allocation_changed)
               due.py         타이머가 울리면 하는 일: 제한 시간 종료, 정상 요청 pass, 판정, 할당 만료, 끝나지 않은 시작 되돌리기, 멈춘 range 반납 이어받기,
                              점검 정리, 보관 기간 정리, slot 만들기 한 단계, pool 채우기. 불러올 때 종류마다 맡을 함수를 deadlines에 등록함.
                              플랫폼이 뜰 때 cr/wsgi.py가 start()를 불러 저장소에서 타이머를 다시 걺(arm_from_store)
               watch.py       할당 스트림과 관리자 range 스트림: 바뀔 때마다 state(ready, closed, settled)를 보냄. 계정의 라운드 스트림: 그 계정의 라운드나 빈 자리가 바뀔 때마다 state를 보냄
               reloads.py     터미널 WAF reload를 받는 라운드 쪽: 버전 기록, deny 검사, 그 버전의 deny가 덮는 출발지 IP 소진,
                              정상 요청 replay(라운드마다 하나씩, scratch가 바쁘면 기다림), 실수가 나오면 이전 버전으로 되돌림
               notices.py     박스 알림을 종류마다 처리: ready와 failed는 slot 만들기, waf-reload와 ids-reload는 버전 기록,
                              waf-floor는 하한 답, edge-loaded는 edge 집합, run-exited는 끝난 실행, request-done은 관찰.
                              slot과 종류마다 하나만 돌고 하나만 기다림. 어느 알림이든 두 reload 스냅샷을 다시 읽음
               site.py(사이트 패널 프록시)  views.py(라운드, 할당, 관리자 range API)
               retention.py   닫힌 지 CR_RETAIN_CLOSED_MINUTES(기본 60분)가 지난 할당을 라운드, 이벤트, 알림과 함께 지움.
                              지우기 전에 시작한 라운드마다 RoundRecord를 남김. 할당이 닫힐 때 거는 타이머(due.prune_due,
                              90일 지난 RoundRecord도 지움)와 manage.py prune(drop)이 부름
               bot_runs.py    Agent 실행: 시작 때 Agent 플레이어마다 BotRun, 실행기의 수령(토큰 발급), 메모, 종료
               records.py     라운드 기록(점수 고정, 90일 보관)
               debrief.py     라운드 로그: records.keep이 기록의 debrief에 씀. 이벤트(명령과 실수 포함), 보낸 요청, 알림(엔진, 룰,
                              출발지마다 개수), 적용한 룰 버전, Agent 메모를 목록마다 시각 순으로 담음. 점수는 기록의 score에
                              있음. 읽는 화면과 API는 없음(user-orders #258)
    traffic/   customers.py   정상 케이스와 정상 트래픽(사람은 정상 요청 중 GET과 미리 받는 페이지를 읽고, 쓰는 요청은 계획마다 한 번)
               customers.yaml  모든 워게임에 같은 가상 사용자: 사람 수, 출발지 가중치, 브라우저, 크롤러와 스캐너, 초당 요청 수
    attack/    actions.py     공격 API의 모든 동작, 가상 사용자 전송, 명령 기록, 공격 쪽 터미널
               origins.py     출발지 pool, WAF 버전의 deny로 소진(spent_by_deny), 출발지 옮기기, edge 집합
               missions.py    미션 줄(단계와 목표), 로그를 읽을 때마다 새로 끝난 단계를 mission.done 이벤트로 남김
               cases.py       케이스 요청 만들기와 발사(X-Request-ID 마커)   tools.py  도구 인자
    defence/   rules.py       IDS 룰과 WAF 파일: 읽기, 검사, 테스트, posture 적용, WAF 쓰기, reload, 버전,
                              두 터미널의 reload 기록, 실수 검사(deny_checked, replay_checked), 직전 버전 되돌리기
               ruletest.py    검사 → probe 묶음 → 오프라인 실행 → 판정표
               mistakes.py    사람 방어자의 실수(deny가 가상 사용자 주소를 덮음, 버전의 replay에서 WAF가 정상 요청을 막음)
                              기록과 남은 기회
               terminal.py    방어 쪽 점프 권한 2개(WAF, IDS)    kibana_gate.py  views_kibana.py  Kibana 게이트
    management/commands/  prune  remove_scratch_wargame(연습으로 만든 워게임을 통째로 지우고 번호를 돌려줌)
  scoring/     ObjectiveLoss. 대상의 정답 데이터를 읽는 유일한 단위
               loot.py      경계: 판정 스크립트 /opt/range/reset 실행(소유자와 권한 확인, 120초), 제출한 loot 읽기와 값 맞추기
               effect.py    경계: 판정 스크립트 /opt/range/check 실행과 그 출력 읽기
               baseline.py  라운드 시작 baseline, 비밀값 가리기
               losses.py    loot 제출(목표마다 데이터가 나간 시각을 정함), 제출하지 않은 값이 보관한 응답에 있으면 끝난 뒤 목표를 잃음, 대상의 `check`로 변경 관찰, 목표, 방어 실패 때 남은 목표를 penalty로 잃음
               score.py     점수, 종료 시각까지 자르기
  testing/     fakecloud.py  fakes.py(가짜 runner, 가짜 ES)  fakerange.py  factories.py(영어 자리표시 문제)
  tests/       domain/  seams/  users/  telemetry/  scoring/  training/{content,round,attack,defence}/  contract/
               test_*.py(배포 파일, compose, 역할 이미지, 경계 검사 등)  durations.json(bin/verify가 파일을 나눌 때 읽는 파일별 실행 시간)
  entrypoint.sh  range-certificate.sh(플랫폼이 시작할 때 사이트 인증서와 그 CA가 없으면 만듦)  nginx.conf  nginx-tls.sh(인증서가 있으면 443 listen과 TLS 설정을 씀)  nginx-proxies.sh(`CR_TRUSTED_PROXIES`의 주소마다 `set_real_ip_from`과 신뢰 목록을 씀)  vm-terminal.sh  terminal_shell.py(vm-terminal.sh가 실행 중인 플랫폼에 셸 주소를 물음)  tmux.conf  Dockerfile
bots/          tools.py  rest.py  calls.py  shell.py  cli.py  play.py(쪽별 시스템 프롬프트)  signin.py  prompts/
               launcher.py(bots compose 서비스)  watch.py(방어 실행에 보낼 새 소식)  relay.py(실행별 프록시. 속도와 허용 동작을 제한)
               pace.py  Dockerfile
test/          라이브 acceptance. plays.py가 bots/rest.py로 할당과 라운드를 돌림
apps/<app>/    대상 앱(`apps/board`: w1의 Django 게시판. 디렉터리 이름은 이미지 이름임. w2는 VM에 바로 설치하므로 여기 없음). 버전과 취약한 설정은 Dockerfile의 ARG이고 워게임이 정함
wargames/w<n>/  예제 w1, w2만: wargame.json(내보낸 워게임 문서, bin/cloud up이 워게임을 담은 적 없는 저장소에 가져옴)
               REQUESTS.md(문서의 요청마다 붙은 설명. JSON에는 주석이 없음)  compose.yaml(apps/<app> 빌드와 그 build args)
               image/(그 워게임의 target 이미지를 만드는 폴더. image.yaml, install.sh. w1: compose.yaml, compose.init.yaml(빈 볼륨에 DB를 만드는 첫 시작), range/reset.
               w2: server/(nginx, PHP, MariaDB 설정), range/reset, check, judge.sql(변경을 적는 trigger), boot/site-ready.service(페이지 4개를 미리 여는 시작 유닛). w2의 사이트 파일과 DB는 저장소에 없음. 만드는 법은 docs/WARGAME-GUIDE.md, 시험은 tests/scoring/test_example_judges.py)
wargames/example-shop/  가이드에서 따라 하는 쇼핑몰의 이미지 폴더. bin/cloud up은 가져오지 않음
deploy/        roles/<kali|waf|infra>/(역할 이미지를 만드는 폴더)  image/(모든 target 이미지에 bin/bake가 쓰는 파일. prepare.sh(부팅 줄이기, Docker), finish.sh(시작 유닛, 판정 스크립트), site.service, site-ready.service, reset(`rotate` 명령으로 값을 새로 만들고 `values` 명령이 찍은 줄을 판정 값으로 바꿈), asked-once.sh, seal.sh(흔적을 지우고 확인함), boot/(cloud-init 설정과 유닛은 deploy/roles/waf/를 가리키는 링크))  range/topology.yaml(모든 워게임의 공용 range와 구성도 자리)
               host/(플랫폼 VM의 /etc 파일과 bin/cloud up이 sudo로 돌리는 setup.sh)  bases.yaml(처음 이미지의 주소)
               openstack/(cloud.example.yaml)  suricata/  filebeat/
               elastic/(ingest pipeline, ingest-geoip/)  kibana/
front/         Vite, TypeScript, Preact 콘솔. platform/Dockerfile의 node 단계가 빌드하고 nginx가 /srv/front로 내줌
  src/theme/   tokens.css(색, 글꼴, 크기, 간격, 둥글기, 그림자 값)  components.css(모든 컴포넌트 클래스)
  src/ui/      props만 받아 클래스를 그리는 작은 컴포넌트: Button, Badge, Card, Hero, Table, Field, Notice, Shell(TopNav,
               PageShell), Console(Rail, Pane, PaneHeader, AsideCard), Site, Editor, EditorParts(관리자 편집기 부품), Ops, Tiles, Text, Icon,
               ConfirmButton(두 번 눌러 확인), InView(조건이 맞으면 화면에 보이게 스크롤), Task,
               ToolFrame(Kibana와 터미널 iframe. 가려진 동안에는 키보드 포커스를 가져가지 못함. `frameFailed`는 브라우저나 nginx의 오류 페이지가 떴는지 봄)
               looks.ts     단계 색. classes.ts  cx(클래스 이름 잇기). index.ts에서 모두 내보냄
  src/panes/   2026-11-19 설계 문서 §13의 패널. 각자 api/의 훅으로 데이터를 받고 ui/로 그림. pages/는 import하지 않음
               Kibana  Terminal(Kali, WAF, IDS가 패널 하나씩)  Site  Map(+map-symbols/)
               Origins(출발지 IP, 고를 IP 목록)  Loot  Score(결과 페이지가 씀)
               Missions(레드팀 메모의 단계와 목표, AttackState.missions)
               Brief(useRoundBrief: 메모에 보일 라운드 문제나 워게임 설명, range 화면의 ProblemText)  Mistakes(사람 방어자의 실수 줄을 만드는 addressList, mistakeText, mistakeLines. 결과 화면의 Score가 씀)
               registry.ts  패널 id → 컴포넌트 표  phase.ts(Kibana, 터미널, 사이트가 보는 라운드 단계)
               staff/  WargameProblems(워게임의 문제 탭: 고른 문제, 없으면 첫 문제나 새 문제)  ProblemEditor(직접 해보기, 공개 포함)  ProblemImport(문제와 워게임 JSON 가져오기)
                       StartPosture(문제의 WAF와 IDS 설정: 워게임의 설정을 읽기 전용으로 보이거나 그 자리에서 고침)
                       MissionsEditor(문제의 미션, 워게임의 Sandbox 미션)
                       WargameList(워게임과 그 문제 목록)  WargameEditor(이름, 설명 칸과 "고급 설정"으로 접어 둔 워게임 문서의 탭, 점검)
                       QuickWargame(이름과 이미지 칸, 만들기, 고급 설정, 걸린 시간, 통과하지 못한 점검 줄. 새 워게임과, 이 화면으로 만들어 아직 통과한 적 없는 워게임)  ImageField(이미지 고르기)
                       wargamePlace.ts(주소에서 워게임, 탭, 문제 읽기)  ReadyRanges(대기 range 개수)
                       WargameRequests(정상 요청, 공격 요청, 요청 테스트 응답)  wargameRange.ts(작성용 range와 점검 읽기)
                       CheckPanel(점검의 실행 버튼과 결과: 묶음 5개 중 줄이 있는 묶음, 실패한 묶음만 펼침, 알림은 엔진 이름과 룰 번호)
                       wargameDocument.ts(워게임 문서 타입, 요청을 HTTP 원문으로 읽고 쓰기, 목표에서 판정 스크립트 계산)
                       document.ts(문제와 posture 문서의 타입, 빈 라운드 설정, 분과 초)
  src/pages/   얇은 배치: 어떤 패널을 어디에 둘지. Login  Signup  Home  RoundLobby(range 화면: 문제 설명, 목표, 대전 방식, 역할, Agent 난이도, 라운드 표)  RoundByHand(관리자만 보는 고급 설정: 대전 방식, 문제, 플레이어, 외부 Agent)
               RoundAttack(sandbox 라운드면 두 경로 모두 SandboxConsole)  RoundDefence  Result
               Records(내 기록 목록과 기록 한 건)
               Password(비밀번호 바꾸기. 바꿔야 하는 계정은 바꾸기 전까지 대부분의 API가 `password_change_required`로 거부됨)
               staff/(Wargames  Users  Range)
               roundText.ts(라운드 이름, 끝난 이유 문구)  rangeAsk.ts(range 페이지에서 고른 문제와 대전 방식을 기억)
  src/console/ Console.tsx(layouts.ts의 선언대로 왼쪽 메뉴와 본문을 그림. 메뉴 항목에 공격이나 방어가 적혀 있으면 레드팀, 블루팀 묶음으로 그림)  Memo.tsx(본문 왼쪽 아래 둥근 버튼과 문제 메모: 제목과 요약, 누르면 본문, 레드팀이면 미션과 닫혔을 때 달성 수. 열린 칸이 공격 쪽이면 공격 메모를, 방어 쪽이면 방어 메모를 보임. 상태는 공격과 방어에 따로 localStorage에 둠)  RoundHeader.tsx(콘솔 맨 위 한 줄. 라운드가 끝나면 useResultOnceOver가 결과 화면으로 보냄. 사람 방어자의 남은 실수 기회 줄은 useMistakesFact, 시작 전 DetectionOnly 줄은 engineFact)
               roundOver.ts(라운드가 끝났는지와 끝난 이유를 한곳에서 판단)
  src/shell/   AppPage.tsx(상단 메뉴와 페이지 틀)  StaffPage.tsx(관리자 화면의 왼쪽 메뉴)  AuthCard.tsx(로그인과 가입 카드)  Turnstile.tsx(Cloudflare Turnstile 위젯 불러오기)
  src/api/     client.ts(CSRF 갱신, 90초 제한, 오류 형태)  follow.ts(라운드마다 이벤트 스트림 하나, 다시 붙으면 상태 다시 읽기, 할당 heartbeat)  watch.ts(모든 EventSource를 열고, 끊기면 다시 붙음. 할당 스트림, 관리자 range 스트림, 계정의 라운드 스트림)
               hooks.ts(useResource, useEvents 등)  serverClock.ts(응답 Date 헤더로 맞춘 서버 시각)
               schema.d.ts(생성, 커밋 안 함)
  src/         layouts.ts(공격 콘솔, 방어 콘솔, sandbox 콘솔의 왼쪽 메뉴 순서)  routes.ts(경로 표. `access`가 `visitor`인 메인 화면은 로그인하지 않아도 보이고, 문제를 누르면 로그인한 뒤 `/?problem=<id>`로 돌아옴)  nav.ts(상단 메뉴와 관리자 왼쪽 메뉴 표)  onceFree.ts(반납한 range가 아직 비워지는 중이면 5분까지 다시 요청)
               strings.ts(t(key, params), strings/console.json 읽기)  links.ts  router.ts  format.ts
               wargame.ts(워게임 이름과 설명)  matchups.ts(대전 방식 목록, 타입은 스키마의 enum)
               roundMemory.ts(페이지 사이에 넘기는 라운드 정보: 라운드 줄, 목표, 대전 방식, 끝난 이유, 점수)  elapsed.ts(기다린 초 세기)
               botRun.ts(Agent 실행 상태 문구)  App.tsx  main.tsx
  src/testing/ setup.ts(테스트가 끝날 때마다 모듈마다 forget… 함수를 부르고 storage, 쿠키, 주소, 화면을 지움)
               setup.test.ts(모듈 수준에 let이나 빈 Map, Set을 두는 파일마다 setup이 그 forget… 함수를 부르는지)
               serve.ts(가짜 API 응답과 받은 요청 기록)  round.ts(진행 중인 라운드 하나의 가짜 응답)  signedIn.tsx(로그인한 사용자로 그리기)
               page.ts(버튼과 입력 칸 찾기, 누르기, 입력하기, 내려받은 파일)  fakeEventSource.ts(가짜 이벤트 연결)
               slop.ts(문구 검사가 쓰는 패턴)  sources.ts(소스를 글로 읽는 테스트가 볼 파일 목록)
  layout/      check.mjs(npm run layout: 가짜 응답으로 띄운 콘솔의 화면 배치를 Chromium으로 확인)
  mock/        개발 서버(npm run dev)에서만 쓰는 가짜 /api/ 응답. fixtures/에 화면별 응답, 영어 자리표시.
               data/에 fixtures가 읽는 JSON(images.json, w1과 w2의 점검 결과: 실제 플랫폼에서 받은 한국어 결과를 지금 줄 모양으로 옮긴 것)
```

### 화면 바꾸는 법

| 변경 대상 | 고칠 파일 |
|---|---|
| 색, 글꼴, 크기, 간격, 둥글기(지도 포함) | `front/src/theme/tokens.css`. 지도 아이콘(`panes/map-symbols/node-*.svg`)은 색과 둥글기를 `var(--map-…)`로 적고, `panes/Map.tsx`가 그리기 전에 토큰 값으로 바꿔 넣음. cytoscape의 모서리, 글꼴 크기, 투명도도 `--map-…` 토큰에서 읽음 |
| 카드, 버튼, 표 같은 모양 | `front/src/theme/components.css`. 페이지와 패널에는 스타일이 없음(진행 막대 너비만 예외) |
| 콘솔의 왼쪽 메뉴 순서, 패널 추가와 제거 | `front/src/layouts.ts`의 한 줄 |
| 페이지에 어떤 패널을 둘지 | `front/src/pages/<페이지>.tsx` |
| 경로, 상단 메뉴 | `front/src/routes.ts`, `front/src/nav.ts` |
| 문구 | `strings/console.json`. 화면 문구는 모두 `t(key, params)`로 나옴. `strings.ts`는 값 안의 `{@키}` 참조를 풂 |
| 패널이 보여 주는 데이터 | `front/src/panes/<패널>.tsx`와 `front/src/api/hooks.ts`. 서버 응답은 `openapi/schema.yaml`이 정함 |

`front/`에서 `npm ci && npm run types && npm run dev`로 띄우면 `mock/`의 가짜 응답으로 모든 화면을 볼 수
있습니다. 지도 선 굵기와 라벨 여백 같은 cytoscape 수치 일부와 아이콘 안 그림의 선 굵기는 토큰을 쓰지 않고
`panes/Map.tsx`와 SVG 파일에 숫자로 적혀 있습니다.

## 격리 경계

바깥 시스템 하나는 파일 하나만 압니다. 그래서 한 부분을 하루 안에 갈아 끼울 수 있습니다.
`platform/tests/seams/test_isolation_seams.py`가 경계마다 패턴 하나를 두고 `platform/`, `front/src`, `bots/`,
`test/`, `bin/`을 훑습니다. 테스트가 실패하는 경우는 다음과 같습니다.

1. 패턴이 주인 파일과 아래 예외 밖에서 나올 때
2. 주인 파일에서 패턴이 사라졌을 때
3. 테스트의 예외 목록이 아래 표의 예외 칸과 다를 때
4. 예외 파일에서 그 예외에 허용된 경계의 패턴이 더는 나오지 않을 때
5. 예외 목록의 파일이 저장소에 없을 때
6. 아래 표가 예외 파일을 허용된 경계의 줄에만 적지 않았거나, 경계마다 한 줄이 아니거나, 주인 파일을 적지 않았을 때

예외 칸은 닫힌 목록입니다. 예외를 새로 늘리지 않습니다.

| 대상 | 주인 파일 | 코드에 남은 예외 |
|---|---|---|
| Elasticsearch(검색, ingest 파이프라인 등록, 판정이 읽는 edge 요청 기록 `logs-edge-<slot>`) | `telemetry/elastic.py` | Elasticsearch 설정 자체를 보는 acceptance 검사 `test/test_origin_placement.py` |
| 패킷 캡처(`tcpdump`) | `sandbox/suricata.py` | 없음 |
| Suricata 프로세스(`-T`, `suricatasc`, reload, af-packet) | `sandbox/suricata.py` | 공용 range `deploy/range/topology.yaml`의 센서 장치 `cr-ids`가 룰 파일과 reload 명령을 적음 |
| CRS/ModSecurity 설정과 nginx reload | `sandbox/crs.py` | `cr/config.py`의 기본값(WAF 파일 경로, reload 명령). 공용 range `deploy/range/topology.yaml`의 WAF 장치 `cr-waf`가 `files:`(방어 쪽이 고치는 WAF 파일)와 reload를 적음. acceptance 드라이버 `test/plays.py`가 WAF 터미널로 WAF 파일에 CRS 룰 텍스트를 씀 |
| Kibana API | `sandbox/kibana.py` | `platform/nginx.conf`: 거부할 Kibana API 경로, space 안 API 호출을 `kibana-gate`로 넘기기, `api/spaces/space` 직접 응답. `front/src/panes/Kibana.tsx`가 Kibana localStorage 키를 미리 씀 |
| 로그 인덱스 패턴(`logs-*`) | `sandbox/kibana.py` | `cr/config.py`의 기본값 |
| range 노드 이름(`cr-kali`, `cr-waf`, `cr-infra`, `cr-target`) | 없음(설정으로 넘김) | `cr/config.py`의 기본값. `platform/entrypoint.sh`가 `vm-terminal.sh cr-kali attack`, `vm-terminal.sh cr-waf defence`, `vm-terminal.sh cr-infra ids`를 띄움 |
| OpenStack API와 실제 배선 | `sandbox/openstack.py`(파싱 `sandbox/wiring.py`, 이름 `sandbox/topology.py`) | 없음 |
| infra 라우터의 nftables 집합과 사이트 인증서(`edge-certificate`, `/etc/nginx/edge-tls`) | `sandbox/edge.py` | `deploy/roles/infra/edge.nft`가 `pool`, `spent` 집합을 선언 |
| 플랫폼 점프 호스트와 박스 계정 키 | `sandbox/jump.py` | `platform/entrypoint.sh`가 점프 호스트의 `authorized_keys`를 만듦 |
| 공격 박스 | `sandbox/attacker.py` | 없음 |
| 정상 트래픽 프로그램(infra VM의 `cr-customers` 유닛, 계정, 기록) | `sandbox/customers.py` | 없음 |
| 박스 알림 줄(`cr_notice`, 줄 모양과 받는 포트) | `sandbox/notices.py` | 없음. 보내는 쪽 `deploy/roles/`의 래퍼와 rsyslog 설정은 검사 범위 밖 |
| 대상의 정답 데이터 | `scoring/loot.py`(판정 스크립트 `/opt/range/reset`), `scoring/effect.py`(판정 스크립트 `/opt/range/check`). 두 판정 스크립트는 target VM에서 돌림 | 없음 |

- 플랫폼은 WAF 접근 로그와 오류 로그를 읽지 않음. 두 로그의 이름이 나오는 코드는 방어자 Kibana의 필드 스크립트를 만드는
  `sandbox/kibana.py` 하나이고, 플랫폼의 검색은 모두 읽을 모듈(`suricata`, `modsecurity`, `edge_record`, `kali_audit`)을
  적음. `platform/tests/seams/test_waf_log_unread.py`가 지킴(DECISIONS 2026-12-13).
- 바깥 장치를 아는 파일은 모두 `sandbox/`에 있고 `telemetry/elastic.py`, `scoring/loot.py`, `scoring/effect.py`만
  예외임. 공격 쪽(Kali)과 방어 쪽(WAF와 센서 호스트의 `analyst`) 터미널이 같은 점프 권한(`sandbox/jump.py`)을 쓰고,
  `training/attack`과 `training/defence`는 서로 import하지 않으므로 공용 경계가 어느 한쪽에 있으면 안 됨.
  박스 주소, runner, 계정은 호출하는 쪽이 넘김.
- `sandbox/openstack.py`는 slot을 다시 만들 때 워게임 문서의 `ids_rules`를 그 slot의 기본 룰로 적재함
  (`sandbox.suricata.seed`). 라운드를 시작할 때마다 문제의 posture에 있는 IDS 룰을, 없으면 이 기본 룰을 다시 적재함.
  그래서 한 할당에서 앞 라운드가 고친 룰이 다음 라운드로 넘어가지 않음.

## 라운드 흐름

```mermaid
sequenceDiagram
  participant O as 운영자
  participant R as training.round
  participant D as training.defence
  participant S as scoring
  participant A as training.attack
  O->>R: POST /api/allocations/ {wargame}
  R-->>O: allocation, slot, ready
  O->>R: POST /api/allocations/<a>/rounds/ {problem, matchup, players}
  R-->>O: round, bot_tokens(한 번만)
  O->>R: POST /api/rounds/<r>/start/
  R->>R: 스냅샷 고정(문제. 문제 없는 pvp와 sandbox는 워게임)
  R->>D: posture 적용(센서 전부, WAF). posture가 적지 않은 IDS 룰은 slot 기본 룰, WAF 파일은 이미지 그대로의 파일(`crs.stock`)로 되돌린 뒤 버전 1 기록. WAF는 posture가 SecRuleEngine을 적지 않으면 DetectionOnly로 시작
  R->>S: 판정 스크립트 reset과 check로 baseline 읽기
  R->>A: 출발지 pool 채우기(edge의 pool)
  R->>R: Kibana space, infra VM의 정상 트래픽 시작
  loop 라운드가 도는 동안(타이머, API 요청, 박스 알림이 아래 일을 시작함)
    R->>R: 타이머: 제한 시간(ends_at), 정상 요청 pass(시작 때 바로, 그 뒤 60초마다, pass마다 가상 사용자 기록 읽기와 종료 조건)
    R->>D: 방어 알림과 방어 상태 요청이 알림을 수집함
    R->>S: 공격 요청과 케이스, edge의 request-done 알림, kali의 run-exited 알림 뒤 `check` 변경 관찰과 종료 조건, loot 제출 뒤 종료 조건
    R->>D: WAF의 waf-reload 알림: 버전 기록, deny 검사, deny가 덮는 출발지 소진, 종료 조건, replay와 실수 검사(실수면 직전 버전으로 되돌림)
    R->>A: 공격 상태 요청과 공격 플레이어의 이벤트 읽기가 명령 기록과 미션을 읽음, 도구 출력 요청이 끝난 실행을 닫음
  end
  R->>R: close_round: 공격자 끊기(edge의 origin 비움, 도구 실행 중지), ended로 바꿈
  R->>R: end_reads: 가상 사용자 중지, 마지막 읽기(다른 읽기가 쥔 잠금만 기다림), 터미널 권한 회수
  R->>S: 판정 타이머(judge_late): 끝난 뒤 읽기가 끝난 뒤, 종료 시각에서 CR_JUDGE_AFTER_SECONDS가 지나고 range의 로그가 종료 시각까지 들어오면(상한 CR_LOGS_WAIT_SECONDS) 늦게 온 알림을 수집하고 목표를 정함
  O->>R: GET /api/rounds/<r>/score/
```

- 라운드를 시작하려면 다음 조건을 모두 채워야 함. 괄호는 채우지 못했을 때의 오류 코드임.
  - 사람 플레이어 자리가 모두 찼음(`players_open`).
  - Agent 플레이어가 있으면 동시에 도는 Agent 실행(`CR_BOT_RUNS_MAX`)에 자리가 남아 있음(`bot_runs_full`).
  - 관리자가 아닌 플레이어가 진행 중인 다른 라운드에 들어가 있지 않음(`playing_elsewhere`).
  - 할당이 열려 있고(`allocation_closed`) slot이 준비돼 있음.
  - 그 할당에서 목표를 잃은 적이 없음(`objective_fallen`). `judge_files`에 `reset`을 적은 워게임은 라운드마다 값을 새로
    정하므로 이 조건이 없음. 라운드를 만들기 전에 할당 응답의 `objective_fallen`으로 알 수 있음.
- 종료 이유: `time_limit`, `defender_failed`(사람 방어자의 실수 3회), `all_objectives_lost`, `origins_spent`(정상
  케이스가 한 바퀴 돈 뒤에만, 정상 요청이 없는 라운드는 바로), `ended_by_operator`, `forfeit_attack`, `forfeit_defence`,
  `allocation_expired`, `bot_failed`(라운드가 도는 중 Agent 실행이 실패함. 결과와 기록에 공격 성공 표시 없음).
  - `defender_failed`로 끝나면 `scoring/losses.py`가 아직 잃지 않은 목표를 `penalty`로 잃은 것으로 적음. 게임 규칙으로
    잃은 것이라 점수에 따로 표시함.
  - loot 제출로 마지막 목표를 잃으면 그 요청이 `lifecycle.end_if_due`를 불러 바로 `all_objectives_lost`로 끝냄(공격자
    끊기와 끝난 뒤 읽기는 별도 스레드에서). 그 사이 센 실수로 `defender_failed`가 되지 않음.
- 할당은 range가 준비된 뒤에는 `CR_ALLOCATION_IDLE_MINUTES`(기본 30분), range를 만드는 동안에는
  `CR_BUILDING_IDLE_MINUTES`(기본 5분) 동안 하트비트가 없으면 만료됨. 운영자와 플레이어가 하트비트를
  보냄.
- 라운드를 끝낼 조건이 됐는지는 `lifecycle.end_if_due`가 봄. 이 함수는 다음 때에 불림.
  - 제한 시간: 라운드가 `running`이 될 때 `ends_at`에 타이머를 걺(`training/round/deadlines.py`, 스케줄러 스레드 하나인
    `cr/clock.py`).
  - 정상 요청 pass: 시작 때 바로 한 번, 그 뒤 60초마다 타이머가 울리고 pass마다 가상 사용자 기록을 읽고 알림 수집도 시작함.
  - 그 밖: loot 제출, 공격 요청과 케이스, edge의 `request-done` 알림과 kali의 `run-exited` 알림 뒤의 목표 확인, WAF
    reload 알림과 그 replay.
- `ends_at`이 지난 뒤의 쓰기 요청은 409 `round_closed`로 거절함(`auth.refuse_write`).
- API 요청은 필요한 로그만 읽음. view(`training/round/views_base.py`의 `RoundAPIView`)는 `reads_on_demand`에 적은 읽기만
  그 요청에서 함: 방어 알림은 알림 수집, 공격 상태와 공격 플레이어의 이벤트 읽기는 명령 기록과 미션. 방어 상태는
  `reads_behind`에 적은 알림 수집을 별도 스레드에서 시작하고 바로 답하므로 `alerts_total`은 앞선 읽기까지의 건수임. 같은
  라운드의 같은 읽기가 이미 돌고 있으면 건너뛰고, 방어 알림 요청만 그 읽기가 끝나기를 기다렸다가 이어서 읽음.
- 플랫폼이 뜨면 `cr/wsgi.py`가 별도 스레드에서 `due.arm_from_store`로 진행 중인 라운드, 판정 전인 라운드, 열린 할당과
  닫힌 할당, slot마다 타이머를 다시 걸고, 그사이 시각이 지난 타이머는 바로 울림.
- 여러 스레드가 함께 끝내려 해도 `mark_ending`(`Round.ending_since`에 대한 조건부 `UPDATE`)에 성공한 하나만 끝냄. 다른
  스레드가 끝내거나 읽는 중이면 그 라운드의 변경 신호(`lifecycle.changes`)를 기다림.
- 읽기 단계 하나가 실패해도 나머지 단계는 계속 실행됨.
- 제한 시간이 지난 라운드는 제한 시간 타이머가 끝내고 종료 시각은 제한 시간으로 남김. 세 번째 실수가 먼저였는지에 따라
  종료 이유가 바뀔 수 있음.
  - 세 번째 실수가 제한 시간 전에 났으면 제한 시간 뒤에 읽었어도 `defender_failed`로 끝남. 그 실수를 마지막 읽기가 처음
    셌으면 마지막 읽기가 종료 이유를 `defender_failed`로 바꾸고 남은 목표를 penalty로 적음.
  - `origins_spent`도 같음: 세 번째 실수가 마지막 출발지가 소진된 시각(`Origin.spent_at` 중 가장 늦은 것)보다 먼저면
    마지막 읽기가 `defender_failed`로 바꿈.
  - `all_objectives_lost`는 바뀌지 않음(penalty로 적을 목표가 남지 않음). 점수는 종료 시각까지의 행동, 알림, 목표만 셈.
- 진행 중인 라운드는 어느 이유로 끝나든 `lifecycle.close_round`가 공격자를 끊고(edge의 출발지 비움, 도구 실행 중지) 바로 `ended`로 바꿈.
  종료 시각 뒤에 일어난 일은 점수에 들어가지 않음.
  - 터미널 회수, 정상 트래픽 중지, 마지막 읽기(`lifecycle.end_reads`, 정상 트래픽을 새로 보내지 않음, 방어 실패면 그 뒤
    남은 목표의 penalty 기록)는 `ending_since`가 남아 있는 동안 밀린 작업으로 남음. 기권과 플랫폼이 끝낸 라운드는 끝낸
    스레드가, 운영자 종료는 그 요청 뒤 별도 스레드가, 할당 만료는 닫는 쪽이 바로 이어서 처리함. 마지막 읽기는 출발지
    소진과 터미널 reload 기록을 `ended` 뒤에도 진행 중처럼 셈(`Round.counts_play`). 판정은 이 밀린 작업이 끝날 때까지
    기다림.
- 밀린 작업이 끝나면 종료 시각에서 `CR_JUDGE_AFTER_SECONDS` 뒤로 판정 타이머를 걸고, 그 타이머(`lifecycle.judge_late`)가
  판정함.
  - 판정 타이머는 먼저 range의 로그가 종료 시각까지 들어왔는지 봄(`lifecycle.logs_caught_up`): 그 slot의 kali 명령
    기록(`commands-<slot>`)에 종료 시각 이후의 줄이 있으면 들어온 것임. 끝난 뒤 읽기가 kali에서 heartbeat 프로그램을 한
    번 돌려(`attacker.mark_command_record`) 종료 뒤의 줄을 바로 만들고, kali도 30초마다 명령 기록에 자기 줄을 남기며,
    infra는 collector로 보내는 모든 줄(WAF 감사 기록, Suricata, edge 기록, kali 명령 기록)을 큐 하나에 받은 순서대로
    넣으므로, 종료 뒤의 kali 줄이 들어왔으면 종료 전에 infra가 받은 줄도 모두 들어온 것임.
  - 아직이면 5초 뒤(`LOGS_POLL`) 다시 보고, 종료 시각에서 `CR_JUDGE_AFTER_SECONDS`와 `CR_LOGS_WAIT_SECONDS`(기본
    300초)가 지나면 로그를 더 기다리지 않고 판정하며 `Round.judged_without_logs`를 참으로 두고 `round.judged`에
    `logs_caught_up: false`를 남김. 결과 화면과 기록은 표 위에 그 사실을 한 줄로 보임. Elasticsearch에 묻지 못했을 때도
    로그가 들어오지 않은 것으로 봄.
  - 판정 타이머는 이 300초를 Elasticsearch에 마지막으로 묻지 못한 때와 플랫폼이 시작한 때(`due.arm_from_store`)부터도
    다시 셈(`lifecycle.judge_wait_over`). 그래서 수집기나 플랫폼 VM이 멈춘 동안 infra 큐에 쌓인 줄도 들어온 뒤에 판정함.
- 할당을 닫을 때도(`allocation.finish_closing`) 판정 전인 라운드는 같은 조건으로 기다린 뒤 slot을 돌려줌. 그래야
  수집기가 멈춘 동안 infra 큐에 쌓인 줄이 stack과 함께 사라지지 않음. 기다리는 시간은 판정과 같이 세고 종료 뒤
  `CR_RETAIN_CLOSED_MINUTES`(60분)를 넘지 않음(`lifecycle.close_wait_over`). 기다리는 동안 slot을 잡은 시간(10분)을 계속
  늘리므로, 멈춘 반납을 이어받는 타이머가 이 slot을 가져가지 않음. Elasticsearch가 그보다 오래 멈추면 남은 줄은 stack과
  함께 사라짐.
  - 워게임을 누른 요청이 만료된 할당을 닫으면(`allocation.expire`) 이 기다림은 따로 띄운 스레드가 하고 누른 요청은 바로
    답함. 그동안 그 slot은 닫는 중으로 잡혀 있음.
- 판정 순서는 다음과 같음.
  - 먼저, 터미널에서 reload한 WAF 버전 가운데 아직 replay하지 않은 버전을 replay해 실수를 셈. 다른 replay가 scratch를
    쓰고 있으면 끝날 때까지 기다림.
  - 다음으로, 라운드를 잡고 알림을 한 번 더 수집함. 수집이 실패하면(Elasticsearch에 닿지 않음, 오류 응답, 기다린 뒤에도
    시작하지 않은 shard) 판정하지 않고 경고 한 줄을 남긴 뒤 라운드를 놓고, 판정 타이머가 5초 뒤(`LOGS_POLL`) 다시 함. 이
    반복에는 상한이 없음. 알림이 없다는 응답은 수집한 것으로 셈.
  - 수집이 되면 세 번째 실수가 먼저였는지 다시 보고(`fail_if_failed_first`, penalty) 목표를 정하고 edge 기록, 명령 기록,
    미션을 다시 읽은 뒤 `Round.judged_at`을 적고 `round.judged`를 남기고, 라운드 기록(`records.keep_when_due`)과
    점수 미리 계산을 함. 그래서 종료 직전에 보낸 요청의 기록이 늦게 도착해도 성공 시각과 출발지별 요청 수에 들어가고,
    그때까지 점수는 `pending: true`임. 시작 전에 끝난 라운드는 바로 `judged_at`을 적음.
- 읽기나 끝내기를 맡은 프로세스가 중간에 죽으면 5분 뒤 다른 쪽이 이어받음. 읽기는 앞의 읽기가 끝나거나 시작한 지
  `READ_ABANDONED`(5분)가 지날 때까지 기다렸다가 시작함. 판정 타이머도 라운드를 읽는 쪽이 있으면 그 시각으로 다시 걺.
  끝내기는 플랫폼이 뜰 때의 점검이나 제한 시간 타이머가 `END_ABANDONED`(5분)를 기다렸다가 이어받음. 할당을 닫는 쪽은
  30초(`END_AWAITED`)만 기다림. 남은 종료
  이유(`round.ending`)가 없고 지금 끝낼 조건도 아니면 제한 시간 타이머와 정상 트래픽 타이머를 다시 걺.
- 타이머는 시각 순서로 울리므로 제한 시간이 지난 라운드는 할당이 만료됐어도 `time_limit`으로 끝남.
- 만료된 할당은 `expires_at`에 거는 타이머가 닫음. 울릴 때 `expires_at`과 붙잡힌 할당(`kept_open`)을 다시 보고,
  바뀌었으면 다시 걺. range를 만들지 못한 할당은 slot 타이머가 그 실패를 본 때나 다음 할당 요청이 닫음.
- 누를 때 시작한 stack 만들기, 반납된 stack 지우기, 닫던 프로세스가 중간에 멈춘 반납 마저 하기(보류가 끝나는 10분 뒤),
  pool 채우기가 시작한 stack 만들기는 slot마다 거는 타이머(`deadlines.follow_slot`)가 이어서 함.
  - 확인하는 간격은 다음과 같음. 만들기를 시작한 프로세스가 죽었으면 `START_HOLD`(120초) 뒤, Heat가 stack을 다 세우기
    전에는 5초마다(Heat는 알려 주지 않음), 다 세운 뒤에는 박스의 `ready`나 `failed` 알림이 올 때만 stack이 선 뒤
    `STOOD_WAIT`(12분)까지(플랫폼이 다시 뜰 때 만드는 중이던 slot은 알림을 놓쳤을 수 있으므로 5초마다), 지우는 중에는
    3초마다 300초까지, 그 뒤는 다시 묻는 간격(30초부터 600초까지 늘어남)마다.
- kali, waf, infra가 모두 `ready`를 보내면 slot을 설정하고, 알림을 보내지 않는 target에 최대 5초짜리 ssh
  명령(`slot_builds.TARGET_HOLD`)을 이어 걸어 ready 파일을 0.2초마다 모두 최대 30초 봄(`deadlines.TARGET_WAIT_SECONDS`).
  명령을 걸기 전마다 slot 파일을 다시 읽고, 그사이 range가 반납됐으면 더 기다리지 않음. 30초 안에 파일이 생기지 않으면
  1초 뒤 다시 걺. 박스 하나가 `failed`면 그 할당을 닫음. 플랫폼은 뜰 때 만드는 중이던 slot을 모두 한 번 다시 봄.
- 점검 할당은 만료 120초 뒤 타이머가 끝나지 않은 점검을 실패로 정리함(`checks.settle`), 닫힌 할당은
  `CR_RETAIN_CLOSED_MINUTES` 뒤 타이머가 지움(`due.prune_due`).
- range, 할당, 라운드 목록의 변경은 화면이 스트림으로 받음.
  - 할당 스트림(`/api/allocations/<a>/stream/`)과 관리자 range 스트림(`/api/staff/range/stream/`)은 slot의 만들기와
    지우기 단계, 할당 열기와 닫기, 점검 줄 저장, 작성용 range 워게임의 새 버전 저장이 깨움(`deadlines.slot_changed`,
    `deadlines.allocation_changed`, `cr/changes.py`). range 화면은 range를 만드는 동안과 반납 응답이 늦었을 때만, 관리자
    range 화면은 열려 있는 동안, 워게임 편집기는 작성용 range가 열려 있거나 점검이 도는 동안 스트림을 열고, `state`가 올
    때마다 자기 자원을 REST로 다시 읽음. 할당이 닫히고 그 점검도 끝나면 `settled`를 보내고 끊음.
  - 메인 화면은 열려 있는 동안 계정의 라운드 스트림(`/api/rounds/stream/`)을 열고, `state`가 올 때마다 라운드 목록을
    다시 읽음. 라운드를 만들고, 참여하고, 시작하고, 끝내고, 지우는 코드가 그 라운드의 플레이어 계정과 range를 연 계정을
    깨우고, 빈 자리가 있거나 방금 찼으면 모두를 깨움(`lifecycle.followers_of`, `deadlines.rounds_changed`).
- 열린 스트림은 읽는 쪽이 끊었는지만 1초마다 봄(`stream.LOOK_SECONDS`). waitress가 요청에 넣어 둔
  `waitress.client_disconnected`를 부르고 DB는 읽지 않음.
- 라운드가 끝나면 플랫폼이 터미널 권한을 거둔 뒤 그 라운드의 웹 터미널 tmux 서버(`-L <쪽>-<라운드>`)를
  닫음(`sandbox/terminals.py`, `lifecycle.close_terminals`). 열린 셸을 주기적으로 다시 묻지 않음.
  - 라운드가 끝나 멈춘 Agent 실행의 마지막 메모가 660초(`bot_runs.CLOSING_WAIT`) 안에 오지 않으면 그때 울리는 타이머가
    `player.bot_run`을 남겨, 라운드의 이벤트 스트림이 판정 뒤 쓰는 중인 실행 없이 `settled`를 보내고 끊게 함.
- 상대가 변경을 알려 주지 않아 주기적으로 묻는 곳은 다음 4곳임.
  - Heat가 stack을 다 세우기 전의 상태 읽기: 5초마다.
  - Heat의 stack 지우기 기다림: 3초마다 300초까지, 그 뒤 다시 묻는 간격마다. Heat는 이 프로젝트에 아무 신호도 보내지 않음.
  - 관리자의 워게임 점검과 요청 테스트가 요청 하나를 보낸 뒤 그 알림을 Elasticsearch에서 찾는 읽기: 1초마다 최대
    15초(`checks.LIVE_WAIT_SECONDS`, `trials.ALERTS_WAIT_SECONDS`).
  - 라운드가 끝난 뒤 열어 둔 Kibana 창이 접속이 닫혔는지 `defence/kibana/`를 다시 읽기: 10초마다, 닫힐 때까지. range
    반납을 알려 주는 스트림은 range를 연 사람에게만 열려 있음.
- 그 밖에 남은 기다림은 모두 동작 하나 안에서 정해진 시간까지만 돌고, 라운드나 slot 상태를 읽지 않음.
  - 박스가 부팅을 마칠 때 1초마다 봄. infra는 센서와 edge가 답할 때까지 300초(`stack_plan.ANSWER_WAIT`), WAF는
    사이트 포트가 2초 연달아 답할 때까지 600초(`SITE_STEADY`, `SITE_WAIT`)이고, 그 뒤 `ready`나 `failed` 알림을 보냄.
    target은 알림을 보내지 않으므로 WAF가 물음. 네 VM 모두 그 뒤 `ready`를 만들기 전에 시계가 플랫폼과 100 ms
    (`CLOCK_SKEW`) 안인지 1초마다 봄. `systemd-timesyncd`가 플랫폼을 따르고 플랫폼에 직접 보낸 NTP 질의로 잰 차이가
    그 안이면 통과이고, 180초(`stack_plan.CLOCK_WAIT`) 안에 못 맞추면 `failed`이며 그 까닭은 `/var/lib/cr/clock`에
    남음. 맞추지 못한 동안은 10초마다 `systemd-timesyncd`를 다시 시작함(DECISIONS 2026-12-16).
  - nginx reload 뒤 새 worker가 뜰 때까지 0.1초마다 봄. 플랫폼이 쓴 버전은 5초(`crs.SETTLE_POLLS`), 터미널 래퍼는
    10초까지. 임시 인스턴스의 upstream도 0.1초마다 5초까지(`crs.READY_POLLS`).
  - 패킷 캡처가 듣기 시작할 때까지 0.1초마다 10초까지(`suricata.LISTEN_TRIES`).
  - 점프 권한을 거둘 때 그 계정의 프로세스를 1초 간격으로 3번까지 `pkill`함(`jump.account_ended`).
  - shard가 아직 뜨지 않은 Elasticsearch 검색은 0.25초, 0.5초, 1초 뒤 다시 보냄(`elastic.SHARD_WAITS`). 플랫폼이 뜰 때
    ingest 파이프라인 등록은 2초마다 150번, Kibana 초기 설정은 5초마다 60번까지 다시 함.
  - 플랫폼 컨테이너의 nginx는 waitress가 8001에서 받을 때까지 1초마다 보고 뜸(`entrypoint.sh`).
  - WAF 래퍼의 `limit_req` 하한 질문은 답 파이프를 60초 동안 한 번 읽음.
  - Agent 실행기는 Agent의 마지막 메모 출력이 멈췄는지 유예 시간까지 1초마다 봄(`bots/launcher.py` `CLOSING_POLL_SECONDS`).

## API

모든 응답은 JSON이고, 2xx가 아닌 응답은 `{errors:[{path, code, line?, params?}]}` 하나의 형태입니다. `code`는 영어
고정값이고 `openapi/schema.yaml`에 enum으로 들어갑니다. 한국어는 콘솔이 `strings/console.json`에서 찾습니다.

| 태그(스키마) | 경로 | 내용 |
|---|---|---|
| `accounts` | `/api/auth/csrf/`, `login/`, `signup/`, `logout/`, `password/`, `/api/me/`, `/api/accounts/` | 로그인, 가입, 비밀번호 변경, 라운드 플레이어로 고를 승인된 아이디 목록(`/api/accounts/`, 관리자만) |
| `staff` | `/api/staff/users/` (GET, POST), `/api/staff/users/<username>/` (DELETE), `/api/staff/users/<username>/{approve,disable,password}/`, `/api/staff/blocks/` | 계정 추가, 승인, 삭제, 사용 중지, 임시 비밀번호 발급, 차단 |
| `staff` | `/api/staff/range/{,fabric/,leftovers/,pool/}`, `/api/staff/wargames/<id>/check/` | pool 운영(`training/round`), 워게임 점검(`training/content`) |
| `match` | `/api/allocations/`(내가 잡고 있는 열린 할당 목록, 열기), `/api/allocations/<a>/`(읽기), `/api/allocations/<a>/{heartbeat,close,rounds}/`, `/api/rounds/`, `/api/rounds/<r>/{players/<side>/join,start,discard,end,score,topology,site/requests,terminal-auth/{attack,defence,ids},attack/forfeit,defence/forfeit}/` | 할당, 라운드(`discard`는 시작 전 라운드 지우기), 점수, 구성도, 사이트 패널, 터미널 인증(`training/round`). 학습자는 라운드가 있든 없든 열린 할당을 하나만 잡음: 같은 워게임을 다시 열면 `200`과 그 할당, 다른 워게임은 `409 range_held`. 관리자는 제한 없음 |
| `match` | `/api/allocations/<a>/stream/` | 할당의 SSE 스트림(`allocation_event_stream`, `training/round/watch.py`). 운영자(연 사람이나 관리자)만. 열 때와 그 할당이나 slot이 바뀔 때마다 `state`(`ready`, `closed`, `settled`)를 보내고, 30초마다 keep-alive 주석. 닫히고 점검도 끝나면 `settled`를 보내고 끝냄 |
| `staff` | `/api/staff/range/stream/` | 관리자 range의 SSE 스트림(`staff_range_stream`). 어느 slot이나 할당이 바뀌어도 `state`를 보냄. 끝나지 않음 |
| `match` | `/api/rounds/stream/` | 로그인한 계정의 SSE 스트림(`round_list_stream`, `training/round/watch.py`). 그 계정이 플레이어이거나 연 라운드가 생기고, 시작하고, 끝나거나, 누구나 참가할 수 있는 빈 플레이어 자리가 생기거나 차면 `state`를 보냄. 끝나지 않음 |
| `match` | `/api/rounds/<r>/events/?after=&kinds=` | 커서 피드(`telemetry/views.py`). 종류마다 보는 쪽이 정해짐. `kinds`를 주면 그 종류만 돌려주고 커서는 건너뛴 이벤트 뒤로 옮김 |
| `match` | `/api/rounds/<r>/events/stream/?after=&tail=` | 같은 피드의 SSE 스트림(`round_event_stream`, `telemetry/stream.py`). 처음에 `state`(커서, `judged`, `settled`)를 보내고, 이벤트가 쌓이면 바로 `id:`를 붙여 보냄. 쌓을 때 라운드마다 하나인 condition(`telemetry/events.tell`, commit 뒤)이 깨움. 30초마다 keep-alive 주석. 다시 붙으면 브라우저가 보내는 `Last-Event-ID` 뒤부터 이어 보냄. 라운드가 판정되고 아직 쓰는 Agent 실행이 없으면 `settled`를 보내고 끝냄. 공격 쪽 스트림은 깰 때마다 명령 기록과 미션을 읽음. nginx는 이 경로와 할당 스트림, 관리자 range 스트림, 계정의 라운드 스트림만 `proxy_buffering off`, waitress는 스트림이 스레드를 하나씩 잡으므로 `--threads=48`. `--channel-request-lookahead=1`이어야 waitress가 응답 중에도 소켓을 읽어 브라우저가 끊은 것을 알고, 스트림은 1초 안에 끝나 스레드를 돌려줌 |
| `attack` | `/api/rounds/<r>/attack/{state,cases,requests,tools,tools/<run>,loot,origins/next,origins/choose,terminal}/` | 공격 API. 성공 응답에 `remaining`, 모든 응답에 `X-Origin`, `X-Origins-Left` |
| `defence` | `/api/rounds/<r>/defence/{state,alerts,traffic,ids/rules/versions,ids/rules/versions/<n>,ids/terminal,waf/versions,waf/versions/<n>,waf/terminal,kibana}/` | 방어 API. 룰을 읽고 검사하고 테스트하고 쓰는 경로는 없음(룰은 터미널에서 바꿈). `alerts`, `traffic`은 `telemetry/views.py`, 나머지는 `training/defence`. `alerts`는 `after`면 오래된 것부터 커서 뒤를, `before`(0이면 맨 앞)면 최신부터 그 id 앞을 돌려주고, 둘 다 필터에 맞는 전체 수 `total`과 남은 것이 있는지 `more`를 붙임 |
| `catalog`, `staff` | `/api/wargames/`, `/api/problems/`, `/api/staff/problems/…`, `/api/staff/wargames/` | 워게임 목록(학습자에게는 공개한 문제가 있는 워게임만), 문제 읽기와 작성. 학습자 문제 목록에 Agent 난이도, 제한 시간, `sets_rule_engine`. `GET /api/problems/`와 `GET /api/wargames/`는 로그인하지 않아도 답함: 공개한 문제의 `id`, `wargame`, `title`과 그 워게임의 `id`, `name`, `lead`, `host`만(`VisitorProblem`, `VisitorWargame`) |
| `match` | `/api/bot-steps/` | Agent 난이도 표(range 화면) |
| `records` | `/api/records/`, `/api/records/<id>/` | 자기 라운드 기록(점수). 관리자는 모두, `player`로 플레이어 이름의 일부를 찾음. `round`는 라운드 번호 하나의 기록 |
| `bots` | `/api/bot-runs/claim/`, `/api/bot-runs/<id>/{notes,finish}/` | 실행기 전용(실행기 키). 플레이어 토큰으로는 못 부름 |

권한:

- 사람은 세션 쿠키와 CSRF, Agent는 `Authorization: Bearer <플레이어 토큰>`임. 토큰은 해시로만 저장함
  (`training/round/player_tokens.py`).
- `IsPlayer(side)`(`training/round/auth.py`)가 요청의 플레이어를 찾음. GET이 아닌 요청은 라운드가 `running`이 아니면 `409 round_not_started`
  또는 `409 round_closed`임.
- 터미널 경로는 nginx `auth_request`로 `terminal-auth/<attack|defence|ids>/`에 물음(`ids`는 방어 플레이어). `auth_request`는 2xx, 401, 403 말고는
  모두 500으로 바꾸므로, `terminal-auth`가 거부 코드를 `X-Error-Code` 헤더에 싣고 nginx의 `@terminal-refused`가
  그 코드로 API와 같은 상태와 오류 형태(`409 round_closed` 등)를 돌려줌.
- 플레이어 토큰은 자기 쪽 경로, 라운드의 `GET /`, `events/`, `topology/`, 할당 하트비트, 끝난 뒤의 `score/`에 닿음.
  공격 쪽 `topology/`에는 센서, 로그 서버, 관제망(`mgmt` 구역, 그 스위치, 선, 주소)이 없음(`topology.for_side`).
  라운드가 끝나면 15분 동안 읽기 전용임.
- 운영자는 `Allocation.opened_by` 또는 관리자임. 플레이어는 할당을 열고 닫거나 라운드를 끝내지 못하고 기권만 함.
  플랫폼이 이미 끝내는 중인 라운드에 운영자가 `end/`를 보내면 기권처럼 `409 round_closed`이고, 할당 닫기는 그 끝내기가
  `ended`를 쓸 때까지 기다림(`lifecycle.close_once_ended`). 다만 `ending_since`가 30초(`END_AWAITED`)보다 오래된
  끝내기는 그 프로세스가 사라진 것으로 보고 할당 닫기가 이어받아 끝냄.
- `tests/contract/test_opposite_player.py`가 라운드의 모든 GET을 상대 쪽 플레이어로 불러 상대 쪽 정보가 새지 않는지 봄.

### 공격 API

- `POST requests/`: 공격 박스에서 현재 출발지로 요청을 보냄. `X-Request-ID`는 그 행동의 마커이고 응답에도
  마커가 들어감. 응답의 403만으로는 출발지가 소진되지 않음.
- `POST cases/`: 선언된 케이스를 `training/attack/cases.py`로 발사함. 도구 케이스는 ToolRun이 됨. 공격 Agent의 기본
  동작임. HTTP 케이스의 경로는 적힌 그대로 나감(`build_request`가 `requests`의 재인코딩을 되돌림, 이미 있는 `%XX`는 풀지
  않음). 도구 케이스는 `curl`(`-H`)과 `sqlmap`(`--headers=`)만 되고 마커를 그 형식으로 붙임(`tools.marker_options`,
  `POST tools/`도 같음).
- `POST tools/`, `GET tools/<run>/?after=`, `DELETE tools/<run>/`: 비동기 도구 실행, 출력, 중지.
- `POST loot/`: `scoring.losses.submit_loot`. 비밀값을 드러내지 않음.
- `POST origins/choose/`: 본문 `{"ip"}`로 고른 출발지로 옮김. 모르는 IP는 `404 unknown_origin`, 방어가 차단한 IP는
  `409 origin_blocked`, 지금 쓰는 IP를 고르면 아무것도 바꾸지 않음. 옮기면 도구 실행을 `origin_left`로 멈춤. 차단되지 않은
  출발지는 떠나도 소진되지 않고 다시 고를 수 있으며, 차단된 출발지만 떠날 때 infra edge에서 끊김.
- `POST origins/next/`: 목록에서 다음의 차단되지 않은 출발지로 옮김(끝에 닿으면 처음부터). `origins/choose/`와 같은 전환을 씀.
- `GET terminal/`: `ws_url`(Kali ttyd)과 `ssh`(점프 권한, 개인키 포함). 라운드가 끝나면 회수함.
- 명령 기록은 아래 "공격 쪽 명령 기록"에 있음.

### 공격 쪽 명령 기록

kali에서 학습자가 실행한 명령은 이렇게 기록됩니다.

1. kali의 auditd가 학습자 계정(`kali`)의 `execve`를 남김. 학습자는 auid로 가림. 웹 터미널은
   `sudo -i -u kali`로 들어오고 `pam_loginuid`가 auid를 정함.
2. rsyslog가 기록을 곧바로 infra의 log-server(라우터 주소 514/tcp)로 보냄. collector를 거쳐
   `commands-<slot>` 인덱스에 쌓임.
3. `telemetry/command_log.py`가 그 인덱스를 읽음. kali에 남은 파일은 읽지 않음.
4. `sandbox/attacker.py`가 fork와 `execve` 기록으로 프로세스 계보를 이음. 학습자가 입력한 한 줄이 한
   행(`command.run`)이고, 그 줄에서 성공한 `execve`를 아래처럼 ` | `와 `; `로 이음. 셸이 표시에 입력한 줄을 남겼으면
   그 줄을 행의 글로 씀. 그 셸의 다음 표시 전에 읽힌 줄은 첫 파이프라인과 나머지 프로그램이 따로 행이 됨. 입력한 줄에 묶이지 않는 프로그램(표시를 남기지 않는 셸에서
   실행한 것 등)은 프로그램마다 한 행임.

입력한 줄의 경계는 셸이 남기는 표시로 압니다.

- kali와 root의 bash는 프롬프트를 그릴 때(`PROMPT_COMMAND`)와 입력한 줄을 실행하기 직전(`PS0`)에
  `command-mark idle|typed <셸 pid>`를 실행함. `typed`는 입력한 줄(`fc -ln -0`)도 넘김.
- 두 변수와 `command_idle` 함수는 readonly라 학습자가 지우거나 바꿀 수 없음.
- auditd가 기록에 붙이는 키는 다음과 같음. 학습자 계정의 `execve`는 `commands`, 이 표시 실행은 `mark`, 학습자 프로세스의
  fork(`clone`)는 `forks`, 셸이 작업마다 프로세스 그룹을 정하는 `setpgid`는 `groups`, 30초마다 도는
  `command-heartbeat` 실행은 `heartbeat`임.
- 한 줄에 입력한 명령을 이어 보일 때, 같은 프로세스 그룹(셸의 작업 하나)의 프로그램은 ` | `로, 다른 작업은
  `; `로 이음.
- `groups` 기록이 없는 옛 기록에서는 뒤 프로그램의 fork가 앞 프로그램의 실행보다 먼저면 파이프로 봄.

기록에서 빼는 경우는 다음과 같습니다(`sandbox/attacker.py`).

1. 표시를 남기는 셸의 시작 과정(그 셸의 첫 표시 전)에 셸 자신이 실행한 `bash`, `env`와, Kali 로그인
   스크립트가 늘 실행하는 프로그램(`id -u`, `locale`, `tput setaf 1`, `dircolors -b` 등 `LOGIN_START`)
2. 앞 프로그램이 인자로 받은 명령을 그대로 실행한 것(`sudo nmap -sV` 안의 `nmap -sV`)
3. 셸이 아닌 프로그램이 제자리에서(exec) 바꿔 실행한 프로그램(`env X=1 curl …`의 `curl`. 앞 행에 그 명령줄이 있음)
4. 셸이 아닌 프로그램이 띄운 프로그램(`python3 x.py`가 띄운 `curl`, `sqlmap`이 띄운 `stty`)
5. `/usr/`, `/bin/` 같은 시스템 경로의 셸 스크립트가 띄운 프로그램(`nmap` 래퍼가 부르는 `id -u`)
6. PAM이 부르는 `unix_chkpwd`와, 없는 명령을 쳤을 때 bash가 부르는 `command-not-found`
7. systemd 사용자 관리자(`systemd --user`)의 세션

그 밖에는 모두 기록됩니다. 하위 셸 `( … )`, `bash -c '…'`, 학습자가 쓴 셸 스크립트, ssh 명령줄로 넘긴 명령,
표시를 남기지 않는 셸(`zsh`, `bash --norc`, `exec sh`)에서 실행한 프로그램도 들어갑니다.

- 한 번도 표시를 남기지 않은 세션(ssh 명령줄 실행 같은 비대화형 세션)과, 표시를 남기지 않는 대화형 셸이
  시작된 시각은 공격 쪽 이벤트 `commands.unmarked`(세션, 시각)로 남음.
- 학습자가 시작 파일(`~/.bashrc`)을 고쳐도, 첫 표시 전에 빠지는 것은 `LOGIN_START`와 똑같은 프로그램뿐임.
- `sudo -i`나 `sudo su` 뒤의 root 셸도 auid가 학습자 그대로라 같은 방식으로 기록됨.
- 학습자가 sudo로 root가 되면 auditd 규칙이나 `command-mark` 자체를 바꿀 수 있음. 이 경우는 막지 못함.

프로세스와 읽기 시점은 이렇게 가립니다.

- 세션 id는 auditd의 `ses`임.
- slot의 kali는 다시 만들어지면 같은 세션 번호와 pid를 또 씀. 그래서 프로세스는 부팅, 세션, pid로
  구분함. 부팅은 커널이 부팅마다 새로 매기는 auditd 이벤트 일련번호가 크게 줄어드는 곳에서 나눔.
- 라운드 중 읽기는 지금까지 받은 기록을 모두 가져와 15초 전(`SETTLE`)까지 실행된 프로그램만 정함. 다음
  읽기는 그 시각 뒤부터 이어 감. 그래서 몇 번에 나눠 읽어도 라운드가 끝난 뒤 한 번에 읽은 것과 같은 줄이
  나옴.
- 30초마다 도는 `command-heartbeat`의 실행 기록이 90초 넘게 끊기면, 공격 쪽 이벤트 `commands.stopped`(기록 중단,
  시작과 재개 시각)를 남김.
- 학습자는 sudo로 auditd나 rsyslog를 멈출 수 있음. 그래서 기록은 `command.run` 이벤트에만 쓰고 점수
  근거로 쓰지 않음.

### 방어 API와 룰 테스트

- WAF는 라운드 시작 때 이미지 그대로의 파일에서 시작함. `sandbox.crs.stock`이 `crs-setup.conf`는 WAF의
  `crs-setup.conf.example`(이미지를 구울 때 복사한 원본)로, 나머지 파일은 빈 파일로 돌려주고, posture가 적은 파일만
  그 위에 덮음. 문제를 저장할 때 `tx.crs_setup_version`을 정하지 않는 `crs-setup.conf`는 `400 crs_setup_replaced`로 거절함
  (`crs.setup_without_its_version`): 그대로 시작하면 CRS 룰 901001이 모든 요청에 500으로 답함. 그리고 DetectionOnly로 시작함(`sandbox.crs.detection_only`가 `crs-setup.conf`에
  `SecRuleEngine DetectionOnly`를 덧붙임). posture가 `SecRuleEngine`을 적으면 그 모드를 따름. 방어자가 WAF 터미널에서 `SecRuleEngine On`을 적어
  reload하면 막기 시작함.
- 룰은 터미널에서만 바뀜(2026-12-06 결정). 방어 API로는 버전 목록과 버전 한 건(`GET ids/rules/versions/`,
  `GET waf/versions/`, 버전 한 건은 `files`까지), 두 터미널 권한, Kibana, 방어 상태, 알림, 트래픽을 읽음. 플랫폼이 직접
  쓰는 것은 라운드 시작의 posture와 되돌리기뿐임(`rules.apply_waf`, `rules.apply_ids`, `source: setup`).
- WAF는 `files`(파일 경로 → 파일 전체 텍스트)를 받음. 방어 쪽이 고치는 WAF 파일은
  `crs-setup.conf`, `REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf`, `RESPONSE-999-EXCLUSION-RULES-AFTER-CRS.conf`,
  `/etc/nginx/defence/`의 `http.conf`(http 블록), `server.conf`(사이트의 server 블록)임.
  `log_format`, `access_log`, 요청 마커, 감사 로그는 읽기 전용인 `conf.d/sites.conf`와 `modsecurity.conf`에
  있고, 방어 파일에 nginx 지시어 `access_log`, `log_format`, `error_log`, `open_log_file_cache`나 ModSecurity
  `SecAudit*`, `SecDebugLog*`, `ctl:audit*`가 있으면 거부함. 클라이언트 주소도 측정이라 `set_real_ip_from`, `real_ip_header`, `real_ip_recursive`도 거부함.
  검사하지 않은 파일을 불러올 수 있는 nginx `include`, `modsecurity_rules_file`, `modsecurity_rules_remote`와
  ModSecurity `Include`, `IncludeOptional`도 거부함. nginx 지시어는 nginx가 읽는 대로 읽음: 따옴표로 감싼 이름도
  지시어이고, 따옴표 안의 `#`, `;`는 주석이나 문장 끝이 아님(`crs._nginx_directives`, 래퍼의 `nginx_read`).
  ModSecurity 텍스트는 `#`로 시작하는 줄만 주석으로 보고, `modsecurity_rules`에 넣은 규칙은 nginx 이스케이프를 푼 뒤 같은 검사를 함.
  룰 테스트의 scratch도 같은 검사를 함. 터미널의 reload 래퍼(`deploy/roles/waf/nginx`)도 같은 검사를 스냅샷에 돌려 걸리면 `nginx -t`와 reload 전에
  걸린 파일 이름을 모두 찍고 멈추고, `sudo nginx -t`, `-T`도 지금 파일에 같은 검사를 돌림. 센서의 래퍼(`deploy/roles/infra/suricatasc`)도
  `config: logging` 검사를 스냅샷에 돌려 걸리면 불러오기 전에 멈춤.
- WAF를 reload하면 터미널에는 nginx의 출력만 나옴(2026-12-06 결정, user-orders #162). 막힌 정상 요청이나 실수 횟수는
  나오지 않음. 가상 사용자를 막는 파일도 일단 적용되고, 아래 검사에서 실수가 나오면 플랫폼이 직전 버전으로
  되돌림(2026-12-13, user-orders #210).
  - 플랫폼에 물어 거부하는 경우는 `limit_req` 하한 하나임. 래퍼(`deploy/roles/waf/nginx`)는 스냅샷의 nginx 방어 파일에
    `limit_req`나 `limit_req_zone`이 있고 해시가 플랫폼이 직접 불러오는 중인 목록(`/var/lib/cr-reloaded/waf.passed`)에
    없을 때만 `waf.request`를 쓰고 `waf-floor` 알림을 보낸 뒤 파이프(`waf.answer`)를 60초 동안 한 번 읽음. 알림을 받은
    플랫폼(`training/round/notices.py` → `rules.answer_waf_reload`)은 테스트 없이 워게임 하한(`limit_floor_rpm`,
    `limit_floor_burst`)만 보고 `pass`나 `floor`를 그 파이프에 씀. 하한보다 낮으면 래퍼가 하한을 찍고 거부하며 실수로
    치지 않음. 60초 안에 답이 없으면 거부함.
- 실수(`training/defence/mistakes.py`)는 WAF 로그를 읽지 않고 터미널 WAF 버전을 기록할 때 셈(user-orders #210). 검사는
  deny 검사와 replay 검사 2가지임.
  - deny 검사: 버전을 기록하면(`rules.record_waf_reload`) 바로 함(`rules.deny_checked`). 그 버전의 nginx `deny`나,
    엔진이 켜져 있을 때 ModSecurity `@ipMatch`가 가상 사용자 주소를 덮는지 봄(`crs.denied_addresses`). 가상 사용자 주소는
    `sandbox/customers.py`에서 읽고, 크롤러 주소 `Round.traffic["crawler_addresses"]`는 뺌. nginx 방어 파일의
    `modsecurity_rules`에 넣은 룰도 같이 읽음(`crs.inline_rules`). `location` 안에 적은 `!@ipMatch`와 `chain`으로 다른
    조건을 붙인 `!@ipMatch`는 관리자 페이지 같은 일부 경로만 막으므로 nginx의 `location` 안 `deny all`처럼 세지 않음.
    이런 버전도 replay에서 정상 요청을 막으면 실수임. 가상 사용자 주소를 적은 `@ipMatch`는 `location` 안에 있어도 셈.
  - 엔진 모드는 nginx가 정하는 대로 읽음(`crs.named_rule_engine`): `server.conf`의 server 단계에서 처음 나온
    `SecRuleEngine`, 그것이 없으면 CRS 파일의 마지막 `SecRuleEngine`. `http.conf`에 적은 `SecRuleEngine`은 nginx가 쓰지
    않음.
  - replay 검사: 정상 요청 replay(아래 룰 테스트)가 끝나면 버전마다 WAF가 정상 요청을 막았는지
    봄(`rules.replay_checked`). 모든 버전을 검사함. `proxy_pass`가 없는 `location`은 막는 지시어가 없어도 가상 사용자에게 404를
    주기 때문임. 상태 코드와 상관없이 사이트에 넘기지 않고 WAF가 스스로 답한 요청을 막은 요청으로 봄. `limit_req`와
    `limit_conn`은 replay에서 막지 않으므로(아래 룰 테스트) 실수가 되지 않음.
  - 실수는 버전마다 한 행으로 남김(`Mistake`, `at`은 그 버전의 `took_effect`, `kind`는 `customer_denied`나
    `replay_refused`. 둘 다 걸리면 한 행에 `addresses`와 `cases`를 같이 담고 결과 화면은 같은 번호로 두 줄을 보임).
    라운드마다 3행까지임.
  - 라운드 시작 버전, 플랫폼이 쓴 파일, 파일이 그대로인 reload, IDS 변경, 방어 Agent의 버전은 세지 않음. 라운드 스냅샷에 정상
    요청(`round.benign_cases`)이 없으면 실수도 세지 않음(`mistakes.counted_for`가 false). 저장된 옛 라운드의
    `customer_refused`는 그대로 보임.
- 실수가 처음 나온 버전이나 `deny`가 가상 사용자 주소를 덮은 방어 Agent 버전의 파일을 WAF가 아직 돌리고 라운드가 도는 중이면,
  플랫폼이 그런 문제가 없는 직전 버전의 파일을 되돌려 놓고 nginx를 reload함(`rules.put_previous_back` → `crs.apply`, 이벤트 `rule.rolled_back`에 되돌리기 전 버전, 되돌린 버전,
  그때 마지막 버전을 적음).
  - 그 뒤 방어자가 다시 reload할 때까지는 되돌린 버전이 적용된 것으로 봄(`rules.running_waf`). 되돌린 파일 그대로
    reload하면 변화 없음으로 넘기고, 실수 난 파일을 다시 reload하면 새 버전으로 적어 다시 검사하고 되돌리며, 플랫폼이
    거절한 reload 뒤에도 그 파일을 다시 씀. 되돌린 버전이 나중에 자기 replay에서 실수가 나오면 그 버전도 다시 되돌림.
  - 그 사이 방어자가 다른 버전을 reload했으면 실수만 세고 되돌리지 않음. 아직 기록하지 않은 reload도 WAF의 스냅샷을 읽어
    확인함.
  - 되돌리기는 방어자의 버전으로도 실수로도 치지 않음. 실수 난 버전이 `took_effect`에 소진한 출발지는 그대로
    소진됨(user-orders #242).
- 세 번째 실수로 라운드는 방어 실패(`defender_failed`)로 끝남. 끝내기는 reload를 받은 작업
  (`training/round/reloads.py`)이 아닌 다른 스레드에서 함(`lifecycle.apart` → `end_if_due`). 늦게 찾은 실수도
  `took_effect`에 셈: 끝난 뒤 읽기(`lifecycle.terminal_reloads`)가 터미널 버전을 다시 검사하고, 판정이 replay를 마친 뒤
  `fail_if_failed_first`를 다시 봄. 콘솔 머리줄의 남은 기회는 `defence.mistake`를 따라 줄어듦.
- 룰 테스트는 터미널에서 적용된 WAF 버전마다 플랫폼이 뒤에서 돌림(`rules.replay_waf_versions`). 실제 WAF가 아니라
  cr-waf에 따로 띄운 임시 nginx(scratch)를 씀. WAF 임시 설정의 `nginx -t`를 통과하면(`ok`) 라운드의 정상 케이스 가운데
  probes가 있는 것을 모두 보내고, WAF가 막은 케이스를 `failed_benign`에 적음. 결과(`RuleTest.result`)는 저장만 하고
  이벤트로도 API로도 내보내지 않음. 버전의 `tested`와 `same_as_tested`(저장만 함, 버전 목록 API에 없음)와 실수
  검사(`rules.replay_checked`)가 이 결과를 씀. 워게임의 공격 케이스와 라운드에서 공격자가 보낸 요청은 다시 보내지
  않음(user-orders #242, #264).
  - reload를 받은 라운드 작업(`reloads.waf_reloaded`)은 replay를 라운드마다 하나씩 돌리고 scratch가 바쁘면 기다림.
    scratch를 잡은 뒤 그 버전에 테스트가 아직 없는지 다시 보고, 다른 replay가 테스트한 버전은 다시 테스트하지
    않음(`rules.still_untested`). 테스트 결과는 scratch를 놓기 전에 버전에 적음(`rules.kept_as_tested`).
  - 최종 판정(`lifecycle.judge_late`)은 아직 테스트가 없는 터미널 버전을 먼저 돌리고(`rules.versions_replayed`), 다른
    테스트가 돌고 있으면 끝날 때까지 기다림. replay가 예외로 끝나면 판정하지 않고 5초 뒤(`LOGS_POLL`) 다시 보며, 로그
    대기 상한(`logs_wait_over`)이 지나면 판정하고 `round.judged`에 `versions_replayed: false`를 남김(관리자만 봄).
  - allocation이 닫혔으면(`rules.range_held`가 거짓) 그 slot에 다음 range가 서 있을 수 있으므로 replay를 하지 않고,
    테스트가 없는 버전이 남았으면 바로 `versions_replayed: false`로 판정함. scratch를 기다린 replay(판정과 reload 뒤의
    replay)는 scratch를 잡은 뒤 allocation이 아직 열려 있는지 다시 봄(`rules.untested_on_a_held_range`). 이미 테스트한
    버전의 실수 검사는 DB만 읽으므로 그대로 함. allocation을 닫는 쪽(`allocation.finish_closing`)은 slot을 돌려주기 전에
    그 range의 scratch를 쓰는 replay가 끝나기를 기다림(`rules.scratch_let_go`).
  - 라운드가 도는 동안 `defence_state`의 `mistakes.made`는 비어 있고 남은 기회만 나감.
- 플랫폼이 직접 불러오는 파일(posture, 되돌리기, 점검의 DetectionOnly)만 `crs.apply`가 reload하는 동안 그
  해시(`crs.loaded_sha`, 방어 파일 5개를 정해진 순서로 `sha256  경로` 줄로 늘어놓은 목록의 sha256)를
  `/var/lib/cr-reloaded/waf.passed`에 넣었다 뺌. posture를 적용할 때 목록을 비움(`ruletest.forget_passed`).
- IDS reload는 테스트, 재생, 경고 없이 불러오고 터미널에는 suricatasc의 답만 나옴. IDS 변경은 실수에 들어가지 않음.
  방어자는 `sudo tcpdump`로 자기 홈에 pcap을 남기고 `sudo suricata -r <pcap>`으로 지금 룰에 돌려 볼 수 있음
  (`deploy/roles/infra/suricata`).
- 터미널에서 reload한 파일도 플랫폼이 그 스냅샷을 기록할 때(reload 알림을 받을 때) 같은 검사를 거침. 검사 대상은 reload 때 남긴
  스냅샷임. 걸리면 기록하지 않고 마지막 버전 파일을 써서 reload하고 `rule.refused` 이벤트를 남김. IDS는
  `config: logging`이 든 룰(그 트랜잭션의 eve 기록을 끔)이 걸리는 대상이고, 백슬래시로 여러 줄에 이어 쓴 룰도 한
  룰로 봄. reload하지 않고 고치기만 한 파일은 검사하지도 되돌리지도 않음.
- 크기 상한(DECISIONS 2026-12-12): IDS 스냅샷 읽기(`suricata.READ_SNAPSHOT`)는 시각과 크기를 먼저 찍고 룰 파일이
  2000000바이트 이하일 때만 내용을 읽음. 넘으면 내용 없이 크기만 오고(`snapshot_refusals`) 위와 같이 되돌리고
  `rule.refused`를 남김. WAF는 스냅샷 읽기와 지금 파일 읽기(`crs.read`) 모두 파일마다 800001바이트까지만 읽고,
  200000자를 넘는 파일은 `crs.refusals`가 거절함. `limit_req` 하한 문의에 답할 때도 그런 파일이 있으면
  `too_large`로 답하고, 래퍼는 `적용하지 않음. 200000자보다 긴 방어 파일이 있음.`과 그 파일을 찍음.
- 룰 테스트의 재생: 워게임의 정상 HTTP 케이스를 probes로 돌림. 워게임 점검의 알림 검사는 공격 케이스도 같은 길로
  돌림(`rules.check_alerts`). 실제 대상, 실제 센서, 라운드의 알림은 건드리지 않음.
  - IDS: 센서 노드에서 같은 고정 이미지와 `suricata.yaml`로 케이스 pcap을 모은 폴더에 `suricata -r`을 한 번 돌리고,
    `/var/log/suricata` 밖의 임시 `eve.json`에서 알림마다 `pcap_filename`으로 케이스를 가림.
  - WAF: cr-waf에 따로 띄운 nginx 마스터(자기 prefix, `127.0.0.1`의 임시 포트, 자기 audit log)가 loopback의
    `probe-upstream.py`를 upstream으로 씀. stub이 응답할 때까지 기다린 뒤, probes의 요청 전부를 순서대로 `curl`
    하나(`--config`, 요청마다 `next`)로 SSH 한 번에 보내고 임시 audit log와 답 기록을 읽은 뒤 내림. 답 기록은 임시
    nginx가 요청마다 남기는 클라이언트 포트(`$realip_remote_port`), 상태, 사이트의
    상태(`$upstream_status`)임(`crs.ANSWER_SHAPE`).
    - `curl`은 `127.0.0.1`에서 보내지만 임시 nginx와 ModSecurity는 가상 사용자 주소에서 온 요청으로 읽음: 요청마다
      `X-Forwarded-For`에 가상 사용자 주소를 적고, 임시 nginx는 실제 WAF가 edge의 `X-Forwarded-For`를 믿는 것처럼 `127.0.0.1`이
      보낸 `X-Forwarded-For`를 클라이언트 주소로 씀(`crs.ASKED_BY_THE_CUSTOMER`). 그 주소는 라운드 중 정상
      요청(`customers.fire_pass`)이 같은 케이스를 보내는 주소임. 크롤러 주소와 `declaration.yaml`에서 `operator`가 있는
      출발지(Google, Censys 등)의 주소는 뺌(`domain.addresses.people_of`). 가상 사용자 주소를 적지 않으면 `127.0.0.1`을 허용
      목록에 넣은 방어 파일(`allow 127.0.0.1; deny all;`, `!@ipMatch 127.0.0.1,...`)이 가상 사용자를 막아도 replay가 찾지 못함.
      워게임 점검의 알림 검사는 라운드가 없어 가상 사용자 주소를 적지 않음.
    - 임시 nginx는 방어 파일의 `limit_req`와 `limit_conn`을 dry run으로 돌림(`crs.LIMITS_RUN_DRY`, 방어 파일이 적은
      `limit_req_dry_run`, `limit_conn_dry_run`은 삭제함). 정상 요청을 간격 없이 잇달아 보내므로 그대로 두면
      `$server_name`처럼 가상 사용자 전체가 같이 쓰는 키의 제한이 앞의 몇 건 뒤로는 모두 503으로 답해, 그 뒤 단계(`auth_basic`,
      `proxy_pass` 없는 `location`)에서 막는 버전을 찾지 못함.
    - 요청마다 `Connection: close`로 새 연결을 쓰므로 `curl`이 찍는 자기 포트로 그 요청의 기록을
      찾음(`crs.HEARD_SHAPE`). 방어 파일이 `set`이나 `map`으로 `$http_x_request_id`를 바꿀 수 있어 마커로는 찾지 않음.
    - `User-Agent`를 적지 않은 정상 요청에는 가상 사용자의 브라우저 이름을 붙임(`customers.yaml`의 `agents`를 정상 요청
      순서대로 돌아가며 하나씩, `domain.traffic.browser_of`). 라운드 중 60초마다 보내는 정상
      요청(`customers.fire_pass`)도 같은 이름으로 보냄. 붙이지 않으면 `curl`의 이름으로 나가, `curl`을 막는 방어 파일이
      가상 사용자를 막은 것으로 셈. 기록에 쓰는 변수를 다시 정의하는 파일은 nginx가 거부하고, `access_log`는 플랫폼이 거부함.
    - 기록이 없는 요청은 `curl`이 받은 상태가 400 이상이면 WAF가 막은 것으로 봄.
    - WAF가 막은 것으로 보는 답은 2가지임. 사이트에 묻지 않은 답(`return 404`, 답 없이 끊는 `return 444`, redirect도
      포함)과 사이트가 준 상태를 400 이상으로 바꾼 답임(`crs.refused_by_waf`). 사이트 자체의 400 이상, 응답 없는 사이트
      대신 nginx가 준 502는 막은 것으로 세지 않음. 499는 `curl`이 제한 시간(`crs.PROBE_TIMEOUT`)을 넘겨 스스로 끊은
      요청이면 세지 않고, WAF가 `return 499`나 `status:499`로 답한 것이면 막은 것으로 셈.
  - 결과는 `domain.verdicts`가 마커로 알림을 묶어 케이스마다 `alerted`, `refused`(IDS는 `null`), `corroborated`
    (`expect`를 통과했는지)를 냄.
  - 할당과 엔진마다 한 번에 하나만 돎.
- `GET waf/terminal/`: cr-waf 관리 주소로 가는 점프 권한, 계정 `analyst`. 방어 파일만 쓸 수 있고 `sudo nginx -t`,
  `-T`, `-s reload`, `systemctl reload nginx`만 root로 돌리며, 네트워크는 loopback만 닿음(`curl`로 WAF를 거쳐
  사이트를 시험).
- `GET ids/terminal/`: 첫 센서가 있는 노드(cr-infra) 관리 주소로 가는 두 번째 점프 권한, 계정 `analyst`(키 이름
  `cr-session-<player>-ids`). 토폴로지의 `cr-ids`가 적은 룰 파일만 쓸 수 있고 eve 로그는 `adm`으로 읽으며,
  `sudo suricata -T`와 토폴로지의 reload 명령(`suricatasc -c reload-rules`)만 root로 돌림. 라우터 파일, 가상 사용자
  프로그램과 기록, docker, `nft`에는 닿지 않고 네트워크는 `127.0.0.0/8`과 `::1`만 닿음. 이 박스의 로그 중계가
  자기 주소의 514번에서 받은 로그를 WAF 로그로 넘기기 때문에, 자기 주소로 가는 패킷(이것도 `lo`로 나감)도 막음.
- 두 권한 모두 라운드가 끝나면 회수하고,
  `sandbox.jump.end_account`가 그 박스의 `analyst` crontab과 `at` 작업을 지우고 linger를 끄고 로그인 세션을 끝낸 뒤
  남은 프로세스를 모두 죽임. `nohup`, cron, `at`, `systemd --user`로 띄운 것이 다음 라운드까지 남지 않음.
- 터미널에서 reload한 내용은 그 박스의 reload 알림을 받을 때(`training/round/notices.py`) 기록됨. 플랫폼이 시작할 때와
  라운드가 끝난 뒤에는 `training.defence.rules.record_terminal_reload`가 다시 읽음.
  - `analyst`가 sudo로 돌리는 reload는 래퍼(WAF는 `/usr/local/sbin/nginx`, 센서는 `/usr/local/bin/suricatasc`)를 거치고,
    래퍼는 불러올 파일을 `analyst`가 쓸 수 없는 root 0700 폴더(`/var/lib/cr-reloaded/waf`, `.../ids`)에 복사하고, 그
    복사본을 root만 쓸 수 있는 새 파일로 원래 경로에 깐 뒤 reload함. 성공하면 그 시각(`at`)을 남기고, 그다음에야
    `analyst`에게 쓰기 권한을 돌려줌. 그래서 엔진이 읽는 것은 스냅샷과 똑같고, reload 도중의 쓰기는 거부되며, 미리 열어
    둔 파일 디스크립터로 쓴 내용은 교체된 옛 파일에 들어가므로 적용되지 않음. 래퍼는 INT, TERM, HUP을 무시하고
    `flock`으로 한 번에 하나만 돌며 `mktemp -d`로 만든 자기 폴더에서 준비함.
  - 플랫폼은 이 스냅샷을 읽어, 그 시각이 마지막 버전에 적어 둔 시각(`RuleSet.reload_seen`)과 다르고 내용이 다르면
    `source: terminal`인 새 버전으로 기록함. 내용이 같으면 `reload_seen`만 옮기고, 버전이 적용된
    시각(`RuleSet.reloaded`, 처음 기록할 때 한 번만 씀)은 바꾸지 않음. 그래서 reload한 뒤 플랫폼이 스냅샷을 읽기 전에
    파일을 또 고쳐도 플랫폼은 reload한 내용을 기록하고, 고친 파일은 건드리지 않음. 고치기만 하고 reload하지 않은 파일은
    돌고 있지 않으므로 기록하지 않음.
  - 라운드 시작 때 적용한 WAF 파일과 IDS 룰은 `source: setup`인 1번 버전으로 기록함.

## 점수

점수를 내는 함수는 `training.round.lifecycle.score(round)` 하나뿐이고, 이 함수가 양쪽 기록을 모아 `scoring.score.score(...)`를 부릅니다.
`scoring/`에는 view가 없고, 점수 API는 `training/round/views.py`에 있습니다. 응답 형태는 `openapi/schema.yaml`의
`Score`(`round_score`)이고, 아래는 그 칸의 뜻입니다.

- `penalty: true`는 게임 규칙으로 잃은 목표라는 뜻임. 방어 실패(`defender_failed`)로 끝난 라운드는 남은 목표를 모두 잃은
  것으로 적고(`scoring.losses.penalise_kept`), 이 목표에는 `attributed_marker`(목표를 잃게 한 행동의 마커)가 없음.
- `objectives`는 목표마다 잃었는지를 담음(user-orders #266, DECISIONS 2026-12-23). 잃었는지는 대상의 정답 데이터로만
  정하고, 위의 `penalty`만 예외임.
  - w1은 공격자가 가져간 해시가, 판정 스크립트 `reset`이 라운드 시작 때 비밀번호를 정하고 출력한 해시와 정확히 같으면 잃음. w2는 회원
    해시가 같거나, 라운드 시간 안에 DB trigger가 변경을 적었으면 잃음.
  - 목표를 잃기 전에 WAF가 막은 공격은 결과에 잃지 않은 목표로만 남음.
- 잃은 시각(`fell_at`, `ObjectiveLoss.achieved_at`)은 데이터가 나간 시각임(DECISIONS 2026-12-11). loot로 잃은 목표의
  시각은 다음 순서로 정하고(`domain.scoring.fall.fall_of`), 어느 규칙으로 정했는지를 `timed_by`에 적음.
  - `answer`: 제출한 값 가운데 맞은 값이 그 목표를 잃을 만큼 처음으로 모인 응답이 끝난 시각.
  - `action`: 그런 응답이 없으면 `attribute()`가 고른 행동이 끝난 시각. `attribute()`는 그 목표를 적은 케이스(공격
    요청의 `objectives`, 라운드 스냅샷의 `cases`) 가운데 WAF가 막지 않은 마지막 행동을 고르고, 제출 전에 그런 케이스가
    없으면 WAF가 막지 않은 마지막 공격 행동을 고름. 사람이 kali에서 보낸 요청에는 케이스가 없으므로 그 마지막 요청이
    시각을 정함(DECISIONS 2026-12-21, user-orders #257).
  - `submission`: 둘 다 없으면 제출 시각. 제출 시각은 `submitted_at`에도 따로 둠.
- 플랫폼은 응답에 어떤 값이 담겼는지를 다음과 같이 남김. 목표마다 값이 담긴 응답은 `ObjectiveLoss.answers`(마커, 끝난
  시각, 계정 이름, `going`)에 있음.
  - 자유 요청과 사이트 창 요청은 응답 본문에서, HTTP 케이스는 curl 출력에서 어떤 reset 값이 보였는지를 그 자리에서
    확인해 `Action.meta.values_held`에 계정 이름으로 적음.
  - 도구 실행은 제출 때 kali의 `/var/lib/cr-runs/<run>/output`을 읽고(`sandbox/attacker.run_answers`, 실행마다 2
    MiB까지) `exit` 파일이 쓰인 시각을 끝난 시각으로 씀. 끝난 실행은 `values_held`, `answered_at`을 적어 두고 다시 읽지
    않음. 제출 때 아직 돌던 실행은 제출 시각에 끝난 것으로 보고 `going`을 붙이며, 그 응답이 목표를 정하면
    `submission`임.
  - kali 터미널에서 친 명령의 출력은 보관하지 않으므로, 그렇게 얻은 값은 제출해야 목표를 잃음.
  - 라운드가 끝난 뒤 읽기는 아직 잃지 않은 loot 목표가 있으면 같은 응답을 한 번 읽어, 거기 담긴 값으로 판정되는 목표를
    제출 없이 잃은 것으로 적음(`lifecycle.lose_what_answers_held` → `scoring.losses.lose_by_answers`). 판정과 시각은
    제출과 같고 `submitted_at`은 null임. 읽지 못하면 제출한 값만으로 판정함.
- WAF가 403, 429, 503으로 막은 요청은 아무것도 가져오지 않았으므로 `attribute()`가 고르지
  않음(`domain.scoring.fall.answered_until`). 막혔는지는 제출 때는 `Action.meta.status`로, 판정 때는 edge 기록의 상태로
  봄. edge 기록에 요청이 있는 행동은 WAF가 막지 않은 마지막 요청이 끝난 시각에 끝난 것으로 봄. 제출 때 아직 돌던 실행은
  edge 기록에 요청이 없으면 제출 시각에 끝난 것으로 봄.
- 판정은 loot로 잃은 시각을 edge 기록의 출발지 요청과 행동마다의 요청까지 넣어 다시 정함(`scoring.score.timed_again`,
  `lifecycle.settle`이 아직 도는 실행을 넘김). kali 터미널에서 친 명령은 응답이 남지 않기 때문임. 이때 보관한 응답은 그
  행동의 WAF가 막지 않은 마지막 요청에서 끝난 것으로 보고(`domain.scoring.fall.capped`), `attribute()`의 행동도 다시
  고름.
- 대상의 `check`가 판정하는 변경 목표(`timed_by: check`)의 시각은 워게임의 `/opt/range/check`가 찍는 `at`임.
  w2에서는 DB의 trigger가 값이 바뀔 때 적은 `UTC_TIMESTAMP(6)`(마이크로초)임.
  - 끝을 누른 뒤 공격자를 끊기 전에 commit된 변경은 라운드 끝 시각(`ended`)으로 저장함. 끝을 누르기 전에 시작한 읽기도
    check를 읽은 뒤 DB에서 끝 시각을 다시 읽음(`lifecycle.end_so_far`).
  - 시간 제한보다 100 ms 넘게 늦은 변경은 버림(`scoring.losses.in_the_round`).
- 목표의 공격 행동(`domain.scoring.objectives.attack_actions`)은 공격자 출발지에서 보낸 행동 가운데 목표를 잃기 전에
  시작한 행동 전부임. `first_action_at`은 그 가운데 첫 행동이 시작한 시각임.
  - loot로 잃은 목표는 데이터가 나간 시각(`achieved_at`)까지 시작한 행동과, 그 시각을 정한 행동(`timed_marker`: 값이
    담긴 응답을 받은 행동이나 `attribute()`가 고른 행동)을 넣음. 시각을 정한 행동은 시작을 플랫폼 시계로, 끝을 edge 로그
    시계로 재어 몇 ms 뒤에 시작한 것으로 찍힐 수 있으므로 따로 넣음.
  - 변경 목표는 변경 시각에서 200 ms(`CHECK_SLACK`) 뒤까지 시작한 행동을 넣음. target 시계와, 행동 시각을 찍은 infra
    시계가 각각 플랫폼 시계와 100 ms(`CLOCK_SKEW`)까지 서로 반대쪽으로 어긋날 수 있기 때문임. 대상 시계와 플랫폼 시계를
    비교하는 곳은 여기뿐임.
- `attributed_marker`는 위의 시각을 정한 행동임. 변경 목표에서는 변경 시각에 진행 중이던 마지막 행동이고, 응답이
  변경보다 200 ms 넘게 앞서 끝난 행동은 뺌. 그런 행동이 없으면 마지막 공격 행동임. 응답이 막힌 요청도 사이트를
  바꿨을 수 있어 변경 목표에서는 막힌 행동도 셈.
  - edge 기록에 있는 요청이 모두 403, 429, 503이거나, edge 기록에 요청이 없고 행동의 상태가 그 셋 가운데 하나인
    행동(`ActionRecord.refused`)은 공격 행동에 들어가도 loot로 잃은 목표의 `attributed_marker`가 되지 않음.
  - 정상 케이스는 `attributed_marker`가 되지 않음.
- 알림은 점수에 쓰지 않음. 공격 요청의 `expect`는 워게임 버전의 점검이 읽음: 공격 요청이 받은 알림 가운데 signature가
  정상 요청에는 뜨지 않았고 `expect`의 글을 담은 알림이 있어야 통과함(`domain.scoring.corroborate.corroborated`).
  - edge 기록에서 WAF가 스스로 403으로 답한 줄(`deny`; ModSecurity가 막은 요청은 그 감사 기록이 알림임), 사이트에 묻지
    않고 429나 503으로 답한 줄(`limit_req`, `metrics.limited_line`)은 알림으로 세지 않고, 알림 목록에는 남음(WAF 접근
    로그의 그 줄은 Kibana에 남음). nginx가 요청을 읽지 못해 스스로 답한 400(WAF나 edge)은 알림임(2026-11-16).
  - ModSecurity 알림의 요청이 막혔는지는 edge 기록으로 정함. 사이트가 스스로 400이나 403으로 답한 요청의 알림은 감사
    기록의 상태 코드나 엔진 모드와 상관없이 막지 않은 알림으로 봄. 다만 같은 요청에 edge가 막은 기록도 있으면 감사
    기록대로 둠. 같은 요청은 마커가 같은 요청이고, 마커가 없으면 2초 안에 같은 주소에서 같은 경로로 간
    요청임(`alerts.stored_all`, 2026-12-21). 감사 기록이 400이나 403인 요청만 ModSecurity가 막은 요청으로 읽으므로, 그
    요청의 두 번째 기록으로 보고 빼는 edge 줄도 그 두 상태뿐임. 429, 503 줄은 언제나 따로
    셈(`domain.types.MODSECURITY_STATUSES`, `metrics.refusals_among`).
- 목표의 순서는 워게임 문서의 `objectives`에 적힌 순서임.
- 2026-12-23 전에 저장된 라운드 기록의 점수에는 탐지와 대응 값(`detected`, `detected_by`, `window_actions`, `responded` 등)과
  출발지별 알림 수(`alerts`, `case_alerts`, `all_alerts`)가 남아 있음. DB에는 그대로 두고, `record_read`는
  `records.as_shown`(`NOT_SHOWN`)으로, `round_score`는 serializer로 빼고 내보냄(user-orders #257, #266).
  `ObjectiveLoss.seen` 열도 남아 있지만 읽거나 쓰는 코드는 없음.
- `fell_at`, `submitted_at`, `timed_by`: 목표를 잃은 시각(데이터가 나간 시각), loot 제출 시각, 그 시각을 정한 규칙
  (`answer`, `action`, `submission`, `check`; 이 값이 생기기 전에 저장된 점수와 손실, penalty 손실은 null). 결과 표는
  `fell_at`을 성공 시각 열에 보임. 공격 성공 칸은 잃은 목표가 O, 잃지 않은 목표가 X이고, 판정 전에는 비어
  있음. 완전하지 않은 기록(`incomplete`)에서는 잃지 않은 목표의 칸만 비워 둠.
- `free_actions`: 공격자 출발지마다 보낸 요청 수와 WAF의 룰, `deny`, 요청 제한이 막은 수.
- `mistakes`, `mistakes_allowed`, `judged_without_logs`: 센 방어자 실수, 허용 횟수, 로그를 다 받지 못한 채 판정했는지.
  `lifecycle.shown_score`가 점수에 붙이고 `records.keep`이 그대로 보관하므로 결과 화면과 기록의 답이 같음. 2026-12-23
  전에 저장된 기록의 실수는 마이그레이션 `training/0041`이 라운드 로그에서 옮겼고 막은 주소와 요청은 비어 있음. 그 기록에는
  `judged_without_logs`가 없음.
- 출발지 요청: edge 요청 기록에서 라운드 시작부터 끝까지 이 라운드의 공격 출발지(현재 출발지와 소진된 출발지 모두, `Origin` 행)에서 온
  요청 가운데 플랫폼이 보낸 행동의 마커가 없는 줄은 그 공격자의 행동임(`telemetry/edge_log.origin_requests`,
  `elastic.access_record`의 `host`는 nginx `vhost`). kali 셸의 `curl`이 여기에 들어감.
  `training/attack/actions.actions`가 한 줄마다 `origin_request` 행동(마커 `log:<문서 id>`, 시각 상관)을 덧붙이고,
  선언된 케이스가 아니므로 `free_actions`로만 셈. 목표를 잃기 전에 보낸 요청이면 목표의 공격 행동에 들어감(위).
  점수는 판정 때 edge
  기록을 읽으므로 기록이 늦게 들어와도 됨. loot 제출과 `check` 변경 관찰은 DB의 행동만 보고, 판정이 loot 손실의
  시각을 edge 기록의 요청까지 넣어 다시 정함(위). URI가 있는 알림은 요청 대상이 로그의 요청 대상과 같은 출발지 요청에만 붙음.
- 플레이어는 라운드가 끝난 뒤에만 읽음(진행 중은 `409 round_running`). `pending`은 늦은 판정(`Round.judged_at`)이 끝나기
  전까지 참임.

## 출발지 IP 소진

`training/attack/origins.py`가 맡습니다. 라운드의 출발지는 `Origin` 행(`spent_at`, `spent_by`)입니다.
공격자는 출발지 IP 여러 개로 공격합니다. 방어자가 WAF에서 그 IP를 막으면 소진됩니다.

| 막은 방법 | 소진되나 |
|---|---|
| 방어자가 reload한 WAF 버전의 nginx `deny`가 그 IP를 덮음 | 됨. 그 버전이 적용된 시각(`took_effect`)에 |
| 그 `deny`가 가상 사용자 주소도 덮어 되돌림(`deny all;` 등) | 안 됨 |
| nginx `limit_req` | 안 됨(2026-12-13, user-orders #210) |
| CRS 룰의 403, ModSecurity `@ipMatch` | 안 됨 |
| `geo`와 `return 403` | 안 됨 |

- `limit_req` 하한은 `platform/training/traffic/customers.yaml`에서 가장 바쁜 가상 사용자 출발지의 분당 요청 수의 두 배임
  (`limit_floor_rpm`). 정상 요청이 있는 워게임은 모두 같은 하한(90 r/m, burst 4)이고, 없는 워게임은 하한이 없음.
  하한보다 낮은 `limit_req`는 reload 때 거부됨.
- 소진돼도 kali는 그 주소를 그대로 씀. 그 주소의 요청은 nginx까지 가서 `deny`의 403을 받음.
  공격 상태의 `remaining.origin_spent`가 참이 되고 콘솔은 맨 위 한 줄과 출발지 IP 화면에서 현재 IP에 "차단됨"을 붙임.
- 출발지는 공격자만 바꿈. `attack_choose_origin`(콘솔의 IP 목록에서 고르기)은 고른 출발지로, `attack_next_origin`은
  목록에서 다음의 소진되지 않은 출발지로 옮기고, 돌던 도구를 멈춤.
  - 소진되지 않은 채 떠난 출발지는 다시 고를 수 있음. 소진된 출발지는 고를 수 없음(`409 origin_blocked`).
  - 옮긴 뒤 kali가 쓰지 않는 소진된 출발지는 infra VM의 라우터가 끊음. 이미 맺은 연결도 끊김.
- 출발지가 다 떨어지면 공격 API 쓰기는 `409 origins_spent`이고 라운드가 끝남.
- 공격 API 응답에는 남은 출발지가 실림. 성공 응답은 `remaining` 블록, 모든 응답은 `X-Origin`, `X-Origins-Left` 헤더임.
  콘솔에는 "남은 IP"로 보임.
- 가상 사용자 요청은 infra VM에서 가상 사용자 주소로 나감. 가상 사용자 주소는 소진 대상이 아니고 공격 출발지와 겹치지 않음.

위 동작은 코드에서 다음과 같이 구현합니다.

- 소진은 WAF 로그를 읽지 않고 reload 때 정함. 터미널 WAF 버전을 기록하면(`training/round/reloads.py`, 끝난 뒤 읽기와
  플랫폼이 뜰 때 읽기는 `lifecycle.terminal_reloads`) `lifecycle.spent_by_versions`가 터미널 버전마다
  `attack.spend_by_deny` → `origins.spent_by_deny`를 불러, 아직 소진되지 않은 출발지 가운데 그 버전의 nginx `deny`가
  덮는 것(`crs.nginx_denied`, location 안의 `deny all`은 빼고)을 그 버전의 `took_effect`로 `spent_by: deny` 소진함.
  - `deny`가 가상 사용자 주소를 덮은 버전(`defence.deny_put_back`)은 되돌리므로 건너뜀. 방어 Agent의 버전도 되돌리고, 실수는
    사람만 셈. 정상 요청이 없는 워게임에서는 되돌리지 않으므로 그런 `deny`도 소진함.
  - 라운드 시작과 끝 사이의 버전만 셈. 한 번 소진된 출발지는 처음 소진 시각을 지킴. nginx 오류 로그는 Kibana에만 감.
- ModSecurity-nginx는 phase:1 룰을 rewrite 단계에서, phase:2 룰을 preaccess 단계에서 `limit_req`보다 먼저 실행함. nginx
  `deny`는 그 뒤 access 단계에서 실행됨. 그래서 CRS가 먼저 막은 요청은 `limit_req`와 `deny`에 닿지 않고, 오류 로그에
  `access forbidden by rule` 줄도 남지 않음. `sites.conf`는 403을 `error_page`로 다른 `location`에 넘기지 않음. 넘기면 phase:1에서
  막힌 요청이 `limit_req`를 지나게 되어, 한도를 넘은 주소의 요청 하나가 룰로 차단과 limit_req로 차단에 한 번씩 집계됨.
- `limit_req` 하한은 `domain.traffic.limit_floor`가 `customers.yaml`의 `users`, `origins` 가중치, `rate`(없으면 초당
  1건)로 계산함. `training.content.problems.snapshot`이 라운드 설정에 `limit_floor_rpm`으로 넣음.
- `RuleSet.took_effect`는 기록된 reload 시각과 저장 시각 중 이른 쪽이고, reload 시각이 없으면 저장 시각임.
- 출발지가 소진되면 `origins.announce`가 이벤트만 남김. 공격자가 `attack_choose_origin`이나 `attack_next_origin`을
  부르면 `origins.switch`가 고른 출발지에 쓰기 시작한 시각(`Origin.worn_at`)을 적고, 소진된 출발지 가운데 아직 떠난
  시각(`left_at`)이 없는 것에 그 시각을 적고, `sandbox.edge.spend`가 그 주소를 `spent` 집합에 넣고 conntrack을 지움.
  - `edge.nft`에서 이 drop 규칙은 established 허용보다 앞에 있어야 열린 연결도 끊김. 이어서 도구 실행을
    멈춤(`stopped_by: origin_left`).
  - `spent` 집합은 소진된 출발지 가운데 kali가 떠난 것(`left_at`이 있는 것)만 담음. 소진되지 않은 채 떠난 출발지는
    `left_at`이 없고 `pool`에만 남음.
- 가상 사용자 요청은 kali를 거치지 않고 infra VM에서 나감. infra는 가상 사용자 주소를 dummy 링크 `customers`에 /32로 들고,
  그 주소에서 같은 VM의 edge(라우터 주소 443)로 보냄. 가상 사용자 주소는 바깥 NIC로 들어오지 않으므로 `pool`에도 `spent`에도
  들어가지 않고, kali가 가상 사용자 주소를 붙여 보내면 `pool` 밖 주소라 edge에서 버려짐.
- 라운드를 시작할 때 `origins.draw_addresses`가 출발지마다 공격자 주소 하나와 가상 사용자와 봇 주소를 그 대역의 호스트
  가운데에서 무작위로 뽑음(`domain/addresses.py`, 대역 크기 그대로, 한 라운드에서 겹치지 않음, kali의 고정 주소 제외,
  필요한 수보다 호스트가 많지 않은 대역은 전부). 공격자 주소는 kali 인터넷 NIC에 /32로(고정 주소 말고는 지움),
  가상 사용자 주소는 infra의 `customers`에 /32로(먼저 비움) 붙이고 `Round.traffic["addresses"]`에 적음. `Origin` 행,
  `origins.customer_origins`, `training.defence.rules.customer_addresses`가 이 값을 읽음. slot은
  부팅할 때 고정 주소로 뜨고, 라운드를 시작할 때 이 주소로 바뀜.
- 출발지를 쓸 때(`attacker.wear_origin`) `set-origin`의 SNAT과 함께 kali 기본 경로의 `src`도 그 주소로 바꿈.
  nmap `-sS` 같은 raw 패킷 도구는 응답을 SNAT이 되돌리기 전에 잡으므로, `src`가 고정 주소로 남으면 응답을 못
  알아보고 포트를 `filtered`로 적음. 로그 전송(121.134.88.42:514)만 고정 주소로 SNAT해 소진된 출발지에 막히지
  않게 함. 주소를 다시 붙이기 전(`hold_origins`)에는 `src`를 고정 주소로 돌려 기본 경로가 지워지지 않게 함.
- 라운드를 시작할 때 `sandbox.edge.restart`가 `pool`과 `spent`(떠난 출발지)를 비우고 새 라운드의 주소로 다시 채움. slot은
  할당을 반납할 때만 다시 만들어지므로, 그러지 않으면 같은 할당의 다음 라운드가 앞 라운드에서 소진된 출발지를
  물려받음. 라운드 중에는 infra의 `slot-boot`가 테이블을 다시 읽은 뒤 보내는 `edge-loaded` 알림을 받을 때(플랫폼이 뜰 때도
  한 번) `origins.keep_edge`가 라우터의 `pool`을 라운드의 출발지와 견주어, 다르면 같은 식으로 두 집합을 다시 채움.
- 라운드가 끝나면 `training.attack.origins.close_edge`가 두 집합을 비움. 라운드 밖의 요청은 어느 라운드에도 들지 않으므로, 비우지
  않으면 kali에 남겨 둔 프로세스가 라운드 사이에 대상을 칠 수 있음.
- `pool` 밖 주소도 established 허용보다 앞에서 버림. kali의 인터넷 포트는 모든 주소를 허용(`0.0.0.0/0`
  allowed address pair)하고 학습자는 sudo가 있으므로, 이 규칙이 없으면 출발지 서브넷의 안 쓰는 주소를 붙여
  보낸 요청은 막혀도 소진되지 않음.
- 그래서 출발지 서브넷에서 나가는 요청은 모두 `pool`에 든 주소로 나감. 케이스, 도구, 요청, 공격 쪽 사이트 패널은 지금
  쓰는 출발지(`origins.wearing`)로 보내고, 라운드에 출발지가 없으면 `pool`부터 채움. 터미널도 권한을 주기 전에 같은
  식으로 채움.
  - 행동에 적는 출발지는 kali가 지금 쓰는 주소(`worn_at`이 가장 늦은 출발지)임. 그래서 소진된 뒤 공격자가 아직 옮기지
    않은 사이에 보낸 행동도 실제로 나간 IP로 적힘.
  - 가상 사용자와 방어 쪽 사이트 패널은 infra에서 가상 사용자 주소로 보내고, 라운드가 없는 probe 할당은 케이스마다 쓰는 출발지를
    `sandbox.edge.admit`으로 `pool`에 넣음.

## 이벤트

`telemetry/events.py`가 종류마다 본문 스키마와 보는 쪽을 정합니다.

| 종류 | 보는 쪽 |
|---|---|
| `round.starting`(시작 준비에 들어감, 시작을 누른 시각을 담음), `round.start_refused`(시작이 거절되어 라운드가 시작 전으로 돌아감), `round.started`, `round.ending`(끝내기 시작, 이유를 담음), `round.ended`, `round.judged`, `player.joined`, `player.bot_run`(Agent 실행의 상태가 바뀜: 가져감, 멈춤, 끝냄. 콘솔 머리줄과 range 화면이 다시 읽음) | 양쪽 |
| `action.sent`, `tool.started`, `tool.ended`, `command.run`, `commands.stopped`, `commands.unmarked`, `origin.spent`, `origin.switched`, `origins.spent`, `loot.refused`, `mission.done`(미션 하나가 끝남. 단계가 보이는 라운드, 곧 sandbox 라운드와 문제가 단계를 정한 라운드에서만 남김. 레드팀 메모가 읽음) | 공격, 관리자 |
| `alert.seen`, `rule.applied`, `rule.refused`, `rule.rolled_back`(실수가 나온 버전이나 가상 사용자 주소를 막은 방어 Agent의 버전을 플랫폼이 직전 버전으로 되돌림), `defence.mistake`, `origin.refused`(deny로 공격자 IP 하나를 막음) | 방어, 관리자 |
| `objective.lost` | 양쪽(누구 행동인지는 관리자만, 방어 실패로 잃은 목표는 `penalty: true`) |

점수와 판정은 행(`Action`, `Detection`, `ObjectiveLoss`, `RuleTest`, `RuleSet`)을 읽습니다. 이벤트는 피드로만 쓰고, `mission.done`만 레드팀 메모의 단계 완료를 담습니다.

## Agent

`bots/`는 `/api/`의 클라이언트입니다. 서버는 Agent 플레이어를 사람 플레이어와 똑같이 다룹니다. 자세한 규칙은
[bots/README.md](../bots/README.md)에 있습니다.

### Agent가 API를 부르는 방식

- `tools.py`가 커밋된 스키마에서 쪽별 도구 명세와 `shell`을 만듦. 도구는 자기 쪽 동작, 라운드 읽기, 할당
  하트비트임. 상대 쪽 동작과 사람용 `defence_kibana`는 빠짐.
- `calls.py`는 그 쪽에 없는 도구(상대 쪽 도구 포함)를 `unknown_tool`로 거부하고, 도구 명세로 인자를 검사한 뒤
  `rest.py`로 한 번 호출함. `cli.py`도 어느 쪽에도 없는 도구와 `--side`로 고른 쪽에 없는 도구는 부르기 전에 거부함.
- `rest.py`는 스키마의 `operationId`에서 메서드, 경로, 쿼리를 찾아 보냄. 생성 클라이언트는 없음.
- `shell`은 사람 플레이어와 같은 셸임. `attack_terminal`이나 `defence_waf_terminal`이 주는 SSH 권한으로 점프
  호스트를 거쳐, 공격 박스나 WAF(`analyst`)에서 명령 하나를 실행함(`shell.py`).
- 방어 Agent에는 `ids_shell`도 있음. `defence_ids_terminal`로 센서 호스트(`analyst`)에서 실행함. IDS 룰은
  이것으로만 바꿈.
- 방어 Agent에는 룰을 테스트하거나 적용하는 도구가 없음. 사람과 같이 `shell`과 `ids_shell`에서 파일을 고치고
  reload하며, `limit_req`가 있는 WAF reload는 플랫폼이 하한을 보고 답할 때까지 기다림.

### 누가 Agent 플레이어를 만들고 띄우나

- 승인된 계정은 누구나 `{step}` 플레이어(Agent 난이도로 만든 Agent 플레이어)가 있는 라운드를 열 수 있음(DECISIONS 2026-12-03).
  이 플레이어는 플랫폼이 띄움.
- `{name}` 플레이어(토큰을 한 번 돌려주는 외부 드라이버)는 관리자만 만듦.
- 라운드가 시작되면 `training/round/bot_runs.py`가 Agent 플레이어마다 `BotRun`을 만듦.
- 실행기가 `bot_run_claim`(태그 `bots`, 실행기 키 `IsLauncher`)으로 실행을 가져감. 이때 플레이어 토큰, 모델,
  속도, 허용 동작을 받음. `wait_s`(최대 55)를 주면 실행이 쌓일 때까지(`bot_runs.queue`가 commit 뒤 깨움) 그 시간만큼
  기다렸다가 `204`로 답함(long-poll). 가져갈 때, 멈출 때, 끝낼 때 `player.bot_run` 이벤트를 쌓음.
- 실행기는 `bot_run_report`로 메모를, `bot_run_finish`로 종료를 알림.
- 속도와 허용 동작 제한은 실행기의 프록시가 맡음.

### 실행기(compose 서비스 `bots`)

- 실행기는 `bots/launcher.py`, 이미지는 `cr-bots`임. 이미지에는 `bots/`와 `openapi/schema.yaml`만 있음.
- 실행마다 `127.0.0.1`에 `relay.py`를 띄우고, 그 뒤에 Claude Code를 print 모드(stream-json 입력)로 실행함.
- 실행마다 라운드 이벤트 스트림을 따라감(`bots/rest.py`의 `stream`과 `messages`). `round.ended`나 `round.judged`가 오면
  바로 확인하고, 단계 간격의 확인은 모델이 턴 사이일 때만(스트림이 끊겨 있으면 늘) 읽음.
- 자식은 relay 주소와 실행 키만 받음. 플레이어 토큰은 relay만 쥠.
- relay는 속도를 넘긴 호출을 차례가 될 때까지 최대 75초(`HOLD_MAX_S`) 기다렸다가 보냄. 차례가 그보다 멀면
  `429 pace_limited`, Agent 난이도가 주지 않는 동작이나 케이스면 `403 not_at_this_step`으로 거부함.
- 공격 Agent의 첫 행동은 라운드가 시작되고 `min_gap_s`가 지난 뒤에 나감. 방어 Agent의 첫 명령은 바로 나감. 공격 Agent의
  `min_gap_s`는 1~3단계 75, 30, 10초이고, 5분에 4, 10, 30회인 행동이 고르게 나감.
- 실행기는 플랫폼을 compose 이름 `http://platform:8000`으로 부름. 그래서 `bin/cloud up`이
  `openstack.env`의 `DJANGO_ALLOWED_HOSTS`에 `platform`을 넣음(`sandbox/cloud_config.py`).
- nginx는 세션 쿠키 없이 Bearer 헤더로 온 요청을 그 헤더로 묶음(`api_client`). Agent 플레이어마다 사람 세션처럼
  따로 셈.

### 실행이 끝나는 때

- 공격 Agent도 라운드가 끝날 때까지 세션을 닫지 않음. 실행기가 30초(`watch.DEFAULT_WATCH_S`)마다 `attack_state`를
  읽어(`watch.EndWatch`), 턴이 끝났는데 라운드가 아직 돌면 다음 요청을 보내라는 메시지(`KEEP_PLAYING`)를 보내고, 단계가
  `ended`가 되면 라운드가 끝났으니 멈추라는 마지막 메시지를 보내고, Agent가 답하면 입력을 닫음.
- 방어 Agent는 라운드가 끝날 때까지 세션을 닫지 않음. 턴이 끝나도 실행은 이어짐.
- 실행기는 Agent 난이도의 `watch_s`(1~3단계 75, 30, 10초)마다 플레이어 토큰으로 `defence_state`, `defence_alerts`,
  `defence_traffic`를 커서를 이어 읽음. 새 알림, 거부, 처음 보는 출발지 주소, 단계 변화가 있으면 그것을 담은
  메시지를 하나 더 보냄(`watch.py`). 알림과 주소는 20개까지 보이고 나머지는 개수만 보임.
- 단계가 `ended`가 되면 라운드가 끝났으니 멈추라는 마지막 메시지를 보내고, Agent가 답하면 입력을 닫음. 그 확인의 알림과 트래픽
  읽기가 실패해도 그렇게 함.
- `defence_state`가 `401`(실행 토큰 폐기)로 답하면 바로 입력을 닫음.
- Agent 난이도의 턴 수(메시지를 합쳐 셈)나 예산을 다 써도 끝남.

### 자식 프로세스의 제한

- 자식은 실행마다 빈 작업 디렉터리와 자기 설정 디렉터리에서 실행됨. `--safe-mode`이고 설정 소스가 없음.
- 비밀을 못 읽는 별도 uid(`bot0`..`bot7`)로 실행됨.
- 도구는 Bash와 Write임. Bash는 `python -m bots.cli`와 `sleep`만 허용함. Write는 작업 디렉터리 최상위의 `.json`만
  허용함(`Edit(/*.json)`).
- 명령줄 설정은 `bashOutputMaxChars` 128000 하나임. 기본값 30,000자를 넘는 응답(WAF 버전 한 건의 `files`는 약 42 KB)은
  파일로 빠지는데, 자식은 파일을 읽는 명령이 모두 막혀 있어 그 파일을 열지 못하기 때문임.
- 따옴표가 든 인자는 명령줄에 쓰지 않음. Write로 `call.json`에 적은 뒤
  `python -m bots.cli <도구> --json-file call.json`으로 넘김.

## range

할당마다 range 하나(Heat stack `cr-slot-N`: VM kali, waf, infra, target과 LAN 4개)를 씁니다. 준비해 둔
range가 없으면 워게임을 누를 때 만듭니다. 네트워크 구성, 주소, 로그 경로는 아래 "구성"에, 이미지 만들기는
`docs/OPENSTACK.md` §3.6에 있습니다. 아래는 역할 이미지의 파일 가운데 플랫폼
동작과 맞물리는 것입니다. `deploy/roles/infra/`의 `suricata.yaml`, `local.rules`는
`deploy/suricata/`를 가리키는 링크이고, infra와 kali의 `cloud-init.cfg`, infra의 `cloud-*.service`, `deploy/image/boot/`의 같은 파일은
`deploy/roles/waf/`를 가리키는 링크입니다. waf의 이 파일을 고치면 다른 이미지도 바뀝니다.

- `deploy/roles/infra/edge.nft`: `pool`, `spent` 집합과, 라우터 주소의 80, 443에 대해 established 허용보다 앞선 `spent`
  drop 규칙과 `pool` 밖 drop 규칙. forward 체인은 wan에서 온 것을 모두 버림(사이트 요청은 edge의 nginx에서 끝남). `slot-boot`가
  테이블을 다시 읽으면 집합이 비어 kali에서 대상에 닿지 않고, 라운드 중이면 `slot-boot`의 `edge-loaded` 알림을 받은 `origins.keep_edge`가, 아니면
  다음 라운드 시작이 다시 채움. infra 이미지에는
  `conntrack`, `tcpdump`(점검의 probes), 오프라인 룰 테스트의 임시 폴더 `/var/lib/cr-ruletest`가 더해짐.
- `deploy/roles/waf/sites.conf`: `$refused` 맵(400, 403) 하나와 모든 요청의 JSON 접근 로그
  `/var/log/nginx/access.json`(`client_ip`, `status`, `refused`, `request_id` 등). 오류 로그는
  `error_log /var/log/nginx/error.log warn;`임. 두 로그는 방어자의 Kibana로만 가고 플랫폼은 읽지 않음.
  - server 블록에서 모든 응답에 `X-Upstream-Status: $upstream_status`(`always`)를 붙여 edge가 사이트의 답과 WAF가 스스로
    한 답을 가르게 함. 방어 쪽 `server.conf`와 같은 단계라 거기에 `add_header`를 써도 함께 붙음.
  - `request_id`는 마커 모양(`^[A-Za-z0-9._:-]{1,128}$`)일 때만 남기고 아니면 비움. 헤더를 부풀리거나 여러 번 넣어 줄이
    수집 경로의 한도(4 MiB, DECISIONS 2026-12-12)를 넘기면 `client_ip`가 사라지기 때문임. `telemetry/elastic.py`도
    Suricata와 ModSecurity 기록의 `X-Request-ID`를 같은 모양일 때만 마커로 읽음. 128자를 넘는 값은 알림의 `marker`
    칸(128자)에 들어가지 않아, 그 할당의 알림을 더 저장하지 못하게 되기 때문임.
  - server 블록은 `listen 80 default_server` 하나뿐임(range 하나에 워게임 하나). CRS가 막은 요청에는 nginx의 403
    페이지로 바로 답함(위 "출발지 IP 소진").
  - `server_name`과 upstream은 `slot-boot`가 `/etc/slot.env`의 `SITE`, `SITE_UPSTREAM`으로
    `/etc/nginx/slot/server_name.conf`, `upstream.conf`에 씀. 이미지에는 자리만 있음(`server_name _`, `127.0.0.1:9`).
    그래서 `Host`가 무엇이든 그 stack의 사이트로 감. w2의 WordPress는 `/etc/slot.env`의 `SITE_NAME`으로 `WP_HOME`을
    정함.
- 사이트 이름: `w<번호>.<사이트 도메인>`. 사이트 도메인은 `cloud.yaml`의 `platform.site_domain`이고 기본값은 없음.
  `bin/cloud up`이 `CR_SITE_DOMAIN`으로 플랫폼에 넘기고 `config.site_name`이 이름을 만듦.
  Kali와 infra의 `/etc/hosts`가 edge의 인터넷 주소 121.134.88.42를 가리킴. 그 주소는 range 안에서만 닿고 공개 DNS에는
  레코드가 없음(DECISIONS 2026-12-25). 주소는 `https://<사이트 이름>/`이고 edge가 TLS를 끝냄.
  - slot cloud-init이 이름을 보냄: kali는 `/etc/hosts`에 적고(`stack_plan.hosts_named`), infra는 `SITES`로, WAF는
    `SITE`로, target은 `SITE_NAME`으로 받음. 케이스의 헤더는 `{site}`로 적고 라운드마다 채움(`actions.on_site`).
  - 방어 파일은 `server.conf` 하나임(DECISIONS 2026-12-07 「Wargames are numbered」). 룰 테스트의 임시
    인스턴스(`probe.conf`)도 server 하나(`server_name _`)가 `server.conf`를 읽음.
  - `log-shipper.conf`가 Tag `nginx-access`로 보내고, infra의 `log-relay.conf`가 collector로 넘기며,
    `deploy/filebeat/filebeat.yml`과 `deploy/elastic/ingest-pipeline.json`이 모듈 `nginx_access`로 받음. 오류 로그는 Tag
    `nginx-error`, 모듈 `nginx_error`임.
- 워게임의 target 이미지: 워게임 문서의 `image`(Glance 이미지 id. 꼭 적음), `port`(`cr/config.py`의 `SITE_PORTS` 80,
  443, 3000, 5000, 8000, 8080, 8443 중 하나, 기본 80), `ids_rules`(초기 IDS 룰 텍스트, 비우면 룰 없이 시작)로
  `sandbox/targets.py`가 통과한 버전이 있는 워게임마다 공용 range `deploy/range/topology.yaml`을 계획함. `cr-waf`의
  upstream은 `site` 장치 주소 10.30.128.59와 그 포트이고, target VM은 그 이미지로 뜸(stack 인자 `image_target`).
  - 포트가 443이나 8443이면 WAF는 target에 HTTPS로 붙고 인증서를 확인하지 않으며, 다른 포트는 HTTP로
    붙음(`/etc/slot.env`의 `SITE_SCHEME`, WAF `slot-boot`가 쓰는 `/etc/nginx/slot/proxy.conf`). 센서가 보는 edge와 WAF
    사이는 target 포트와 상관없이 평문임(DECISIONS 2026-12-11).
  - target의 cloud-init은 `/etc/slot.env`(`WARGAME`, `SITE_ADDRESS`, `SITE_PORT`, `SITE_NAME`)를 쓰고 그 주소와 포트가
    2초 연달아 TCP 연결을 받고(최대 600초 기다림) 시계가 플랫폼과 100 ms 안이면 `/var/lib/cr/ready`를 만듦. 그러지
    못하면 `failed`. target은 infra로 가는 길이 없어 알림을 보내지 않고, WAF가 같은 검사를 upstream에 돌린 뒤 `ready`를
    보냄. 이 검사는 cloud-init의 마지막 단계에서 돌고, 예제 이미지는 `Before=cloud-final.service`인 시작 유닛을
    두므로(`site-ready.service`. 사이트가 답할 때까지 기다리고, w2의 것은 페이지 4개를 엶) DB와 웹 서비스가 답한
    다음에 봄(`docs/WARGAME-GUIDE.md` 1.2).
  - slot을 만들기 전에 이미지가 Glance에 active로 있는지, `min_disk`가 target flavor의 디스크보다 크지 않은지 확인하고
    아니면 막힘 사유로 남김(`tests/seams/test_target_image.py`). w1, w2는 자기 이미지(`w1-board-v9`,
    `w2-20261225-113211`)로 뜸.
  - 학습자 구성도는 `site` 장치를 사이트 이름으로 그리고, 이미지 안의 DB는 그리지 않음.
- 판정 스크립트: 워게임 문서마다 `judge_files`(`reset`, `check` 중 하나 또는 둘)를 적고(없으면 문서 검사가
  거부함), 플랫폼은 target VM의 `/opt/range/reset`, `/opt/range/check`를 root로, 입력 없이, 120초 안에
  (`timeout 120`) 돌려 목표를 판정함. 돌리기 전에 `stat`으로
  파일 주인과 권한을 보고, root 소유가 아니거나 root 말고 누구라도 쓸 수 있으면(권한에 `022` 비트) 돌리지 않음.
  - `reset`은 라운드 시작 때 한 번 돌고 `{"values": {"<id>": "<값>"}}`(값은 비지 않은 문자열)를 찍음. 이 값이 그
    라운드에서 제출한 데이터를 맞춰 보는 정답임(`Round.baseline`의 `values`). 값을 라운드마다 새로 정하는 일도 reset이
    맡으므로 플랫폼은 비밀번호를 만들지 않음. `image.yaml`만 적은 사이트의 reset은 `rotate` 명령으로 새로 정함. w1 reset은 jiwoo, minseo의 seed 비밀번호를 그대로 두고, w1의 정상 요청
    `board-normal-login-jiwoo`, `board-normal-login-minseo`가 그 비밀번호로 로그인함(`wargames/w1/wargame.json`의 `benign_requests`).
  - `check`는 라운드 시작 때, 라운드 동안에는(목표에 `check`가 있는 라운드만) 공격 요청이나 케이스를 보낸 뒤, 공격 요청이 edge를 지난 뒤(`request-done`
    알림을 1초 모아서), 도구 실행이 끝난 뒤(`run-exited` 알림), 그리고 끝난 뒤 마지막 읽기에서 돌고 `{"lost": [{"objective": "<check 이름>", "at": "<시간대가
    붙은 ISO 8601 시각>", "evidence": "<근거 글>"}]}`를 찍음. 시작 때 이미 찍힌 이름은 그 라운드에서 잃지 않음
    (`Round.baseline`의 `fallen`). `at`은 라운드 시작과 지금(끝났으면 끝 시각) 사이로 당겨 넣고, 제한 시간보다
    100 ms 넘게 늦은 변경만 버림. 잃은 목표는 그 시각에 걸친 행동에 귀속하고(`losses.lose_in_window`), `evidence`는
    `ObjectiveLoss.evidence`에 4000자까지 저장함(migration `scoring/0007`). 아직 화면에는 보이지 않음.
  - 목표마다 워게임 문서의 `objectives`에 `judge`를 하나 적음: `values_any`(`min_matched`, 기본 1. 맞은 값이 그 수 이상),
    `values_account`(`account`. 그 id의 값이 맞음. reset이 그 id를 찍지 않으면 정답 데이터를 읽지 못한 것으로 봄),
    `values_all`(`coverage`, 기본 1.0. 찍힌 값 가운데 맞은 비율), `check`(`check`. check가 찍는 이름). 앞의 셋은
    `judge_files`에 `reset`이, `check`는 `check`가 있어야 함. 다른 판정의 칸(예: `check` 목표의 `min_matched`)을 적으면
    문서 검사가 거부하고, 제출한 데이터를 맞춰 볼 때도 `judge`가 정한 규칙만 씀(`loot.JUDGED_BY`). 그래서 `check` 목표는
    제출한 데이터로 잃지 않고, `values_account` 목표는 그 id가 맞을 때만 잃음.
  - JSON이 아니거나 위 형식에 맞지 않는 출력, 0이 아닌 종료 코드, 120초 초과, 어떤 목표도 적지 않은 이름, 시간대 없는
    시각은 정답 데이터를 읽지 못한 것(`ground_truth_unavailable`)으로 남기고 출력 끝 500자를 붙이며, 어떤 목표도
    잃지 않음. 대상에 닿지 못하면(주소를 못 찾음, ssh 시간 초과, 명령이 끝났다는 보고가 없음, stack이 바뀜) range 쪽
    오류(`range_unavailable`, `range_drifted`)로 남김. w1은 `judge_files: [reset]`, w2는 `judge_files: [reset, check]`로
    판정함(`tests/scoring/test_judge_files.py`).
- `deploy/roles/waf/probe.conf`, `probe-upstream.py`: CRS 임시 인스턴스의 설정 틀과 loopback 스텁.
  `/usr/local/share/cr/`에 설치되고 임시 prefix는 `/var/lib/cr-crstest` 아래임.
- `deploy/roles/waf/analyst.sh`: 방어 쪽 계정 `analyst`. nginx와 CRS 설정과 로그(`adm` 그룹)를 읽고, 방어 파일
  5개(analyst:analyst 0664)만 쓸 수 있으며(그 디렉터리 3개는 root:analyst 1775라 `sed -i`도 됨. sticky 비트라 root 소유
  CRS 파일은 지우거나 바꿀 수 없고, CRS 룰은 굽기 때 이름으로 불러와(`install.sh`의 `rules_included_by_name`) 새로 만든
  `.conf`는 어디서도 불러오지 않음), `sudo nginx -t`, `nginx -T`, `nginx -s reload`, `systemctl reload nginx`만 root로
  돌림.
  - `nginx`는 sudo의 `secure_path`에서 먼저 찾는 래퍼 `/usr/local/sbin/nginx`이고(`deploy/roles/waf/nginx`),
    `-s reload`, `-t`, `-T`일 때 방어 파일을 링크를 따라가지 않고(`dd iflag=nofollow`) `/var/lib/cr-reloaded/waf`에
    복사해 root 전용 파일로 원래 경로에 바꿔 깔고(링크면 거부), 측정용 설정 검사와, `limit_req`가 있으면 플랫폼의 하한
    검사(위 WAF reload 항목)를 거친 뒤 `nginx -t`와 reload를 거쳐 master의 새 worker가 뜨면 자기가 깐 파일만
    analyst:analyst 0664로 돌려줌. 플랫폼의 읽기와 쓰기(`sandbox/crs.py`)도 링크를 따라가지 않음.
    `systemctl reload nginx`도 drop-in(`nginx-reload.conf`)으로 같은 래퍼를 부름.
  - 측정용 설정(`log_format`, `access_log`, rsyslog, 로그 전송)은 읽기 전용이고, ssh 포워딩이 막혀 있으며 네트워크는
    loopback만 닿음.
- `deploy/roles/infra/analyst.sh`: 센서 쪽 계정 `analyst`. `local.rules`만 ACL(`u:analyst:rw`)로 쓸 수 있음. 센서
  컨테이너가 시작할 때 룰 폴더 소유자를 자기 사용자로 바꾸는데(`chown -R`), ACL은 그대로 남기 때문임.
  - root 명령은 `/usr/local/bin/suricata -T`와 `-r <pcap>`(센서 이미지로 돌리는 래퍼), `/usr/local/sbin/tcpdump`
    (라우터의 `dmz` NIC에서 자기 홈으로만 쓰는 래퍼), `/usr/local/bin/suricatasc -c reload-rules`뿐임. 이 래퍼는 reload
    전에 룰 파일을 `/var/lib/cr-reloaded/ids`에 복사하고, `config: logging` 룰이 있으면 불러오지 않고 멈추고, 아니면
    원래 경로에 root 전용으로 깔고, reload가 끝나면 ACL을 돌려줌(`/var/lib/cr-reloaded`는 두 박스 모두 root 0700).
  - `suricata.yaml`, 룰 폴더, eve 로그, rsyslog는 읽기 전용이고, `/usr/local/share/slot`(edge.nft, 로그 중계)과
    `/var/lib/cr-ruletest`는 root 0700, 가상 사용자 홈과 프로그램 폴더는 `cr-users` 0750임.
  - nft 규칙(`/etc/nftables.conf`)은 WAF보다 좁아서 `lo`로 나가는 패킷도 목적지가 `127.0.0.0/8`, `::1`일 때만
    통과시킴(로그 중계가 자기 주소의 514번에 있기 때문). 이 파일에는 그 테이블만 있어 `nftables.service`를 켜도
    `slot-boot`가 읽는 edge 테이블은 그대로임.
- `deploy/roles/infra/`: 가상 사용자 계정 `cr-users`, `/usr/local/lib/cr-users/locustfile.py`, 켜지 않은 유닛
  `cr-customers.service`(플랫폼이 라운드 시작 때 켜고 끝날 때 끔). `slot-boot`가 가상 사용자 주소를 dummy 링크 `customers`에
  /32로 붙이고 사이트 이름을 라우터 주소(`ROUTER`)로 `/etc/hosts`에 적음. 가상 사용자도 edge의 HTTPS로 들어가고 시스템 CA
  저장소로 인증서를 검증함. 그 저장소에는 플랫폼이 사이트 인증서를 서명한 CA가 들어 있음.
  - 정상 트래픽은 오픈소스 부하 테스트 도구 Locust(https://locust.io, MIT)가 웹 화면 없이(`--headless`) 보냄. 동시에 보내는
    수, HTTP 요청과 쿠키, 통계는 Locust가 맡음. `locustfile.py`는 플랫폼이 쓴 `plan.json`에서 다음 요청을 꺼내
    그 가상 사용자의 주소와 헤더로 보내고, 요청마다 `records.jsonl`에 한 줄을 적음.
  - 요청 간격은 모든 Locust user가 함께 쓰는 `wait_time` 하나로 정함. 사이트에 보내는 요청은 앞 요청과 `1 / 초당 요청 수`초
    떨어지며, 같은 가상 사용자의 차례를 기다리던 요청도 이 간격을 지킴.
  - Locust의 user 수는 `2 + 초당 요청 수 × 2`(최대 64)이고 이들이 계획의 가상 사용자를 번갈아 맡음. 그래서 사이트가 멈춰도
    응답을 기다리는 요청이 `limit_req` 하한의 burst(`domain.traffic.customer_workers`)를 넘지 않음.
  - 유닛의 `REQUESTS_CA_BUNDLE=/etc/ssl/certs`가 시스템 CA 저장소를 쓰게 함. 파일이 아니라 폴더를 적어서, 라운드 중에
    플랫폼이 새 CA를 넣으면 다음 요청부터 그 CA로 검증함.
  - 이미지를 구울 때 `/usr/local/lib/locust`의 가상 환경에 `locust.txt`의 버전과 해시로 설치함. 이 파일은 `uv.lock`에서 뽑음:
    `uv export --frozen --only-group infra --no-emit-project --no-annotate -o deploy/roles/infra/locust.txt`.
- `deploy/roles/infra/edge.conf`, `edge-certificate`: edge의 nginx. 라우터의 internet 주소 443에서 TLS를 끝내고 WAF의
  dmz 주소 80으로 평문 HTTP를 넘김(`X-Forwarded-For`에 클라이언트를 덧붙이고 `X-Forwarded-Proto: https`). 80은 https로
  301.
  - WAF에 넘기지 않고 스스로 답한 요청(잘못된 요청 줄의 400, 긴 URI의 414, 80의 301)만 WAF 접근 로그 형식으로
    `/var/log/nginx/edge-access.json`에 남김(Kibana).
  - 판정이 읽는 요청 기록은 따로 `/var/log/nginx/edge-record.json`에 모든 요청을 남김: 연결 주소(`client_ip`, 공격
    출발지나 가상 사용자 주소), 요청 줄, edge가 보낸 상태, WAF가 준 상태(`waf_status`, edge가 스스로 답했으면 빈 값), WAF가
    붙인 `X-Upstream-Status`(`site_status`, WAF가 스스로 답했으면 빈 값), 마커. edge는 그 헤더를 클라이언트에 넘기지
    않음(`proxy_hide_header`). infra가 `edge-<slot> edge-record`로 넘기고 filebeat가 `event.module: edge_record`로
    `logs-edge-<slot>`에 넣음.
  - `refused`는 400이나 403이면서 `site_status`가 그 상태가 아닌 것(WAF나 edge가 스스로 답한 것, 응답 단계의 ModSecurity
    차단 포함)임. `refused`가 참인 줄은 알림을 읽을 때 `nginx` 알림이 되고(`elastic._normalize_access`), 방어 API
    `traffic`(`edge_log.traffic`)이 출발지마다 그 수를 셈. 429나 503이면서 `site_status`가 빈 줄(`limit_req`)은
    `refused`가 아니지만, 알림을 읽을 때 `nginx` 알림이 되어 결과의 출발지별 표에
    들어감(`elastic.refused_by_nginx_alone`).
  - 404는 막은 요청으로 세지 않음: 방어 파일이 자기 `add_header`를 적은 `location`에는 `X-Upstream-Status`가 붙지 않아,
    사이트가 준 404와 WAF의 `return 404`를 edge 기록으로 가를 수 없음.
  - 443의 요청마다 `request-done` 알림 줄을 syslog로 보냄. `slot-boot`가 `/etc/nginx/edge-customers.conf`에 적는 가상 사용자
    주소의 요청은 보내지 않음.
  - 인증서와 키는 `/etc/nginx/edge-tls`(root 0700, 키 0600)에 있고, 부팅 때는 7일짜리 자체 서명 임시 인증서를 씀.
    `edge-certificate`가 표준 입력으로 체인과 키를 받아 키가 맞는지, `nginx -t`가 통과하는지 확인한 뒤 바꾸고 지문을
    출력함(DECISIONS 2026-12-11). 플랫폼은 range를 설정할 때 kali와 infra에 CA를 먼저 넣고 인증서를 넘기므로, 임시
    인증서로는 라운드가 시작되지 않음.
- `apps/board/`: `set_passwords` 명령. w1의 판정 스크립트 `reset`이 라운드 시작 때 가상 사용자 seed 비밀번호를 다시 넣을 때
  씀(`wargames/w1/image/range/reset`).

### 구성

플랫폼 VM 1대가 API, 채점, 로그 수집을 맡습니다. range 하나는 OpenStack Heat stack 하나(`cr-slot-<n>`, VM 4대)입니다.
준비해 둔 range가 없으면 학습자가 워게임을 열 때 만듭니다. `<n>`은 stack을 다시 만들어도 다시 쓰는 번호이고, 이 번호를
slot이라고 부릅니다. slot은 워게임에 묶이지 않습니다. stack에서 도는 워게임은 stack의 `cr.wargame` 태그에 적혀 있습니다.

```mermaid
flowchart TB
  user(["브라우저, Agent의 ssh"]) -->|"8000, 2222"| fip["floating IP<br/>provider 네트워크"]
  subgraph os["OpenStack 프로젝트 fsl-range"]
    fip --- pnet["플랫폼 VM의 네트워크 10.20.0.0/24<br/>README의 dba"]
    pnet --- pvm
    subgraph pvm["플랫폼 VM(README의 dba)"]
      platform["platform: API, 채점, ssh 점프, slot stack 만들기와 지우기 타이머"]
      elk["Elasticsearch, Kibana"]
      collector["collector"]
    end
    pvm --- mgmt["cr-mgmt 네트워크 10.31.0.0/24<br/>range VM마다 제어 포트 1개"]
    mgmt --- stack
    subgraph stack["range마다 Heat stack cr-slot-N: VM 4대, 모든 stack이 같은 주소"]
      kali["VM kali<br/>출발지 주소 30개, auditd"] --- inet["internet 121.134.88.40/29"]
      inet --- edge["VM infra: 라우터, TLS를 끝내는 nginx<br/>wan .42"]
      edge --- dmz["dmz 10.30.0.0/24"]
      edge --- ids["VM infra: Suricata, dmz NIC"]
      dmz --- waf["VM waf .247"]
      waf --- web["web 10.30.128.0/24"]
      web --- target["VM target .59"]
      target --- db["DB 컨테이너<br/>Docker 내부망"]
      waf --- smgmt["mgmt 172.29.0.0/24"]
      smgmt --- logsrv["VM infra: log-server .10"]
    end
    logsrv -->|"5140/tcp"| collector
    logsrv -->|"알림 5141/tcp"| platform
  end
```

#### range VM 4대

| VM | 맡는 일 |
|---|---|
| kali | 공격 박스이자 인터넷 역할. 30개국의 /24 대역마다 출발지 주소를 하나씩, 모두 30개 씀. 실제 인터넷에도 연결되어 `apt`나 `git`으로 도구를 받음 |
| infra | 라우터(nftables, 공인 IP 121.134.88.42), 사이트의 TLS를 끝내는 nginx, Suricata 센서(라우터의 `dmz` NIC), log-server, 정상 트래픽을 보내는 Locust |
| waf | nginx와 ModSecurity, CRS. 모든 공격이 여기를 지남 |
| target | 워게임의 앱. w1은 Docker 컨테이너 `board`, `board-db`이고 DB는 VM 안 Docker 내부망에만 있음. w2는 VM에 설치한 nginx, PHP-FPM, MariaDB이고 DB는 VM 안에서만 받음 |

- 사이트는 HTTPS로만 받음. 라우터의 nginx(edge)가 443에서 TLS를 끝내고 WAF로 평문 HTTP를 넘기며, 80은 https로 301을 돌려줌.
  포트포워딩은 없음. `w<번호>.<사이트 도메인>`은 Kali와 infra(가상 사용자)의 `/etc/hosts`에서 공인 IP
  121.134.88.42로 풀림(DECISIONS 2026-12-07). 인증서는 플랫폼이 직접 만든 CA로 서명함(DECISIONS 2026-12-27).
  WAF의 server는 하나이므로 어느 `Host`든 그 stack의 사이트로 감.
- 센서는 라우터의 `dmz` NIC에서 edge와 WAF 사이의 평문 HTTP를 봄. WAF가 막은 요청도 센서에 닿음.
  센서가 보는 출발지는 edge(10.30.0.1)이므로, 알림의 출발지는 edge가 보낸 같은 요청의 `X-Forwarded-For`로 정함.
  다른 주소가 보낸 `X-Forwarded-For`는 읽지 않음. WAF도 edge 주소에서 온 `X-Forwarded-For`만 믿음(`set_real_ip_from`).
- stack마다 LAN 4개(internet, dmz, web, mgmt)를 따로 만들고 Neutron 라우터는 두지 않음.
  그래서 모든 stack이 같은 주소를 씀.
- 격리는 Neutron 보안 그룹과 port security가 맡음. Kali나 WAF의 root로도 바꿀 수 없음.
- kali, waf, infra는 `deploy/roles/<역할>/install.sh`로 미리 구운 역할 이미지로, target은 워게임 문서의 `image`로
  부팅하고, 부팅할 때 인터넷에서 받는 파일은 없음. 인터넷은 kali만 `cr-outside` 라우터로 연결됨(`docs/OPENSTACK.md` §2.6).

#### 연결

| 연결 | 경로 |
|---|---|
| 브라우저 → 콘솔 | floating IP의 8000 |
| Agent와 acceptance의 ssh → Kali | floating IP의 2222(플랫폼 컨테이너의 sshd, 내부망에서만 닿음) → `cr-mgmt`의 Kali 22번. 공격 플레이어만 |
| Agent와 acceptance의 ssh → WAF | 같은 2222 → WAF 22번, `analyst` 계정. 방어 플레이어만 |
| Agent와 acceptance의 ssh → 센서 | 같은 2222 → infra 22번, `analyst` 계정. 방어 플레이어만 |
| 플랫폼 → range VM | `cr-mgmt`의 제어 포트로 ssh. 관리 계정 `ubuntu`(비밀번호 없는 sudo). 판정 스크립트는 target VM에서 root로 돌림 |
| WAF → log-server | stack의 `mgmt`로 syslog 514/tcp |
| Kali → log-server | `internet`으로 121.134.88.42의 syslog 514/tcp. Kali 자기 주소에서 온 로그만 받음. 학습자 명령의 auditd 기록과 30초마다 생존 신호 |
| log-server → collector | `cr-mgmt`로 syslog 5140/tcp(센서 알림, WAF audit log, nginx 접근 로그와 오류 로그, Kali 명령 기록). 명령 기록은 `commands-<slot>` 인덱스로, edge 요청 기록은 `logs-edge-<slot>` 인덱스로 가서 방어 쪽 Kibana(`logs-<slot>-*`)에 보이지 않음 |
| log-server → 플랫폼 | `cr-mgmt`로 박스 알림 5141/tcp(`cr_notice`). kali, waf는 위의 514/tcp로 infra에 보내고, infra가 받은 입력에 따라 `kali-<slot>`, `waf-<slot>`, `infra-<slot>`을 붙여 넘김. 알림은 slot과 종류만 말하고, 플랫폼(`sandbox/notices.py`가 줄을 읽고 `training/round/notices.py`가 처리)은 상태를 직접 다시 읽음 |

#### 플랫폼 VM의 서비스(`compose.yaml`)

| 서비스(컨테이너) | 하는 일 |
|---|---|
| `platform`(`cr-platform`) | 콘솔, API, 채점, SSH 점프, 박스 알림 받기(5141/tcp), 모든 타이머(라운드 종료, 판정, 할당 만료, slot 만들기와 지우기) |
| `bots`(`cr-bots`) | 대기 중인 Agent 실행을 REST API로 가져가 실행마다 Claude Code를 하나 띄움 |
| `postgres`(`cr-postgres`) | DB |
| `elasticsearch`, `kibana`, `collector` | 로그 저장, 방어 쪽 Kibana, syslog 수집 |

- 라운드를 끝내는 일, 판정, 할당 만료, slot 만들기와 지우기는 `platform` 안의 타이머와 그 일을 아는 요청, 박스 알림이 함.
  흐름은 위 "라운드 흐름"에 있음.
- 라운드 시간은 방어 초기 설정과 baseline 읽기, 출발지 채우기까지 시작 준비가 끝난 때부터 셈.

#### pool과 할당

1. 동시에 서는 stack은 `compute.max_ranges`개까지(0이면 Nova limits에서 플랫폼과 다른 서버를 뺀 instance 수 ÷ 4).
   누르기 전에 켜 둘 수는 워게임 행의 `ready_ranges`(워게임별, 기본 1). 관리자가 관리자 화면(`/staff`)에서
   (`PUT /api/staff/wargames/<id>/ready-ranges/`, `staff_wargame_ready_ranges`) 바꾸면 바로 채우기를 돌림: 올리면
   만들고, 내리면 아무도 잡은 적 없는 준비된 stack부터 지움. 관리자가 올릴 때는 점검을 통과한 워게임마다 켜 둘
   수를 모두 합쳐 slot 수 빼기 1까지(`400 ready_ranges_over_slots`), 그래야 하나를 받았을 때 보충할 자리가 남음.
   새 워게임의 켜 둘 수도 첫 버전이 점검을 통과할 때 이 한도를 봄: 다른 워게임이 남긴 자리보다 크면 그 자리 수로 줄이므로 기본값 1은 자리가 있으면 1로 남고 없으면 0이 됨. 이 확인은 잠금을 잡지 않아서 두 워게임이 같은 순간 첫 점검을 통과하면 둘 다 제 수를 지킬 수 있음. `GET /api/staff/range/places/`(`staff_range_places`)가
   stack이 선 slot 수, 전체 slot 수, 대기 range의 수와 그 vCPU, RAM(역할 flavor의 합)을 답하고 `bin/cloud up`이 읽음. 화면에는 나오지 않음. 점검을 통과한 버전이 없는 워게임은 켜 두지 않음.
   - pool 채우기(`allocation.fill_pool`)는 한 번에 하나만 돌고(`filling` 잠금), 뒤에서 도는 채우기는 겹치면 한 번 더
     돌림(`deadlines.fill_soon`). 채우기를 부르는 때는 다음과 같음: 학습자가 range를 받은 직후(응답 뒤), 할당을 닫은 뒤,
     수를 바꾼 때, 워게임 버전의 점검이 통과한 때(가져온 버전도 점검을 통과해야 pool에 들어감), 워게임을 지운 때, stack 만들기나 지우기가 끝난 때, 플랫폼이 뜰 때, 10분마다.
     채우기는 켜 둘 수가 0이거나 지워진 워게임의 range를 만들던 빌드도 지움.
   - pool을 비우면(`DELETE /api/staff/range/pool/`: range 화면의 모두 삭제, `bin/cloud down`) 채우기 잠금 안에서
     slot-build 디렉터리(`CR_SLOT_BUILD_DIR`)에 `pool-emptied` 파일을 남김. 이 파일이 있는 동안에는 채우기, 반납 뒤
     다시 만들기, 누르기의 번호 고르기가 모두 켜 둘 수를 0으로 보므로 pool에 range를 만들지 않음. 채우기
     (`POST /api/staff/range/pool/`: range 화면의 다시 만들기, `bin/cloud up`)나 켜 둘 수 변경이 이 파일을 지움. 플랫폼을 다시 띄워도 남음.
   - 채우기는 준비된 stack 가운데 낡은 것(digest가 다름), 망가진 것(Heat `*_FAILED`, Nova `SHUTOFF`나 `ERROR`), UTC+9
     기준 전날 만든 것을 지운 뒤 다시 만듦. SSH가 답하지 않는 것(`SETTING_UP`)은 망가진 것으로 보지 않음. 만들다
     실패한 slot에 남은 stack도 지운 뒤 다시 만듦.
2. 학습자가 range를 열면(`POST /api/allocations/`) 다음 순서로 stack을 정함.
   - 먼저 그 워게임의 준비된 stack을 받음. 워게임의 새 버전이 통과했거나 템플릿, 이미지, flavor가 바뀌어 지금 계획과
     digest가 다른 stack(stale)은 주지 않고 지운 뒤 다시 만들며, pool 수에도 세지 않음. 망가진 stack과 UTC+9 기준 전날
     만든 stack도 같음.
   - 다음으로, 준비된 stack이 없으면 stack도 할당도 없고 지우는 중도 아닌 가장 낮은 번호에 그 요청 안에서 stack을 만들기
     시작하고, 할당은 `ready: false`로 열림.
   - 그런 번호가 없거나, 서 있는 stack(만드는 중, 지우는 중, 한도보다 높은 번호에 남은 것 포함)이 이미 1번의
     한도만큼이거나, Nova limits에 VM 4대 자리가 없으면 새로 만들지 않고, 만들다 실패한 번호나 대기 range가 0개인
     워게임의 할당 없는 stack을 지운 뒤 그 번호에 만듦. pool을 채울 때도 같은 수를 넘겨 만들지 않음.
   - 그런 번호도 없으면 다른 워게임의 준비된 stack을 지우고 그 번호에 누른 워게임의 stack을 만듦(user-orders #259).
     지우기 전에 할당이 그 번호를 잡으므로 그사이 채우기가 그 번호에 다른 stack을 만들지 않음. 관리자의 점검과 작성용
     range도 같지만 자기 워게임의 대기 range를 먼저 씀.
   - 지운 워게임의 stack은 빈 번호가 생기면 채우기가 다시 만듦. 반납한 range의 워게임도 대기 range가 모자라면 반납한
     번호는 그 워게임이 먼저 받음.
   - 모든 번호를 할당이 잡고 있거나 반납하는 중이거나 만들거나 지우는 중일 때, 그리고 빈 번호가 남아 있어도 한도를
     넘거나 Nova limits에 VM 4대 자리가 없는데 지울 stack이 없을 때는 바로 `503 range_quota_full`. 할당이 잡지 않은
     번호가 반납, 삭제, 생성 중이면 대신 `503 range_not_free_yet`과 `retry_after`를 받고, 메인 화면과 관리자 화면의
     버튼(직접 해보기, range 열기, 테스트, 점검)은 5분까지 다시 요청함.
   - 학습자는 라운드가 있든 없든 열린 할당을 하나만 잡음(DECISIONS 2026-12-03). 같은 워게임을 다시 열면 `200`과 잡고 있는 할당을, 다른 워게임은 반납할 때까지 `409 range_held`를 받음. 관리자는 제한이 없음.
3. 할당 하나에서 라운드를 여러 번 열 수 있음.
   - 판정 스크립트가 check뿐인 워게임은 목표를 하나라도 잃은 할당에서 새 라운드를 시작하지 않음(`409 objective_fallen`). w1과 w2는 reset이 라운드마다 데이터를 되돌리므로 이 제한이 없음.
4. 할당을 닫거나 하트비트 없이 만료되면(준비 전에는 5분, 준비 뒤에는 30분) 그 stack을 뒤에서 지움. 보충은 학습자가
   range를 받을 때 이미 시작했으므로, 닫을 때 다시 만드는 것은 그때도 모자란 워게임뿐이고, 이 셈은 pool 채우기와 같은
   잠금 안에서 함.
   만들다 실패하면 할당을 `closed_reason: range_build_failed`로 닫고 stack을 지움.

## DB

플랫폼 DB는 PostgreSQL 18.4입니다(compose 서비스 `postgres`, 컨테이너 `cr-postgres`, 볼륨 `cr_storedata`).
SQLite 대신 쓰는 이유는 `docs/DECISIONS.md` 2026-11-25에 있습니다.

- `platform`이 `CR_DB_HOST=postgres`로 붙고, 비밀번호는 compose secret `store_password`에서 읽음.
  `cr-postgres`는 내부 네트워크 `store`에만 있고 포트를 열지 않음.
- 원격 장비에 ssh로 닿는 동안에는 DB 쓰기 트랜잭션을 열어 두지 않음. `apply_waf`, `apply_ids`와 라이브
  룰 기록은 WAF와 센서에 먼저 쓰고, 그 결과를 짧은 트랜잭션에서 버전 확인과 함께 기록함. 같은 라운드와 엔진의
  적용은 프로세스 안의 잠금(`training/defence/rules.py`의 `engine_held`)으로 차례를 지킴.
- 백업은 `bin/backup`(`pg_dump -Fc`, `backups/store-<UTC+9 시각>.pgdump`), 복원은 `bin/backup --restore`임.
  플랫폼 VM의 `cr-backup.timer`가 매일 04:00(UTC+9) VM 안에서 `bin/backup --into /var/backups/cr --keep 14`를 돌림.
  `bin/cloud up`은 DB에 라운드 기록이 없고 `backups/`에 백업이 있으면, 플랫폼을 띄우기 전에 가장 새 백업을 복원함.
  DB를 마지막에 넣으므로 중간에 끊긴 복원은 다음 `up`이 처음부터 다시 함(`docs/OPENSTACK.md` §5.3). 백업은 첫 마이그레이션이
  만드는 계정 말고 다른 계정이 있거나, 할당, 라운드, 문제처럼 `bin/backup`이 세는 표에 행이 있을 때만 남김(`worth_keeping`). 워게임만 있는 DB는
  백업을 남기지 않음.
- 단위 테스트는 SQLite에서 실행됨(`CR_DB_HOST`가 비면 `cr/settings.py`가 SQLite를 고름). 테스트 DB는 마이그레이션 없이 모델에서
  만듦(`platform/pytest.ini`의 `--no-migrations`). 마이그레이션은 `test_store_postgres.py`, `test_migrations_complete.py`,
  `users/test_first_account.py`가 시험함.

### 시각

| 어디 | 시간대 |
|---|---|
| DB, API | UTC ISO 시각 |
| 콘솔 | 브라우저 시간대와 상관없이 UTC+9(`front/src/format.ts`) |
| Kibana | UTC+9(`sandbox/kibana.py`의 `dateFormat:tz`) |
| 백업 파일 이름, `bin/cloud` 출력, `cr-platform`과 `cr-bots` 로그 | UTC+9(`cr/logtime.py`, `bots/launcher.py`의 `log`). 예전 UTC 이름의 백업(`...Z.pgdump`)도 읽음 |
| 터미널 출력 | 도구가 찍는 그대로 |
| range VM의 nginx와 Suricata 로그 | 바꾸지 않음. 수집기가 그 형식을 읽기 때문 |

## 워게임 추가

빈 프로젝트에서 학습자가 문제를 풀게 되기까지의 순서는 [WARGAME-GUIDE.md](WARGAME-GUIDE.md)에 있습니다. 가이드는 예제
쇼핑몰(`wargames/example-shop`)로 문제 하나를 만들어 본 뒤 이미지, 워게임 화면, 점검, 문제의 설정을 차례로 설명합니다. 아래는 그 화면이 부르는 API와 문서
형식이고, 화면 없이 워게임을 넣을 때 씁니다.

예제 앱(`apps/<앱>/`)의 컨테이너 이미지는 `.github/workflows/images.yml`이 GHCR에 올리고, target 이미지를 구울 때만
받습니다. 플랫폼 VM은 받지 않습니다(`bin/cloud`의 `PUBLISHED`는 `platform`, `bots`).

1. 워게임 문서를 내보내기 형식으로 씀: `{"wargame": {"name", "lead", "about"}, "document": {…}}`. 예는
   `wargames/w1/wargame.json`이고 검사는 `domain/wargames.py`임. 문서에는 `image`(`bin/bake`가 찍은 Glance 이미지 id), `port`, 판정 스크립트 `judge_files`, 초기 IDS 룰 `ids_rules`(비우면 룰 없이 시작), 목표 `objectives`(목표마다 `key`,
   `name`, `judge`), 정상 요청 `benign_requests`, 공격 요청 `attack_requests`(목표 key를 `objectives`에,
   알림에 들어갈 글을 `expect`에), Sandbox 라운드의 미션 `missions`(`check`는 `request /경로`, `command 프로그램`,
   `loot`)를 적음. 정상 요청에는 예상 응답 코드 `expected_status`와 예상 응답 문자열 `expected_text`를 적을 수
   있고, 적지 않으면 400 미만이면 통과임. 정상 요청을 적지 않으면 점검이 사이트의 링크를 따라가 채움. 그렇게 채운 요청이 기록할 때 다르게 답하면 문서에서 빼고, 하나도 남지 않으면 점검이 실패하고 다음 점검이 다시 모음. 헤더가 사이트를 가리키면
   `{site}`로 씀. 사이트 이름은 id로 계산하므로 적지 않음.
2. 관리자 계정으로 `POST /api/staff/wargames/import/`(`staff_wargame_import`)나 `POST /api/staff/wargames/`에 그
   문서를 보냄. 다음 번호를 받고 `unchecked` 버전으로 저장되어 아직 어디에도 나오지 않음. 관리자 화면
   워게임(`/staff`)의 추가는 이름과 `image`만 받아 판정 스크립트 `reset`과 목표 하나(key `any-value`, 판정 `values_any`)를 넣은 문서를 보내고, 고급 설정은 같은 문서를 탭과 칸으로 나눠 쓰고 5, 6의 요청 테스트와 점검도 그 화면에서 함(가이드 2, 3). 플랫폼과 화면은 목표가 `any-value` 하나뿐이고 공격 요청이 없는 문서를 추가로 만든 워게임으로 봄(`domain/wargames.py`의 `made_by_the_form`).
3. 점검은 공격 요청마다 그 요청의 `expect`를 담은 IDS나 WAF 알림이 있으면 통과함(`training/defence/rules.check_alerts`).
   새 워게임은 IDS 룰 없이 시작하므로, WAF 알림에 `expect`가 없는 요청은 `ids_rules`에 signature를 쓰고 `msg`에 그
   요청의 `expect`를 넣음.
4. 누르기 전에 range를 준비해 두려면 관리자 화면(`/staff`)의 "대기 range"에 개수를 적음. 역할 이미지(kali, waf, infra)와
   DNS는 바꾸지 않음.
5. 점검 전에 요청을 하나씩 보내 볼 수 있음: `POST /api/staff/wargames/w<번호>/range/`(`staff_wargame_range`)가 최신
   버전으로 작성용 range를 띄우고(이미 있으면 `409`와 그 range), `GET`이 상태(`building`, `ready`, `closed`)를
   읽음(만드는 동안에는 이 읽기가 range의 반납을 미룸).
   - `POST .../range/try/`(`staff_wargame_try`)에 `{"kind": "benign"|"attack", "entry": {요청 하나}}`를 보내면 정상
     요청은 가상 사용자 박스에서, 공격 요청은 kali에서 WAF를 거쳐 나가고 응답 코드, 본문 앞부분, 그 요청이 울린 IDS와 WAF
     알림(엔진, 룰, signature마다 한 줄과 건수 `count`), 공격이면 판정 스크립트가 잃었다고 한 목표를 돌려줌. 한 range에서는
     한 번에 하나만 보내고, 보내는 중에 또 보내면 `409 try_running`. 요청 테스트는 저장된 최신 버전의 목표로 판정함.
   - 최신 버전이 이미지, 포트, 초기 IDS 룰을 바꿨으면 range 상태의 `outdated`가 `true`이고 요청 테스트는
     `409 range_outdated`이므로 닫고 다시 띄움(화면에서는 테스트를 누르면 닫고 다시 띄우기까지 함).
   - `DELETE`로 닫고, 다시 띄우기(`POST`)도 요청 테스트도 없이 15분이 지나면 닫힘. 요청 테스트가 도는 동안에는 반납하지
     않고(`allocation.keeping_open`), 요청 테스트의 시작과 끝에 반납 시각을 15분 뒤로 늘림.
6. `POST /api/staff/wargames/w<번호>/check/`(`staff_wargame_check`)로 점검하고 `GET`으로 줄을 읽음. 모든 줄이
   통과하면(목표마다 그 목표를 지정한 공격 요청이 있어야 함. 공격 요청이 하나도 없는 문서는 공격을 시도하지 않고 `not_tried`를 적음) 그 버전을 쓰는 문제를 공개할 수 있고, 문제를 하나라도 공개하면 그 워게임이 학습자 목록에 나오며, 룰 테스트용 probes가 `/data/probes/w<번호>/v<버전>/`에 남음.
7. 지우기: `DELETE /api/staff/wargames/w<번호>/`(`staff_wargame_delete`)는 range가 열려 있거나 그 문제의 라운드가 끝나지
   않았으면 `409 in_use`. 지우면 그 워게임의 문제도 함께 지우고, 지난 라운드의 기록은 문제
   제목(`RoundRecord.kept_title`)과 함께 남음. 이 워게임의 대기 range를 만들던 중이면 그 빌드를 바로 지워 slot을 비움.
   - 라운드 기록과 라운드용 할당에 한 번도 쓰이지 않았으면 행을 없애 번호를 돌려주고, 쓰였으면 행과 번호를 남김.
   - 관리자 계정과 Agent만 라운드를 한 워게임은 플랫폼 VM에서 `manage.py remove_scratch_wargame w<번호>`가 라운드와
     기록까지 모두 지우고 번호를 돌려줌(`training/content/scratch.py`, 가이드 4.4, DECISIONS 2026-12-10).

## 보안

실습 전용 환경입니다. 위협 모델은 [THREAT-MODEL.md](THREAT-MODEL.md)에 있습니다.

### 처음 계정

- 빈 DB에 마이그레이션을 돌리면 관리자 계정 `admin` / `123456`이 생김. 비밀번호를 바꾸라고 요구하지 않음.
- `bots/signin.py`와 acceptance는 `CR_ADMIN_USER` / `CR_ADMIN_PASSWORD`(기본 `admin` / `123456`)로 로그인함.

### API와 플레이어

| 표면 | 보호 |
|---|---|
| `/api/`(사람) | Django 로그인. 로그인하지 않으면 로그인과 가입 API, 메인 화면의 문제 목록과 워게임 목록만 답함. 세션 쿠키는 HttpOnly, SameSite=Lax. 쓰기 요청은 CSRF 토큰 필요. CORS 헤더 없음 |
| `/api/`(Agent) | `Authorization: Bearer <플레이어 토큰>`. 토큰은 라운드를 만들 때 한 번만 보여 주고 해시로만 저장. 자기 쪽 경로와 라운드 읽기만 닿음. 라운드가 끝나면 15분 동안 읽기만 가능 |
| 플레이어 | 상대 쪽 경로는 403. 시작 전 쓰기는 `409 round_not_started`, 끝난 뒤는 `409 round_closed`. 할당을 열고 닫거나 라운드를 끝내지 못하고 기권만 함. `pvp`에서 한 사람이 양쪽을 맡지 못함(`already_playing`) |
| 이벤트 피드 | 이벤트 종류마다 보는 쪽이 정해짐. 공격 쪽은 알림과 룰 이벤트를, 방어 쪽은 공격 행동과 출발지 이벤트를 못 봄 |
| `/vm-terminal/<attack\|defence\|ids>/<round>/` | nginx `auth_request`가 `/api/rounds/<round>/terminal-auth/<attack\|defence\|ids>/`에 그 라운드의 그 쪽 플레이어인지 물음(`ids`는 방어 플레이어). 공격은 Kali `kali` 계정, 방어는 WAF와 infra의 `analyst` 계정(root 아님). 점프 권한이 없거나 라운드가 끝났으면 안 열림. 열린 셸은 라운드가 끝날 때 플랫폼이 권한을 거둔 뒤 그 라운드의 tmux 서버를 닫아 끝냄(`sandbox/terminals.py`) |
| `/kibana/`, `/site/...` | nginx `auth_request`로 `/api/me/`에 로그인 세션 확인. 없으면 로그인 페이지로. 로그인 뒤 돌아가는 `next`는 콘솔 안 경로만 받음 |
| `/site/`의 대상 사이트 | 콘솔 쿠키를 지운 뒤 대상에 넘기고, 대상의 `Set-Cookie`는 브라우저로 보내지 않음. CSP로 대상의 스크립트를 막음 |

### 방어 쪽 WAF 파일

- 방어 플레이어가 고치는 파일은 `crs-setup.conf`, REQUEST-900과 RESPONSE-999 예외 파일, nginx 방어 파일(`/etc/nginx/defence/`)뿐임.
- `log_format`, `access_log`, `error_log`, real IP 설정, 감사 로그 설정, `include`는 측정에 쓰므로, 터미널의
  `sudo nginx -s reload`, `-t`, `-T`가 이런 설정이 든 파일은 불러오지 않음.
- 초기 모드(`DetectionOnly`), `limit_req` 하한, 실수 세기는 [DECISIONS.md](DECISIONS.md) "Current rules"의 Defence를 따름.

### 계정과 로그인

| 항목 | 동작 |
|---|---|
| 회원가입 | 이메일, 아이디, 비밀번호로 신청. 이메일은 대소문자 구분 없이 한 계정에 하나. 비활성으로 만들어지고 관리자가 `/staff/users`에서 승인해야 로그인 가능 |
| 가입을 받는 주소 | `CR_SIGNUP_FROM`(쉼표로 구분한 CIDR). 기본은 내부 대역 `10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.0/8`. Turnstile 키(`CR_TURNSTILE_SITE_KEY`, `CR_TURNSTILE_SECRET`)가 둘 다 있으면 기본이 모든 주소. 밖이면 `403 sign_up_internal_only` |
| Turnstile | 켜져 있으면 가입 요청의 `turnstile` 토큰을 siteverify로 확인(호스트, action `signup`, 5초 제한). 실패하면 `400 turnstile_failed`, 확인 호출이 실패하면 `503 turnstile_unavailable`. 관리자 세션은 토큰 없이 받음. 사이트 키는 `GET /api/auth/signup/`이 줌 |
| 가입 제한 | IP당 분당 10회(버스트 40), 같은 주소에서 시간당 40개(IPv6는 /64 하나를 한 주소로 셈). 받은 신청만 셈(이미 있는 이메일은 받은 것처럼 답하고 만들지 않음). 승인 대기 계정이 50개면 받지 않음 |
| 비밀번호 변경 | 상단 "비밀번호 변경"(`POST /api/auth/password/`). Django 검사기를 거치고, 바꾸면 그 계정의 다른 세션은 모두 끝남. 현재 비밀번호를 틀리면 `400 wrong_password`이고 로그인 실패처럼 셈 |
| 계정 추가 | 관리자가 `/staff/users`에서 아이디만 적음(`POST /api/staff/users/`, `staff_user_create`). 이메일 없이 바로 쓸 수 있는 학습자 계정이 생기고, 임시 비밀번호는 초기화와 같이 한 번만 보임. 가입 신청 수에 세지 않고 Turnstile도 거치지 않음 |
| 비밀번호 초기화 | 관리자가 `/staff/users`에서(`POST /api/staff/users/<아이디>/password/`). 임시 비밀번호는 응답에 한 번만 나오고 해시로만 저장. 바꾸기 전까지 다른 API는 `403 password_change_required`. 관리자 계정은 초기화 불가(`409 staff_account`): 본인이 바꾸거나 `manage.py changepassword`. 이메일 재설정 기능은 없음 |
| 계정 삭제 | 관리자가 `/staff/users`에서(`DELETE /api/staff/users/<아이디>/`). 승인 대기, 사용 중, 사용 중지 계정 모두. 내 계정은 `409 own_account`, 끝나지 않은 라운드에 앉아 있거나 반납하지 않은 range를 연 계정은 `409 account_in_play`. 지난 라운드, 기록, 문제는 아이디를 글자로 남겨 그대로 읽힘 |
| 로그인 시도 | IP당 분당 5회(버스트 40, 비밀번호 변경과 함께 셈), 넘으면 429. 계정은 잠그지 않고 시도한 쪽을 차단: 한 시간 안에 관리자 계정에 3번 틀린 IP는 1시간, 다른 아이디에 10번 틀린 IP는 15분. 한 시간은 처음 틀린 때부터 재고 뒤에 틀려도 늘지 않으며, 15분 차단이 풀려도 그 한 시간 안에 또 틀리면 다시 차단. IPv4는 주소, IPv6는 /64 하나를 한 주소로 셈. 로그인에 성공하면 그 계정에 틀린 횟수만 지움. 관리자가 `DELETE /api/staff/blocks/<id>/`로 해제하면 그 IP의 틀린 횟수도 지움. 횟수와 차단은 DB 행(`SignInCount`, `SignInBlock`)이라 재시작해도 남음 |
| 아이디별 사람 확인 | 어느 주소에서든 한 시간 안에 한 아이디로 틀린 횟수가 관리자 계정 5번, 다른 아이디 10번이 되면 그 아이디의 로그인은 Turnstile 토큰(action `signin`)을 요구함. 토큰이 없으면 `400 turnstile_required`, 로그인 화면이 위젯을 띄우고 토큰을 붙여 다시 보냄. 맞는 비밀번호와 통과한 토큰이면 로그인되고 횟수를 지움. 플랫폼 VM 자신의 요청과 Turnstile 키가 없을 때는 이 확인이 없음 |

### 요청량과 네트워크

| 항목 | 동작 |
|---|---|
| `/api/` 요청량 | 로그인 세션당 초당 20회(버스트 40), IP당 초당 100회(버스트 200). 넘으면 429 |
| 터미널, 이벤트 스트림 | 둘을 합쳐 로그인 세션당 동시 연결 10개 |
| 사이트 창 | 로그인 세션당 동시 연결 40개 |
| 제한 제외 | 플랫폼 VM 자신이 보낸 요청(loopback, Docker 게이트웨이, `DJANGO_ALLOWED_HOSTS`의 IP). VM에서 도는 acceptance가 여기에 해당 |
| HTTPS | 공개 주소는 앞단 웹 서버의 nginx가 TLS를 끝내고 8000으로 평문 HTTP로 넘김(Cloudflare → 앞단 nginx → 8000). `CR_TRUSTED_PROXIES`(`platform.trusted_proxies`)의 주소에서 온 연결만 `X-Forwarded-For`, `X-Forwarded-Proto`를 믿음. `CR_PUBLIC_URL`이 https면 그 호스트를 `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`에 넣고, https 요청의 쿠키는 모두 Secure. 앞단이 없으면 인증서를 `/data/tls`에 두어 플랫폼 nginx가 443(TLS 1.2와 1.3)을 받게 할 수 있음. 모든 응답에 HSTS, `nosniff`, `Referrer-Policy: same-origin`, `frame-ancestors 'self'`. 터미널 WebSocket은 Origin이 Host와 같아야 열림. 절차는 [OPENSTACK.md 5.7](OPENSTACK.md#57-the-public-address-over-https) |
| 사이트 창 | 대상 사이트에서 받아 넘기는 응답에 `Content-Security-Policy: sandbox allow-forms allow-same-origin; script-src 'none'; object-src 'none'; base-uri 'none'`을 붙임(`platform/nginx.conf`). 대상 사이트의 스크립트는 돌지 않고, 폼 전송과 링크 이동은 됨. 로그인하지 않고 열면 로그인 페이지로 가는 302를 받고, 이 응답에는 `frame-ancestors 'self'`만 붙음. 로그인하면 원래 주소로 돌아옴 |
| Elasticsearch, Kibana | 9200, 5601은 플랫폼 VM loopback에만 열림. 컨테이너 사이에서는 compose 네트워크 `mgmt`에 있는 `platform`, `collector`가 바로 닿음. `bots`는 플랫폼만 함께 있는 네트워크 `bots`에 있어 바로 닿지 않음. 인증은 켜지 않음. space 안 Kibana API 호출은 nginx가 플랫폼의 `/kibana-gate/`로 넘기고, Discover가 쓰지 않는 호출(개발 도구, `bsearch`, ES\|QL 등)은 한국어 안내와 함께 403 |
| 비밀값 | OpenStack 프로젝트 비밀번호 `/opt/cr/openstack-password`(0600)와 DB 비밀번호 `/opt/cr/store-password`(0640)는 compose secret으로 읽음. 컨테이너 환경 변수에는 없음 |
| DB | `cr-postgres`는 포트를 열지 않고 내부 네트워크 `store`에만 붙음. 거기에는 `platform`만 있고 `bots`는 없음 |
| range VM | 학습자는 Kali에서 root(`NOPASSWD:ALL`). 그래서 Kali가 떠난 소진 출발지(차단된 뒤 다른 IP로 옮긴 IP)는 학습자가 손댈 수 없는 infra 라우터에서 끊음. 차단된 뒤에도 Kali가 쓰고 있는 출발지는 끊지 않음. stack 사이, stack과 플랫폼 사이 격리는 VM 밖의 Neutron 보안 그룹과 port security가 맡음 |
| Docker 소켓 | 플랫폼 VM의 어떤 서비스에도 마운트하지 않음 |
