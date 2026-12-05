# 아키텍처

이 문서는 지금 코드가 어떻게 나뉘어 있고 한 라운드가 어떻게 흘러가는지 설명합니다.

## 다른 문서는 무엇을 다루나

| 알고 싶은 것 | 볼 곳 |
|---|---|
| 점수 정의, 지켜야 할 규칙 | `CLAUDE.md` |
| 포트, 네트워크 구성, 로그 경로 | `README.md`의 "구성" |
| 클라우드 준비, 역할 이미지 굽기, 플랫폼 VM 재구축 | `docs/OPENSTACK.md` |
| 지금 클라우드에서 돌아가는 것 | `docs/state/now.md` |
| 지난 배포 | `docs/STATE.md` |
| 결정과 그 이유 | `docs/DECISIONS.md`(지금 다섯 단위 구조는 2026-11-21 항목) |
| 2026-11-19 설계(지금 구조와 다른 부분이 있는 기록) | [specs/2026-11-19-side-split-design.md](specs/2026-11-19-side-split-design.md) |

## 한눈에 보기

### 무엇이 어디서 도나

| 부분 | 어디서 | 하는 일 |
|---|---|---|
| 플랫폼 | 플랫폼 VM 하나. `compose.yaml`의 서비스 `platform`, `refill`, `bots`, `postgres`, `elasticsearch`, `collector`(filebeat), `kibana` | API와 콘솔, range 준비, 봇 실행, 기록, 로그 수집 |
| range | 할당마다 Heat stack 하나. VM 네 개 | 공격과 방어가 실제로 일어나는 곳 |
| `kali` | range의 VM | 공격 박스. 공격 쪽 터미널과 도구, 출발지 주소 |
| `waf` | range의 VM | nginx와 ModSecurity(CRS). 방어 쪽이 WAF 파일을 고침 |
| `infra` | range의 VM | 라우터(에지), Suricata 센서, 로그 중계, 정상 고객 프로그램 |
| `target` | range의 VM | 워게임의 대상 앱. 목표를 잃었는지 이 앱의 데이터가 정함 |

### 한 라운드의 흐름

1. 운영자가 할당을 엽니다(`POST /api/allocations/`). 워게임별 pool에 미리 띄워 둔 range 하나를 받습니다.
2. 운영자가 그 할당 위에 라운드를 만듭니다. 매치업과 플레이어를 정하고, 봇 매치업이면 문제를 고릅니다.
3. 운영자가 라운드를 시작합니다. 플랫폼이 문제(`pvp`는 워게임)를 고정하고 posture를 적용합니다. WAF는
   posture가 정하지 않으면 `DetectionOnly`로 시작합니다. board 비밀번호를 새로 정하고 baseline을 읽습니다.
   출발지 주소를 채우고, Kibana space와 정상 고객 트래픽을 시작합니다.
4. 라운드가 도는 동안 공격자는 kali에서 대상을 공격합니다. 방어자는 WAF 파일과 IDS 룰을 고칩니다. 바꾼
   룰은 룰 테스트를 통과해야 반영됩니다.
5. 플랫폼은 API 요청이 올 때와 `refill` 서비스가 돌 때 라운드를 읽습니다. 알림을 모으고, 막힌 출발지를
   소진하고, 잃은 목표를 적습니다.
6. 제한 시간, 목표 전부 잃음, 운영자 종료, 기권 같은 이유로 라운드가 끝납니다. 플랫폼은 공격자를 끊고
   고객 트래픽을 멈춘 뒤 마지막으로 한 번 더 읽습니다.
7. 종료 뒤 `CR_JUDGE_AFTER_SECONDS`(기본 30초)가 지나면 처음 오는 읽기가 판정합니다. 그 전까지 점수는
   `pending`입니다.
8. 할당이 닫히거나 만료되면 그 range의 stack을 지우고 다시 만들어 pool에 돌려놓습니다.

자세한 순서와 조건은 "라운드 흐름" 절에 있습니다.

## 용어

| 용어 | 뜻 |
|---|---|
| range | 할당 하나에 주는 VM 묶음. `pvp`면 두 플레이어가 함께 씀. VM 네 개(kali, waf, infra, target)와 LAN 다섯 개로 된 Heat stack `cr-slot-N` 하나 |
| slot | `cr-slot-N`의 N. range를 다시 만들어도 다시 쓰는 번호. Kibana space `soc-logs-N`, 로그 인덱스 `logs-N-*`도 이 번호를 씀 |
| pool | 워게임별로 미리 띄워 둔 range 묶음. 할당을 열 때 여기서 하나를 줌 |
| 할당(`Allocation`) | range 하나를 운영자에게 준 것. KYPO의 sandbox allocation에서 온 이름. 용도는 `round`, `probe`. 닫히거나 만료되면 stack을 지우고 새로 만듦 |
| 운영자 | 할당을 연 사람(`Allocation.opened_by`)이나 스태프 |
| 워게임 | 공격 대상 앱과 그 목표, 케이스. `board`와 `corp` 두 개. `wargames/<id>/wargame.yaml`이 정의 |
| 목표(objective) | 대상 앱에서 공격자가 가져가거나 바꾸려는 것. `wargames/<id>/objectives.yaml`에 선언. 잃었는지는 대상의 정답 데이터가 정함. board는 비밀번호 해시, corp는 MySQL 바이너리 로그 |
| 문제(`Problem`) | 스태프가 DB에 쓰는 라운드 문제. 라운드 설정(`RoundSetup`)을 가짐. 봇 매치업 라운드에만 씀. `pvp` 라운드는 문제 없이(`Round.problem`이 비어 있음) 워게임의 목표와 케이스로 진행 |
| 라운드(`Round`) | 용도가 `round`인 할당 위에서 도는 한 판. 단계는 `created → starting → running → ended` |
| 플레이어(`Player`) | 라운드의 공격 쪽이나 방어 쪽을 맡은 사람(`human`)이나 봇(`bot`). 봇 플레이어는 플레이어 토큰을 가짐 |
| 매치업 | `pvp`는 사람끼리, `def_vs_bot`은 사람이 방어하고 AI 봇이 공격, `atk_vs_bot`은 사람이 공격하고 AI 봇이 방어, `sandbox`(샌드박스)는 한 사람이 공격과 방어를 모두 맡음 |
| 케이스 | `cases/<wargame>.yaml`에 선언한 공격 요청이나 정상 요청 |
| 자유 행동 | 선언된 케이스가 아닌 요청, 도구 실행, 명령, 사이트 패널 요청. 출발지와 시간으로 목표에 묶음. 결과 화면에는 따로 보여 줌 |
| 출발지(`Origin`) | 공격 박스가 요청을 보내는 주소 하나. WAF가 `deny`나 `limit_req`로 막으면 소진됨 |
| 마커 | 요청의 `X-Request-ID` 값. API로 보낸 요청과 케이스에는 플랫폼이 붙임. 알림과 행동을 이 값으로 맞춤. 누구나 이 헤더를 붙일 수 있으므로 알림의 출발지가 그 행동을 보낸 주소일 때만 맞춤(`correlate._sent_from`) |
| posture | 라운드 시작 때의 Suricata 룰과 WAF 파일 텍스트. 스태프가 `Posture` 행으로 작성 |
| probes | 룰 테스트에 쓰는 케이스별 요청, 응답, pcap. `wargames/<id>/probes/`에 커밋 |
| 탐지, 대응 | 잃은 목표마다 붙는 두 표시(O/X). 정의는 `CLAUDE.md`의 "How the score works"와 아래 "점수" 절 |

## 단위

`platform/`은 다섯 단위와 함께 쓰는 모듈 셋으로 나뉩니다. `training`은 KYPO의 Training Service를 따른
이름입니다(`docs/DECISIONS.md` 2026-11-21).

| 단위 | Django 앱 | 맡는 일 | 모델 |
|---|---|---|---|
| `users/` | `users` | 계정, 로그인, 가입, 승인, 비밀번호 변경, 차단, VPN 프로필, 플레이어 토큰 | `SignInBlock`, `VpnProfile`, `DisabledAccount`, `PasswordChangeRequired` |
| `sandbox/` | `sandbox`(모델 없음) | range: pool, Heat stack, 에지, 점프 접속, 바깥 장치를 아는 파일 전부 | 없음 |
| `telemetry/` | `telemetry` | Elasticsearch, 이벤트, 알림, WAF 접근 로그와 오류 로그 | `Event`, `Detection`, `AlertCursor`, `AccessCursor`, `KeptRequests` |
| `training/` | `training` | 문제, 할당, 라운드, 고객 트래픽, 공격 API, 방어 API, 레슨 자리 | `Wargame`, `Posture`, `Problem`, `RoundSetup`, `Allocation`, `Round`, `Player`, `BotRun`, `BotNote`, `RoundRecord`, `CustomerRequest`, `Action`, `ToolRun`, `Origin`, `RuleTest`, `RuleSet`, `Mistake` |
| `scoring/` | `scoring` | 대상의 정답 데이터, baseline, 목표, 점수 | `ObjectiveLoss` |

함께 쓰는 것: `cr/`(설정, 오류, URL, 스키마), `domain/`(Django 없는 규칙 함수), `testing/`(가짜 클라우드, 가짜
range, 문제 팩토리). `training/`은 앱 하나이고 그 안이 `content/`, `round/`, `traffic/`, `attack/`, `defence/`,
`lessons/`로 나뉩니다.

## 계층

모듈은 자기 계층이나 그보다 낮은 계층만 import합니다(HTTP 계층 제외). `platform/tests/seams/test_imports.py`가 AST로
검사하고, 모델 FK 대상과 마이그레이션 의존성도 같은 순서를 따르는지 봅니다. `platform/` 아래 모듈은 모두 계층이
있어야 하고, 없으면 테스트가 실패합니다.

| 계층 | 모듈 |
|---|---|
| L0 순수 | `domain/**` |
| L1 경계와 라이브러리 | `cr/config.py`, `cr/errors.py`, `cr/logtime.py`, `sandbox/*`, `telemetry/elastic.py`, `training/attack/cases.py`, `training/attack/tools.py`, `scoring/loot.py`, `scoring/effect.py`, `testing/*`, 모든 `__init__.py` |
| L2 | `users/*` |
| L3 훈련 기록 | `training/models.py`, `training/round/player_tokens.py` |
| L4 | `telemetry/*` |
| L5 | `scoring/*` |
| L6 | `training/round/auth.py`, `training/content/catalog.py`, `training/content/problems.py`, `training/content/bot_catalog.py` |
| L7 양쪽 | `training/attack/actions.py`, `training/attack/origins.py`, `training/defence/*` |
| L8 조정 | `training/round/lifecycle.py`, `training/round/allocation.py`, `training/round/site.py`, `training/round/retention.py`, `training/traffic/customers.py`, `training/content/probes.py`, `training/round/bot_runs.py`, `training/round/records.py`, `training/round/debrief.py`, `training/round/reading.py` |
| HTTP | `views*.py`, `serializers.py`, `urls.py`, `cr/urls.py`, `cr/handler.py`, `cr/schema.py`, `cr/settings.py`, `cr/strings.py`, `cr/wsgi.py`, `cr/slow_requests.py`, `cr/secure_cookies.py`, `cr/passwords.py`, `terminal_shell.py`, `manage.py`, `management/commands/*`, `apps.py`, 마이그레이션 |

주요 규칙(번호는 테스트 이름의 번호):

1. `domain/`은 표준 라이브러리와 `domain`만 import합니다.
2. L1은 Django, DRF, 앱을 import하지 않고 서드파티는 `requests`, `yaml`만 씁니다. 예외는 설정을 읽어 frozen
   dataclass를 만드는 `cr/config.py` 하나입니다. 원격 실행은 주입받은 runner(`sandbox/runner.py`,
   `sandbox/substrate.py`)로 합니다.
3. `training/attack`과 `training/defence`는 서로 import하지 않습니다.
4. 대상의 정답 데이터(`scoring/loot.py`, `scoring/effect.py`)와 `scoring/models.py`는 `scoring/` 안에서만 씁니다.
   다른 단위는 `scoring/baseline.py`, `losses.py`, `score.py`만 씁니다.
5. `scoring/`은 `training/models.py` 말고 `training/`을 import하지 않습니다. 행동과 탐지는 호출하는 쪽이
   `domain.types` 레코드로 넘깁니다.
7. 양쪽 서비스를 함께 import하는 것은 L8 조정 모듈뿐입니다.
8. `telemetry/`는 `training/models.py` 말고 다른 단위를 import하지 않습니다. `users/`는 다른 단위를 import하지
   않습니다.
9. 단위나 `training/`의 부분 경계를 넘을 때는 그쪽의 공개 모듈(테스트의 `SURFACES`)이나 낮은 계층의 모델만
   import합니다.
10. view와 serializer는 자기 부분, DRF, `cr.errors`, `training/round/auth.py`, `training/round/views_catch_up.py`,
    `users/permissions.py`, `users/accounts.py`만 import합니다. 스태프 range view만 `sandbox/service.py`를 씁니다.
11. `objective.lost` 이벤트는 `scoring/`에서만 남깁니다(종류 선언은 `telemetry/events.py`).
12. `bots/`, `test/`, `bin/`, `front/`는 `platform/`을 import하지 않습니다. `/api/`의 클라이언트입니다.
15. 모델 FK와 마이그레이션 의존성은 같은 앱이나 아래로만 향합니다: `auth` < `users` < `training` < `telemetry` <
    `scoring`.

서비스는 `cr/errors.py`의 도메인 오류를 던지고 응답을 만들지 않습니다. `cr/handler.py` 하나가 상태 코드와 오류
형태로 바꿉니다.

## 파일 지도

```
openapi/schema.yaml           커밋하는 API 계약(유일하게 커밋하는 생성물)
strings/console.json          콘솔이 보여 주는 한국어(front/에 묶임)
strings/server.json           서버가 직접 그리는 한국어(Kibana 게이트 페이지). 번들에 넣지 않음
bin/
  verify                      schema.yaml 내보내기 → 계층별 단위 테스트 → acceptance
  select-tests                --changed가 돌릴 테스트 고르기
  acceptance                  test/ 실행
  cloud                       클라우드 전체. 스태프 range API를 bots/rest.py로 호출
  platform-rebuild            플랫폼 VM 재구축. 준비 확인만 urllib로 /api/auth/csrf/를 직접 찌름(bots/rest.py 안 거침)
  backup  prune               DB 백업(pg_dump custom format)·복원(--restore), 닫힌 할당 정리
  fetch-geoip                 Elasticsearch ingest-geoip DB(GeoLite2-City)를 deploy/elastic/ingest-geoip/에 받음
  pick-origins                platform/sandbox/declaration.yaml의 internet origins 블록(ranking·origins)을 Cloudflare Radar 비율로 다시 만들어 출력. 비율을 새로 받을 때만 돌리고 출력은 손으로 붙여 넣음
platform/                     패키지 아님. manage.py와 pytest의 작업 디렉터리
  cr/          settings.py(CR_DB_HOST가 있으면 PostgreSQL, 없으면 SQLite)  logtime.py(로그 시각 UTC+9)  slow_requests.py(3초 넘은 요청을 로그에 남김)  passwords.py(비밀번호 해시, OWASP 최소 설정 Argon2id; 예전 PBKDF2 해시는 다음 로그인 때 바꿈)  urls.py  wsgi.py  schema.py(쪽별 스키마)
               secure_cookies.py(HTTPS 요청의 응답 쿠키에 secure를 붙임)
               config.py    경계마다 넘기는 frozen 설정, topology의 센서 목록. 설정을 읽는 유일한 경계 모듈
               errors.py    DomainError와 하위 클래스, 오류 코드
               handler.py   DRF 예외 처리기. 오류 형태 하나
               strings.py   strings/server.json 읽기
  domain/      types.py  traffic.py(고객 배분, limit_req 하한)  verdicts.py(룰 테스트 결과표)
               problems.py(문제 검증)  round_rules.py(매치업, 단계, 종료 조건)
               bots.py(난이도·공격 카드, 카드 추첨)
               scoring/  correlate.py  metrics.py(케이스별 알림과 corroborated, 출발지별 자유 행동)  corroborate.py  objectives.py
  users/       accounts.py(로그인·가입·승인·삭제, 가입은 이메일 필수이고 `CR_SIGNUP_FROM`에 적은 대역에서 온 요청만, 사용 중지는 DisabledAccount로 승인 대기와 구분)  turnstile.py(Cloudflare Turnstile siteverify 호출 하나, 키가 없으면 꺼짐)  permissions.py(SessionAuthentication, CsrfChecked, IsStaff)
               blocks.py(로그인 차단, SignInBlock)
               vpn.py(계정마다 VPN 프로필 하나, VpnProfile: 발급·조회·폐기, 라운드 kali에 붙이고 떼기, 포트 맵 쓰기)
               management/commands/  vpn_relay(포트 맵을 DB에서 다시 쓰고 UDP 중계 시작)
               스태프 계정 API, 초기 계정 admin(마이그레이션 0002)
  sandbox/     range. 바깥 장치를 아는 파일이 모두 여기 있음
               openstack.py 경계: Keystone/Heat/Neutron REST, 실제 배선 읽기, 재생성 때 기본 룰 적재
               suricata.py  경계: 룰 파일, -T 검사, 오프라인 -r 실행, 적용, 기본 룰 적재, 패킷 캡처,
                            터미널 reload 스냅샷 읽기, 로그를 끄는 룰(config: logging) 찾기,
                            통과한 테스트 목록 쓰기·비우기
               crs.py       경계: WAF 파일 여섯 개 읽기·검사·쓰기, nginx -t·reload·되돌리기, limit_req rate·키 읽기,
                            터미널 reload 스냅샷 읽기, 임시 인스턴스 검사·테스트, 통과한 테스트 목록 쓰기·비우기
               kibana.py    경계: Kibana API, space, 거부 규칙, 초기 설정, 로그 인덱스 패턴
               edge.py      경계: infra nftables pool·spent 집합, conntrack 정리
               jump.py      경계: 플랫폼 sshd 점프 권한(플레이어·박스마다 하나), 키 생성과 보관(같은 박스 주소면 같은 키), 박스 계정의 authorized_keys
               attacker.py  경계: 공격 박스(출발지, set-origin, set-peer, 명령 기록, 도구 이미지, 실행 중지)
               vpn.py       경계: WireGuard(키 쌍, 프로필 텍스트, 계정별 UDP 포트 맵, 플랫폼 컨테이너의 UDP 중계)
               customers.py 경계: infra VM의 고객 프로그램(cr-customers.service)과 고객 주소
               cloud_config.py  stack_plan.py  declaration.py(+declaration.yaml)  fabric.py
               wiring.py(배선 파싱)  topology.py(학습자용 이름, 쪽별 필터)  pool.py  refill.py
               warm_up.py(slot을 내주기 전에 사이트가 topology.yaml의 warm_up 요청에 제때 답했는지 확인)
               runner.py  substrate.py(runner 묶음, range 전체·slot·할당별 범위)
               service.py   다른 단위가 쓰는 pool, fabric, slot 호출
               management/commands/  refill_slots(refill 서비스: slot 다시 만들기와 라운드 읽기)  run_on_role
  telemetry/   Event, Detection, AlertCursor, AccessCursor, KeptRequests(판정한 라운드의 WAF 접근 로그 요청: 출발지 요청과 행동 마커가 붙은 요청)
               events.py    종류별 스키마와 보는 쪽, append, after
               elastic.py   경계: 커서 읽기(늦게 색인된 문서를 30초까지 되돌아 읽음, 트래픽은 15초 전까지만), 접근·오류 로그, 정규화, ingest 파이프라인 등록
               alerts.py    AlertCursor로 알림 수집과 읽기
               waf_log.py   WAF 접근 로그(트래픽), 오류 로그의 deny·limit_req 줄
               command_log.py  kali에서 보내 온 명령 기록(auditd)을 commands-<slot> 인덱스에서 읽음
               views.py     이벤트 피드, 방어 쪽 알림·트래픽 API(봇·스태프·테스트용, 콘솔은 트래픽의 잃은 IP만 읽음)   management/commands/  register_pipeline
  training/    Django 앱 하나. models.py에 Wargame부터 RuleTest까지 모든 훈련 기록
    content/   catalog.py(wargames/와 cases/ 읽기, limit_floor_rpm)  problems.py(중첩 문서, revision,
               내보내기·가져오기, posture)  probes.py(probes 만들기)  스태프 문제 API, 학습자 읽기 API
               bot_catalog.py(steps.yaml 난이도 3단계, cards.yaml ATT&CK 공격 카드 A1~A8 읽기)
    round/     allocation.py  할당 열기·하트비트·닫기·만료(열 때 만료된 할당 닫기와 오래된 할당 정리)
               lifecycle.py   라운드 만들기, 참가, 시작, catch_up(READS), 종료, 기권, 점수
               auth.py        PlayerTokenAuthentication, IsPlayer(side), InRound, IsOperator, OnAllocation
               player_tokens.py  플레이어 토큰 해시·발급·회수
               views_catch_up.py  CatchingUpView: 요청마다 reading.catch_up을 부름
               reading.py     할당 만료 확인과 catch_up(CR_READ_IN_BACKGROUND면 별도 스레드, 라운드마다 하나; 출발지 소진은 따로, 라운드마다 1초에 한 번까지)
               site.py(사이트 패널 프록시)  retention.py  views.py(라운드, 할당, 스태프 range API)
               bot_runs.py    봇 실행: 시작 때 자리마다 BotRun, 실행기의 수령(토큰 발급)·메모·종료
               records.py     라운드 기록(점수·복기 고정, 90일 보관)
               debrief.py     끝난 라운드의 복기: 공격 봇 카드, 봇 의도, 두 갈래 타임라인
    traffic/   customers.py   정상 케이스와 고객 트래픽, 라운드마다 새로 만드는 고객 비밀번호
    attack/    actions.py     공격 API의 모든 동작, 고객 전송, 명령 기록, 공격 쪽 터미널
               origins.py     출발지 pool, 오류 로그로 소진, limit_req 하한
               cases.py       케이스 요청 만들기와 발사(X-Request-ID 마커)   tools.py  도구 인자
    defence/   rules.py       IDS 룰과 WAF 파일: 읽기, 검사, 테스트, posture 적용, WAF 쓰기·reload, 버전,
                              두 터미널의 reload 기록
               ruletest.py    검사 → probe 묶음 → 오프라인 실행 → 판정표, 정상 고객 IP deny 확인
               mistakes.py    사람 방어자의 실수(정상 케이스 차단, 정상 고객 IP deny) 기록과 남은 기회
               terminal.py    방어 쪽 점프 권한 두 개(WAF, IDS)    kibana_gate.py  views_kibana.py  Kibana 게이트
    lessons/   빈 패키지. 다시 만들 레슨의 자리
    management/commands/  prune  terminal_shell  load_sqlite_store(SQLite 백업을 PostgreSQL로 한 번 옮김)
  scoring/     ObjectiveLoss. 대상의 정답 데이터를 읽는 유일한 단위
               loot.py      경계: board 정답 데이터, 라운드 시작 때 비밀번호 새로 정하기(rotate)
               effect.py    경계: corp 정답 데이터(MySQL 바이너리 로그)
               baseline.py  라운드 시작 baseline, 비밀값 가리기
               losses.py    loot 제출, corp 변경 관찰, 목표, 방어 실패 때 남은 목표를 penalty로 잃음
               score.py     점수, 종료 시각까지 자르기
  testing/     fakecloud.py  fakes.py(가짜 runner, 가짜 ES)  fakerange.py  factories.py(영어 자리표시 문제)
  tests/       domain/  seams/  users/  telemetry/  scoring/  training/{content,round,attack,defence}/  contract/
               test_*.py(배포 파일, compose, 역할 이미지, 경계 검사 등)
  entrypoint.sh  nginx.conf  nginx-tls.sh(인증서가 있으면 443 listen과 TLS 설정을 씀)  nginx-proxies.sh(`CR_TRUSTED_PROXIES`의 주소마다 `set_real_ip_from`과 신뢰 목록을 씀)  vm-terminal.sh  terminal_shell.py(vm-terminal.sh가 실행 중인 플랫폼에 셸 주소를 물음)  tmux.conf  Dockerfile
bots/          tools.py  rest.py  calls.py  shell.py  cli.py  play.py  provider.py  signin.py  prompts/
               launcher.py(bots compose 서비스)  watch.py(방어 실행에 보낼 새 소식)  relay.py(실행별 프록시, 속도·허용 동작)
               pace.py  Dockerfile
test/          라이브 acceptance. plays.py가 bots/rest.py로 할당과 라운드를 돌림
cases/         board.yaml  corp.yaml   공격·정상 케이스(데이터만)
wargames/<board|corp>/  wargame.yaml  compose.yaml  topology.yaml  objectives.yaml  probes/  app/
               traffic.yaml(board만)  db/(corp만)
deploy/        roles/<kali|waf|infra|target>/(역할 이미지의 원본 파일)  openstack/  suricata/  filebeat/
               elastic/(ingest pipeline, ingest-geoip/)  kibana/
front/         Vite, TypeScript, Preact 콘솔. platform/Dockerfile의 node 단계가 빌드하고 nginx가 /srv/front로 내줌
  src/theme/   tokens.css(색, 글꼴, 크기, 간격, 둥글기, 그림자 값)  components.css(모든 컴포넌트 클래스)
  src/ui/      props만 받아 클래스를 그리는 작은 컴포넌트: Button, Badge, Card, Hero, Table, Field, Notice, Shell(TopNav,
               PageShell), Console(Rail, Pane, PaneHeader, Aside), Site, Editor, EditorParts(스태프 편집기 부품), Ops, Tiles, Text, Icon,
               ConfirmButton(두 번 눌러 확인), InView(조건이 맞으면 화면에 보이게 스크롤), Task
               looks.ts     단계 색. index.ts에서 모두 내보냄
  src/panes/   2026-11-19 설계 문서 §13의 패널. 각자 api/의 훅으로 데이터를 받고 ui/로 그림. 어느 페이지에 있는지 모름
               Kibana  Terminal(Kali, 방어 쪽 WAF·IDS 전환)  Site  Map(+map-symbols/)  IdsRules(읽기 전용)  Waf
               RuleBench(WAF·IDS 룰 테스트)
               Objectives  Origins  Loot  AttackCases(스태프만)  RuleVersions  Score(결과 페이지가 씀)
               Brief(오른쪽 열의 라운드 문제·워게임 설명)  Mistakes(사람 방어자의 남은 실수 기회 줄)
               registry.ts  패널 id → 컴포넌트 표
               staff/  문제·posture 편집기, 가져오기. RoundSetupEditor(봇 난이도, 공격 봇 카드 체크), WargameCatalog(워게임의 목표·케이스 목록)
  src/pages/   얇은 배치: 어떤 패널을 어디에 둘지. Login  Signup  Home  RoundLobby(대전 방식, 봇 쪽 난이도)
               RoundAttack  RoundDefence  Result(복기 링크)  Debrief(복기: 봇, 카드, 의도, 타임라인, 점수)
               Records(내 기록 목록과 기록 한 건)  Access(VPN 프로필, 워게임별 공격 대상 주소, kali SSH 설정)
               Password(비밀번호 바꾸기. 바꿔야 하는 계정은 바꾸기 전까지 대부분의 API가 `password_change_required`로 거부됨)
               staff/(Problems  Postures  Users  Range)
  src/console/ Console.tsx(layouts.ts의 선언대로 레일, 본문, 오른쪽 열을 그림)  AsideDock.tsx·asideDock.ts(오른쪽 열 카드: ui의 Card·CardHead 한 줄. 머리를 누르면 접히고, 열 밖으로 끌면 뜨고, 열 위에 놓으면 붙음. 모두 뜨면 열이 사라짐. 상태는 편마다 localStorage)  dockTitle.ts(패널이 카드 머리의 제목과 요약을 정함)  RoundHeader.tsx
  src/shell/   AppPage.tsx(상단 메뉴와 페이지 틀)  AuthCard.tsx(로그인·가입 카드)
  src/api/     client.ts(CSRF 갱신, 90초 제한, slot 대기, 오류 형태)  follow.ts(이벤트 커서 하나, 할당 heartbeat)
               hooks.ts(useResource, useEvents 등)  schema.d.ts(생성, 커밋 안 함)
  src/         layouts.ts(공격·방어 콘솔의 레일 순서와 오른쪽 열)  routes.ts(경로 표)  nav.ts(상단 메뉴 표)
               strings.ts(t(key, params), strings/console.json 읽기)  links.ts  router.ts  format.ts
               wargame.ts(워게임 이름·설명)  App.tsx  main.tsx
  mock/        개발 서버(npm run dev)에서만 쓰는 가짜 /api/ 응답. fixtures/에 화면별 응답, 영어 자리표시
```

### 화면 바꾸는 법

| 바꿀 것 | 고칠 파일 |
|---|---|
| 색, 글꼴, 크기, 간격, 둥글기(지도 포함) | `front/src/theme/tokens.css`. 지도 아이콘(`panes/map-symbols/node-*.svg`)은 색과 둥글기를 `var(--map-…)`로 적고, `panes/Map.tsx`가 그리기 전에 토큰 값으로 바꿔 넣음. cytoscape의 모서리, 글꼴 크기, 투명도도 `--map-…` 토큰에서 읽음 |
| 카드, 버튼, 표 같은 모양 | `front/src/theme/components.css`. 페이지와 패널에는 스타일이 없음(진행 막대 너비만 예외) |
| 콘솔의 레일 순서, 패널 추가와 제거, 오른쪽 열 | `front/src/layouts.ts`의 한 줄. 오른쪽 열 맨 위의 큰 패널은 `asideLead`, 나머지는 `aside`라서 `aside` 순서를 바꿔도 모양은 그대로 |
| 페이지에 어떤 패널을 둘지 | `front/src/pages/<페이지>.tsx` |
| 경로, 상단 메뉴 | `front/src/routes.ts`, `front/src/nav.ts` |
| 문구 | `strings/console.json`. 화면 문구는 모두 `t(key, params)`로 나옴. `strings.ts`는 값 안의 `{@키}` 참조를 풀지만 지금 그렇게 쓴 값은 없음 |
| 패널이 보여 주는 데이터 | `front/src/panes/<패널>.tsx`와 `front/src/api/hooks.ts`. 서버 응답은 `openapi/schema.yaml`이 정함 |

`front/`에서 `npm ci && npm run types && npm run dev`로 띄우면 `mock/`의 가짜 응답으로 모든 화면을 볼 수
있습니다. 지도 선 굵기와 라벨 여백 같은 cytoscape 수치 일부와 아이콘 안 그림의 선 굵기는 토큰을 쓰지 않고
`panes/Map.tsx`와 SVG 파일에 숫자로 적혀 있습니다.

## 격리 경계

바깥 시스템 하나는 파일 하나만 압니다. 그래서 한 부분을 하루 안에 갈아 끼울 수 있습니다.
`platform/tests/seams/test_isolation_seams.py`가 경계마다 패턴 하나를 두고 `platform/`, `front/src`, `bots/`,
`test/`, `bin/`을 훑습니다. 테스트는 세 경우에 실패합니다.

1. 패턴이 주인 파일과 아래 예외 밖에서 나올 때
2. 주인 파일에서 패턴이 사라졌을 때
3. 예외 목록이 `CLAUDE.md`의 목록과 다를 때

| 아는 것 | 주인 파일 | 예외(코드에 남은 것) |
|---|---|---|
| Elasticsearch(검색, 삭제, bulk, ingest 파이프라인) | `telemetry/elastic.py` | Elasticsearch 설정 자체를 보는 acceptance 검사 `test/test_event_time.py`, `test/test_geoip_durable.py`, `test/test_origin_placement.py`, `test/test_waf_geolocation.py` |
| 패킷 캡처(`tcpdump`) | `sandbox/suricata.py` | 없음 |
| Suricata 프로세스(`-T`, `suricatasc`, reload, af-packet) | `sandbox/suricata.py` | 각 `topology.yaml`의 센서 장치 `cr-ids`가 룰 파일과 reload 명령을 적음 |
| CRS/ModSecurity 설정과 nginx reload | `sandbox/crs.py` | `cr/config.py`의 기본값(WAF 파일 경로, reload 명령). 각 `topology.yaml`의 WAF 장치 `cr-waf`가 `files:`(방어 쪽이 고치는 WAF 파일)와 reload를 적음. acceptance 드라이버 `test/plays.py`가 API의 `files`에 CRS 룰 텍스트를 씀 |
| Kibana API | `sandbox/kibana.py` | `platform/nginx.conf`: 거부할 Kibana API 경로, space 안 API 호출을 `kibana-gate`로 넘기기, `api/spaces/space` 직접 응답. `front/src/panes/Kibana.tsx`가 Kibana localStorage 키를 미리 씀 |
| 로그 인덱스 패턴(`logs-*`) | `sandbox/kibana.py` | `cr/config.py`의 기본값. `test/test_event_time.py` |
| range 노드 이름(`cr-kali`, `cr-waf`, `cr-infra`, `cr-target`) | 없음(설정으로 넘김) | `cr/config.py`의 기본값. `platform/entrypoint.sh`가 `vm-terminal.sh cr-kali attack`, `vm-terminal.sh cr-waf defence`, `vm-terminal.sh cr-infra ids`를 띄움 |
| OpenStack API와 실제 배선 | `sandbox/openstack.py`(파싱 `sandbox/wiring.py`, 이름 `sandbox/topology.py`) | 없음 |
| infra 라우터의 nftables 집합 | `sandbox/edge.py` | `deploy/roles/infra/edge.nft`가 `pool`, `spent` 집합을 선언 |
| 플랫폼 점프 호스트와 박스 계정 키 | `sandbox/jump.py` | `platform/entrypoint.sh`가 점프 호스트의 `authorized_keys`를 만듦 |
| 공격 박스 | `sandbox/attacker.py` | `cr/config.py`의 라벨 파일 경로 기본값 |
| WireGuard(키, 프로필, 중계) | `sandbox/vpn.py` | 없음. kali 쪽 `deploy/roles/kali/set-peer`는 `sandbox/attacker.py`만 부름 |
| 고객 박스(infra VM의 `cr-customers` 유닛, 계정, 기록) | `sandbox/customers.py` | 없음 |
| 대상의 정답 데이터 | `scoring/loot.py`(board), `scoring/effect.py`(corp) | 점수를 정답 데이터와 맞춰 보는 acceptance 검사 `test/shared_rounds.py`, `test/test_board_exfil.py` |

- 바깥 장치를 아는 파일은 모두 `sandbox/`에 있고 `telemetry/elastic.py`, `scoring/loot.py`, `scoring/effect.py`만
  예외입니다. 공격 쪽(Kali)과 방어 쪽(WAF와 센서 호스트의 `analyst`) 터미널이 같은 점프 권한(`sandbox/jump.py`)을 쓰고,
  `training/attack`과 `training/defence`는 서로 import하지 않으므로 공용 경계가 어느 한쪽에 있으면 안 됩니다.
  박스 주소, runner, 계정은 호출하는 쪽이 넘깁니다.
- `sandbox/openstack.py`는 slot을 재생성할 때 `sandbox.suricata.seed`로 그 slot 워게임의
  `topology.yaml`이 센서 장비(`cr-ids`)의 `baseline:`에 적은 룰 파일(board는 `deploy/suricata/rules/board.rules`,
  corp는 `deploy/suricata/rules/corp.rules`)을 적재합니다. 재생성 기본 룰은 slot의 시작 파일입니다. 라운드는 시작할 때마다 문제의 posture로, posture가 IDS 룰을 적지 않으면 같은 기본 룰을 `suricata.seed`로 다시 적재하고 시작하므로, 한 할당에서 앞 라운드가 고친 룰이 다음 라운드로 넘어가지 않습니다.
- Elasticsearch를 직접 읽는 acceptance 검사 넷은 `/api/` 뒤로 옮길지 아직 정하지 않았습니다.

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
  O->>R: POST /api/allocations/<a>/rounds/ {matchup, players, problem(봇 매치업만)}
  R-->>O: round, bot_tokens(한 번만)
  O->>R: POST /api/rounds/<r>/start/
  R->>R: 스냅숏 고정(봇 매치업은 문제, pvp는 워게임)
  R->>D: posture 적용(센서 전부, WAF). posture가 적지 않은 IDS 룰은 slot 기본 룰, WAF 파일은 이미지 그대로의 파일(`crs.stock`)로 되돌린 뒤 버전 1 기록. WAF는 posture가 SecRuleEngine을 적지 않으면 DetectionOnly로 시작
  R->>S: board 비밀번호 새로 설정, baseline 읽기
  R->>A: 출발지 pool 채우기(에지 pool)
  R->>R: Kibana space, infra VM의 고객 트래픽 시작
  loop 라운드에 API 요청이 올 때와 refill 서비스가 돌 때(한 번에 하나, CR_READ_EVERY_SECONDS 간격, CR_READ_IN_BACKGROUND=1이면 따로 도는 스레드에서)
    R->>D: 알림 수집, 터미널 reload 기록
    R->>A: 오류 로그로 출발지 소진, 명령 기록 읽기, 박스에서 끝난 도구 실행 닫기
    R->>S: corp 변경 관찰, 목표 정리
    R->>R: 고객 기록과 정상 케이스, 종료 조건
  end
  R->>R: end_round: 고객 중지, 알림 지연만큼 기다린 뒤 알림 수집, 이벤트, 터미널 권한 회수
  O->>R: GET /api/rounds/<r>/score/
```

- 시작 조건: 비어 있는 사람 플레이어가 없어야 하고(`players_open`), slot이 준비돼 있어야 하며, 채점 라운드는 목표를
  잃은 적 없는 할당이어야 합니다(`objective_fallen`). 라운드마다 비밀번호를 새로 정하는 board(`objectives.yaml`의
  `secret.rotate`)는 이 조건이 없고, 할당 응답의 `objective_fallen`이 라운드 만들기 전에 이를 알려 줍니다.
- 종료 이유: `time_limit`, `defender_failed`(사람 방어자의 실수 3회), `all_objectives_lost`, `origins_spent`(정상
  케이스가 한 바퀴 돈 뒤에만), `ended_by_operator`, `forfeit_attack`, `forfeit_defence`, `allocation_expired`.
  `defender_failed`로 끝나면 `scoring/losses.py`가 아직 잃지 않은 목표를 `penalty`로 잃은 것으로 적습니다. 게임 규칙으로
  잃은 것이라 점수와 복기에 따로 표시합니다. loot 제출로 마지막 목표를 잃으면
  그 요청이 다음 읽기를 기다리지 않고 바로 `all_objectives_lost`로 끝냅니다(`lifecycle.end_if_all_objectives_lost`,
  기권처럼 `close_round`). 그 사이 끝난 룰 테스트가 실수로 세어져 `defender_failed`로 바뀌지 않습니다.
- 할당은 `CR_ALLOCATION_IDLE_MINUTES`(기본 30분) 동안 하트비트가 없으면 만료됩니다. 운영자와 플레이어가 하트비트를
  보냅니다.
- 라운드 읽기는 두 곳에서 부릅니다. `refill` 서비스가 돌 때마다 `training/round/reading.read_every_round`가 진행 중이거나
  판정 전인 라운드를 모두 읽고 만료된 할당을 닫으므로, 아무도 부르지 않는 라운드도 제한 시간에 끝납니다. 그리고 라운드나 할당에 대한 API view는 모두 `CatchingUpView`
  (`training/round/views_catch_up.py`)를 거치고, 인증과 권한 확인 뒤 `lifecycle.catch_up`으로 라운드를 먼저 읽고
  그다음 만료된 할당을 닫습니다. `CR_READ_IN_BACKGROUND=1`(`compose.yaml`이 켬)이면 이 읽기를 같은 프로세스의
  별도 스레드 하나에서 돌리고 요청은 기다리지 않습니다. 같은 라운드에 이미 도는 스레드가 있으면
  새로 띄우지 않습니다. 터미널 권한 view(`Terminal`, `IdsTerminal`)는 읽기를 부르지 않습니다. `catch_up`은 `Round.reading_since`에 대한 조건부 `UPDATE` 하나로 라운드를 잡고(5분이 지난 잡기는 버려진
  것으로 봄) `read_at`으로 놓습니다. 놓을 때는 자기가 잡은 시각과 같은 잡기만 풉니다. 읽기 단계마다 DB에서 라운드가
  아직 진행 중인지 보고, 그사이 끝났으면 거기서 멈춥니다. 아무도 부르지 않는 라운드는 아무 일도 하지 않습니다.
- 읽기 단계 하나가 실패해도 나머지 단계는 계속 돕니다. 제한 시간이 지난 라운드는 다음 요청이 끝내고 종료 시각은
  제한 시간으로 남깁니다. 점수는 종료 시각까지의 동작, 알림, 목표만 셉니다.
- 운영자 종료, 기권, 할당 만료, 방어 실패로 끝나는 라운드는 `lifecycle.close_round`가 공격자를 끊은(edge의
  origin 비움, 도구 실행 중지) 바로 뒤 `ended`로 바꿉니다. 종료 시각은 이 시각이고, 이때부터 점수에 들어갈 수 있는
  것은 없습니다. 터미널 회수와 VPN 분리, 정상 트래픽 중지, 마지막 읽기(`lifecycle.end_reads`, 정상 트래픽을 새로
  보내지 않음, 방어 실패면 그 뒤 남은 목표의 penalty 기록)는 `ending_since`가 남아 있는 동안 빚으로 남고, 기권은
  다음 읽기가, 운영자 종료, 방어 실패, 할당 만료는 그 요청이 바로 이어서 처리합니다. 마지막 읽기는 origin 소진과
  터미널 reload 기록을 `ended` 뒤에도 진행 중처럼 셉니다(`Round.counts_play`). 판정은 이 빚이 끝날 때까지 기다리고,
  종료 시각에서 `CR_JUDGE_AFTER_SECONDS`가 지난 뒤 그 라운드를 처음 읽는 요청(`lifecycle.judge_late`)이 라운드를 잡고
  알림을 한 번 더 수집해 목표를 정한 뒤 `Round.judged_at`을 적고 `round.judged`를 남깁니다. 그래서 종료
  직전에 찍혔지만 늦게 도착한 알림도 점수에 들어가고, 그때까지 점수는 `pending: true`입니다. 시작 전에 끝난 라운드는
  바로 `judged_at`을 적습니다. 다른 요청이 읽는 중이면
  그 읽기가 끝나거나 버려질 때까지 기다렸다가 읽습니다. 요청은 할당 만료를 보기 전에
  라운드부터 읽으므로, 제한 시간이 지난 라운드는 할당이 만료됐어도 `time_limit`으로 끝납니다.
- 만료된 할당은 다음 할당 요청, 그 할당에 들어온 요청이나 `refill` 서비스가 닫습니다. 반납된 slot의 stack은 `refill` 서비스
  (`manage.py refill_slots`, `sandbox.service.keep_refilling`)가 다시 만듭니다.

## API

모든 응답은 JSON이고, 2xx가 아닌 응답은 `{errors:[{path, code, line?, params?}]}` 하나의 형태입니다. `code`는 영어
고정값이고 `openapi/schema.yaml`에 enum으로 들어갑니다. 한국어는 콘솔이 `strings/console.json`에서 찾습니다.

| 태그(스키마) | 경로 | 내용 |
|---|---|---|
| `accounts` | `/api/auth/csrf/`, `login/`, `signup/`, `logout/`, `password/`, `/api/me/` | 로그인, 가입, 비밀번호 변경 |
| `staff` | `/api/staff/users/`, `/api/staff/users/<username>/` (DELETE), `/api/staff/users/<username>/{approve,disable,password}/`, `/api/staff/blocks/` | 승인, 삭제, 사용 중지, 임시 비밀번호 발급, 차단 |
| `accounts` | `/api/vpn/profile/` (POST 발급, GET 조회, DELETE 폐기) | 자기 계정의 VPN 프로필. 개인 키는 발급 응답에 한 번만 |
| `staff` | `/api/vpn/profiles/`, `/api/staff/users/<username>/vpn/` (DELETE) | 모든 계정의 프로필, 다른 계정 프로필 폐기 |
| `staff` | `/api/staff/range/{,fabric/,leftovers/,pool/}`, `/api/staff/wargames/<id>/probes/`(내려받기), `/api/staff/wargames/<id>/probes/record/`, `/api/staff/probes/<a>/` | pool 운영, probes 만들기와 내려받기(`training/round`, `training/content`) |
| `match` | `/api/allocations/`(내가 라운드 없이 잡고 있는 할당 목록, 열기), `/api/allocations/free/`(빈 range가 있는지, 기다리는 동안 읽음), `/api/allocations/<a>/`(읽기), `/api/allocations/<a>/{heartbeat,close,rounds}/`, `/api/rounds/`, `/api/rounds/<r>/{players/<side>/join,start,discard,end,score,topology,site/requests,terminal-auth/{attack,defence,ids},attack/forfeit,defence/forfeit}/` | 할당, 라운드(`discard`는 시작 전 라운드 지우기), 점수, 구성도, 사이트 패널, 터미널 인증(`training/round`). 학습자는 라운드 없는 할당을 하나만 잡음: 같은 워게임을 다시 열면 `200`과 그 할당, 다른 워게임은 `409 range_held`. 스태프는 제한 없음 |
| `match` | `/api/rounds/<r>/events/?after=&kinds=` | 커서 피드(`telemetry/views.py`). 종류마다 보는 쪽이 정해짐. `kinds`를 주면 그 종류만 돌려주고 커서는 건너뛴 이벤트 뒤로 옮김 |
| `attack` | `/api/rounds/<r>/attack/{state,cases,requests,tools,tools/<run>,loot,origins/next,terminal}/` | 공격 API. 성공 응답에 `remaining`, 모든 응답에 `X-Origin`, `X-Origins-Left` |
| `defence` | `/api/rounds/<r>/defence/{state,alerts,traffic,probes,ids/rules,ids/rules/versions,ids/rules/versions/<n>,ids/rules/test,ids/rules/tests/<t>,ids/terminal,waf,waf/versions,waf/versions/<n>,waf/check,waf/test,waf/tests/<t>,waf/apply,terminal,kibana}/` | 방어 API. IDS 룰을 쓰는 경로는 없음. `alerts`, `traffic`은 `telemetry/views.py`, 나머지는 `training/defence`. `alerts`는 `after`면 오래된 것부터 커서 뒤를, `before`(0이면 맨 앞)면 최신부터 그 id 앞을 돌려주고, 둘 다 필터에 맞는 전체 수 `total`과 남은 것이 있는지 `more`를 붙임 |
| `catalog`, `staff` | `/api/wargames/`, `/api/problems/`, `/api/staff/problems/…`, `/api/staff/postures/…`, `/api/staff/wargames/` | 학습자 워게임 목록(`pvp`를 여는 곳), 문제 읽기와 작성. 학습자 문제 목록에 허용 대전 방식과 봇 난이도, 스태프 워게임 목록에 그 워게임의 공격 카드 |
| `match` | `/api/bot-steps/`, `/api/rounds/<r>/debrief/` | 난이도 표(로비), 끝난 라운드의 복기(진행 중이면 `409 round_running`) |
| `records` | `/api/records/`, `/api/records/<id>/` | 자기 라운드 기록(점수, 복기). 스태프는 모두 |
| `bots` | `/api/bot-runs/claim/`, `/api/bot-runs/<id>/{notes,finish}/` | 실행기 전용(실행기 키). 플레이어 토큰으로는 못 부름 |

권한:

- 사람은 세션 쿠키와 CSRF, 봇은 `Authorization: Bearer <플레이어 토큰>`입니다. 토큰은 해시로만 저장합니다
  (`training/round/player_tokens.py`).
- `IsPlayer(side)`(`training/round/auth.py`)가 요청의 플레이어를 찾습니다. GET이 아닌 요청은 라운드가 `running`이 아니면 `409 round_not_started`
  또는 `409 round_closed`입니다.
- 터미널 경로는 nginx `auth_request`로 `terminal-auth/<attack|defence|ids>/`에 묻습니다(`ids`는 방어 플레이어). `auth_request`는 2xx, 401, 403 말고는
  모두 500으로 바꾸므로, `terminal-auth`가 거부 코드를 `X-Error-Code` 헤더에 싣고 nginx의 `@terminal-refused`가
  그 코드로 API와 같은 상태와 오류 형태(`409 round_closed` 등)를 돌려줍니다.
- 플레이어 토큰은 자기 쪽 경로, 라운드의 `GET /`, `events/`, `topology/`, 할당 하트비트, 끝난 뒤의 `score/`에 닿습니다.
  라운드가 끝나면 15분 동안 읽기 전용입니다.
- 운영자는 `Allocation.opened_by` 또는 스태프입니다. 플레이어는 할당을 열고 닫거나 라운드를 끝내지 못하고 기권만 합니다.
- `tests/contract/test_opposite_player.py`가 라운드의 모든 GET을 상대 쪽 플레이어로 불러 상대 쪽 정보가 새지 않는지 봅니다.

### 공격 API

- `POST requests/`: 공격 박스에서 현재 출발지로 요청을 보냅니다. `X-Request-ID`는 그 행동의 마커이고 응답에도
  마커가 들어갑니다. 응답의 403만으로는 출발지가 소진되지 않습니다.
- `POST cases/`: 선언된 케이스를 `training/attack/cases.py`로 발사합니다. 도구 케이스는 ToolRun이 됩니다. 공격 봇의 기본
  동작입니다.
- `POST tools/`, `GET tools/<run>/?after=`, `DELETE tools/<run>/`: 비동기 도구 실행, 출력, 중지.
- `POST loot/`: `scoring.losses.submit_loot`. 비밀값을 드러내지 않습니다.
- `POST origins/next/`: 현재 출발지를 버리고 다음으로.
- `GET terminal/`: `ws_url`(Kali ttyd)과 `ssh`(점프 권한, 개인키 포함). 라운드가 끝나면 회수합니다.
- 명령 기록은 아래 "공격 쪽 명령 기록"에 있습니다.

### 공격 쪽 명령 기록

kali에서 학습자가 실행한 명령은 이렇게 기록됩니다.

1. kali의 auditd가 학습자 계정(`kali`)의 `execve`를 남깁니다. 학습자는 auid로 가립니다. 웹 터미널은
   `sudo -i -u kali`로 들어오고 `pam_loginuid`가 auid를 정합니다.
2. rsyslog가 기록을 곧바로 infra의 log-server(라우터 주소 514/tcp)로 보냅니다. collector를 거쳐
   `commands-<slot>` 인덱스에 쌓입니다.
3. `telemetry/command_log.py`가 그 인덱스를 읽습니다. kali에 남은 파일은 읽지 않습니다.
4. `sandbox/attacker.py`가 fork와 `execve` 기록으로 프로세스 계보를 잇습니다. 학습자 세션에서 성공한
   `execve`를 프로그램마다 한 줄로 셉니다.

입력한 줄의 경계는 셸이 남기는 표시로 압니다.

- kali와 root의 bash는 프롬프트를 그릴 때(`PROMPT_COMMAND`)와 입력한 줄을 실행하기 직전(`PS0`)에
  `command-mark idle|typed <셸 pid>`를 실행합니다.
- 두 변수와 `command_idle` 함수는 readonly라 학습자가 지우거나 바꿀 수 없습니다.
- auditd가 남기는 키는 셋입니다. 이 표시 실행은 `mark`, 학습자 프로세스의 fork(`clone`)는 `forks`, 셸이
  작업마다 프로세스 그룹을 정하는 `setpgid`는 `groups`입니다.
- 한 줄에 입력한 명령을 이어 보일 때, 같은 프로세스 그룹(셸의 작업 하나)의 프로그램은 ` | `로, 다른 작업은
  `; `로 잇습니다.
- `groups` 기록이 없는 옛 기록에서는 뒤 프로그램의 fork가 앞 프로그램의 실행보다 먼저면 파이프로 봅니다.

세지 않는 것은 다섯 가지입니다.

1. 표시를 남기는 셸의 시작 과정(그 셸의 첫 표시 전)에 셸 자신이 실행한 `bash`, `env`와, Kali 로그인
   스크립트가 늘 실행하는 프로그램(`id -u`, `locale`, `tput setaf 1`, `dircolors -b` 등 `LOGIN_START`)
2. 앞 프로그램이 인자로 받은 명령을 그대로 실행한 것(`sudo nmap -sV` 안의 `nmap -sV`)
3. `/usr/`, `/bin/` 같은 시스템 경로의 셸 스크립트가 띄운 프로그램(`nmap` 래퍼가 부르는 `id -u`)
4. PAM이 부르는 `unix_chkpwd`
5. systemd 사용자 관리자(`systemd --user`)의 세션

그 밖에는 모두 기록됩니다. 하위 셸 `( … )`, `bash -c '…'`, 학습자가 쓴 스크립트, ssh 명령줄로 넘긴 명령,
표시를 남기지 않는 셸(`zsh`, `bash --norc`, `exec sh`)에서 실행한 프로그램도 들어갑니다.

- 한 번도 표시를 남기지 않은 세션(ssh 명령줄 실행 같은 비대화형 세션)과, 표시를 남기지 않는 대화형 셸이
  시작된 시각은 복기 화면에 `commands.unmarked`(세션, 시각)로 나옵니다.
- 학습자가 시작 파일(`~/.bashrc`)을 고쳐도, 첫 표시 전에 빠지는 것은 `LOGIN_START`와 똑같은 프로그램뿐입니다.
- `sudo -i`나 `sudo su` 뒤의 root 셸도 auid가 학습자 그대로라 같은 방식으로 기록됩니다.
- 남은 구멍은 sudo로 얻는 root 권한입니다. root는 auditd 규칙이나 `command-mark` 자체를 바꿀 수 있습니다.

프로세스와 읽기 시점은 이렇게 가립니다.

- 세션 id는 auditd의 `ses`입니다.
- slot의 kali는 다시 만들어지면 같은 세션 번호와 pid를 또 씁니다. 그래서 프로세스는 부팅, 세션, pid로
  구분합니다. 부팅은 커널이 부팅마다 새로 매기는 auditd 이벤트 일련번호가 크게 줄어드는 곳에서 나눕니다.
- 라운드 중 읽기는 지금까지 받은 기록을 모두 가져와 15초 전(`SETTLE`)까지 실행된 프로그램만 정합니다. 다음
  읽기는 그 시각 뒤부터 이어 갑니다. 그래서 몇 번에 나눠 읽어도 라운드가 끝난 뒤 한 번에 읽은 것과 같은 줄이
  나옵니다.
- 30초마다 도는 `command-heartbeat`의 실행 기록이 90초 넘게 끊기면, 복기 화면에 `commands.stopped`(기록 중단,
  시작과 재개 시각)를 남깁니다.
- 학습자는 sudo로 auditd나 rsyslog를 멈출 수 있습니다. 그래서 기록은 `command.run` 이벤트에만 쓰고 점수
  근거로 쓰지 않습니다.

### 방어 API와 룰 테스트

- WAF는 라운드 시작 때 이미지 그대로의 파일에서 시작합니다. `sandbox.crs.stock`이 `crs-setup.conf`는 WAF의
  `crs-setup.conf.example`(이미지를 구울 때 복사한 원본)로, 나머지 파일은 빈 파일로 돌려주고, posture가 적은 파일만
  그 위에 덮습니다. 그리고 DetectionOnly입니다(`sandbox.crs.detection_only`가 `crs-setup.conf`에
  `SecRuleEngine DetectionOnly`를 덧붙임). posture가 `SecRuleEngine`을 적으면 그 모드를 따릅니다. `GET defence/waf/`는
  지금 모드를 `rule_engine`(`On`, `Off`, `DetectionOnly`)으로 돌려주고, 방어자가 `SecRuleEngine On`을 적어 테스트를 통과하면
  막기 시작합니다.
- IDS 룰은 단독 센서를 다루듯 센서에서 고칩니다(2026-11-22 결정). API와 콘솔에는 IDS 룰을 쓰는 경로가 없고,
  `GET ids/rules/`는 센서가 지금 돌리는 룰 파일, 마지막 버전, 그 파일이 마지막 버전과 같은지(`recorded`)를 돌려줍니다.
  `ids/rules/test/`(probes로 테스트)와 버전 이력은 그대로 있습니다.
- WAF는 `files`(파일 경로 → 파일 전체 텍스트)를 받습니다. 방어 쪽이 고치는 WAF 파일은
  `crs-setup.conf`, `REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf`, `RESPONSE-999-EXCLUSION-RULES-AFTER-CRS.conf`,
  `/etc/nginx/defence/`의 `http.conf`(http 블록), `board.com.conf`, `corp.com.conf`(각 server 블록)입니다.
  `log_format`, `access_log`, 요청 마커, 감사 로그는 읽기 전용인 `conf.d/sites.conf`와 `modsecurity.conf`에
  있고, 방어 파일 어느 줄 어느 자리에든 `access_log`, `log_format`, `error_log`, `open_log_file_cache`, `SecAudit*`, `ctl:audit*`가
  있으면 거부합니다. 클라이언트 주소도 측정이라 `set_real_ip_from`, `real_ip_header`, `real_ip_recursive`도 거부합니다.
  검사하지 않은 파일을 불러올 수 있는 nginx `include`와 ModSecurity `Include`, `IncludeOptional`도 거부합니다.
  콘솔에서 적용할 때는 보낸 파일만이 아니라 함께 다시 불러올 지금 파일도 검사하고, 룰 테스트의 scratch도 그렇게
  합니다. 터미널의 reload 래퍼(`deploy/roles/waf/nginx`)도 같은 검사를 스냅샷에 돌려 걸리면 `nginx -t`와 reload 전에
  멈추고, `sudo nginx -t`, `-T`도 지금 파일에 같은 검사를 돌립니다. 센서의 래퍼(`deploy/roles/infra/suricatasc`)도
  `config: logging` 검사를 스냅샷에 돌려 걸리면 불러오기 전에 멈춥니다.
- 룰 테스트를 통과해야 반영됩니다(2026-11-22 결정). 테스트는 엔진이 받아들이고(WAF 임시 설정의 `nginx -t`, IDS
  `suricata -T`) 라운드의 정상 케이스를 빠짐없이 시험해 WAF가 막은 것(아래 WAF 항목의 정의)도, IDS가 경보를 낸 것도 없어야
  통과입니다(`passed`, 걸린 케이스는 `failed_benign`). WAF 테스트는 고객 주소를 `deny`하는 파일도 통과시키지 않습니다
  (`denied_customers`). 사람 방어자의 라운드에서는 `failed_benign`이나 `denied_customers`가 있는 테스트가 실수 한 번으로
  세어지고(`training/defence/mistakes.py`, `defence.mistake`, 방어 상태의 `mistakes`), 세 번째 실수로 라운드는 방어 실패
  (`defender_failed`)로 끝납니다. 크롤러와 스캐너 주소를 막는 것은 세지 않습니다. AI 방어자는 같은 거부를 받지만 세지 않습니다. probes가 없어 시험하지 못한 정상 케이스가 하나라도 있거나 시험한
  정상 케이스가 없으면 통과하지 못합니다(`untested_benign`). 통과하면 `ruletest.permitted`가 박스가 계산하는 해시를
  `sandbox.crs.permit`, `sandbox.suricata.permit`으로 root 전용 파일 `/var/lib/cr-reloaded/waf.passed`(cr-waf)와
  `.../ids.passed`(센서 노드)에 한 줄씩 적습니다. WAF 해시는 방어 파일 여섯 개를 정해진 순서로 `sha256  경로` 줄로
  늘어놓은 것의 sha256(`crs.loaded_sha`), IDS 해시는 룰 파일의 sha256입니다. posture를 적용할 때 두 목록을 비웁니다
  (`ruletest.forget_passed`). 콘솔 적용은 지금 파일과 보낸 파일을 합친 결과가 이 라운드에서 통과한 테스트의 해시와
  같아야 받고(`409 not_tested`), 그 합친 파일 전체를 씁니다. 두 reload 래퍼는 스냅샷의 해시가 목록에 없으면 불러오지
  않고 이유를 찍고 끝납니다. 플랫폼이 직접 불러오는 것(posture, 되돌리기, probes 만들기의 DetectionOnly)은
  `crs.apply`가 reload 전에 그 해시를 목록에 넣습니다. 터미널 reload로 기록한 버전은 같은 파일로 통과한 테스트에
  묶입니다.
- 터미널에서 reload한 파일도 다음 읽기 때 같은 검사를 거칩니다. 검사 대상은 reload 때 남긴
  스냅샷입니다. 걸리면 기록하지 않고 마지막 버전 파일을 써서 reload하고 `rule.refused` 이벤트를 남깁니다. IDS는
  `config: logging`이 든 룰(그 트랜잭션의 eve 기록을 끔)이 걸리는 대상이고, 백슬래시로 여러 줄에 이어 쓴 룰도 한
  룰로 봅니다. reload하지 않고 고치기만 한 파일은 검사하지도 되돌리지도 않습니다.
- WAF 흐름: 읽기 → 검사(`nginx -t`) → probes로 테스트(통과 필수) → 쓰기 → reload → 버전 기록(파일 텍스트와 해시,
  `RuleSet.files`, `sha`, `source`). nginx가 거부하면 이전 파일로 되돌립니다. IDS는 라운드 시작 때 posture의 룰만
  플랫폼이 쓰고(센서마다 차례로, 하나라도 거부하면 앞서 쓴 센서를 되돌림), 그 뒤로는 터미널 reload로만 바뀝니다.
- `check/`(WAF만): `sandbox.crs.refusals`와 임시 설정의 `nginx -t`(오류는 파일 경로와 줄로 돌려줌).
- `test/`: 라운드의 probe 케이스와 그 워게임의 정상 HTTP 케이스 전부를 probes로 돌립니다. 실제 대상, 실제 센서,
  라운드의 알림은 건드리지 않습니다. WAF 테스트는 여기에 이 라운드의 공격 행동이 지금까지 보낸 요청
  (`rules.attack_requests`: 쏜 케이스는 그 probes, 자유 요청과 사이트 패널 요청은 플랫폼이 남긴 method, host, path, query,
  header, body)을 테스트마다 새로 만든 마커(`replay-<test>-<무작위>`)로 더해 보내고, 행동마다 막혔는지를 원래 행동의
  마커로 테스트 결과의 `actions`에 남깁니다. 방어자가 access log에서 본 실제 마커에 건 룰은 다시 보낸 요청을 막지
  못합니다. 이 목록은
  방어 쪽 API에 내보내지 않습니다(알림이 없던 공격까지 드러나므로). 도구 실행과 명령은 다시 보낼 수 없어 빠집니다.
  - IDS: 센서 노드에서 같은 고정 이미지와 `suricata.yaml`로 케이스 pcap을 모은 폴더에 `suricata -r`을 한 번 돌리고,
    `/var/log/suricata` 밖의 임시 `eve.json`에서 알림마다 `pcap_filename`으로 케이스를 가립니다.
  - WAF: cr-waf에 따로 띄운 nginx 마스터(자기 prefix, `127.0.0.1`의 임시 포트, 자기 audit log)가 loopback의
    `probe-upstream.py`를 upstream으로 씁니다. stub이 응답할 때까지 기다린 뒤, probes의 요청 전부를 순서대로
    `curl` 하나(`--config`, 요청마다 `next`)로 SSH 한 번에 보내고 임시 audit log를 읽은 뒤 내립니다. 임시 nginx는
    `X-Upstream-Status` 헤더를 붙이고, 400이나 403이면서 upstream이 같은 상태로 답하지 않은 요청만 WAF가 막은 것으로 셉니다.
    probes에 담긴 사이트 자체의 403은 막음이 아닙니다(2026-11-30 결정).
  - WAF에서 도구 케이스는 `untested: tool_case`, probes가 없는 케이스는 `untested: not_recorded`입니다.
    도구 케이스의 probes는 pcap뿐이고 `<case>.request.json`이 없어, WAF 테스트가 보낼 요청이 없습니다.
  - 결과는 `domain.verdicts`가 마커로 알림을 묶어 케이스마다 `alerted`(알림이 났는지), `refused`(WAF가 막았는지,
    IDS는 `null`), `corroborated`(`expect`를 통과했는지)를 냅니다. TP, FP, FN, TN 같은 분류나 합계는 없습니다.
    `against_applied`는 적용된 버전의 테스트 결과와 비교해 WAF의 막음이나 IDS의 알림이 바뀐 케이스를 `was`, `now`로 냅니다.
  - 할당과 엔진마다 한 번에 하나만 돌고, 두 번째는 `409 test_busy`입니다.
- `apply/`(WAF만): `base_version`이 최신이 아니면 `409 stale_version`. 같은 파일로 통과한 테스트가 없으면
  `409 not_tested`이고, 있으면 그 테스트를 붙여 `same_as_tested`로 기록합니다.
- `GET waf/terminal/`: cr-waf 관리 주소로 가는 점프 권한, 계정 `analyst`. 방어 파일만 쓸 수 있고 `sudo nginx -t`,
  `-T`, `-s reload`, `systemctl reload nginx`만 root로 돌리며, 네트워크는 loopback만 닿습니다(`curl`로 WAF를 거쳐
  사이트를 시험).
- `GET ids/terminal/`: 첫 센서가 있는 노드(cr-infra) 관리 주소로 가는 두 번째 점프 권한, 계정 `analyst`(키 이름
  `cr-session-<player>-ids`). 토폴로지의 `cr-ids`가 적은 룰 파일만 쓸 수 있고 eve 로그는 `adm`으로 읽으며,
  `sudo suricata -T`와 토폴로지의 reload 명령(`suricatasc -c reload-rules`)만 root로 돌립니다. 라우터 파일, 고객
  프로그램과 기록, docker, `nft`에는 닿지 않고 네트워크는 `127.0.0.0/8`과 `::1`만 닿습니다. 이 박스의 로그 중계가
  자기 주소의 514번에서 받은 로그를 WAF 로그로 넘기기 때문에, 자기 주소로 가는 패킷(이것도 `lo`로 나갑니다)도 막습니다.
- 두 권한 모두 라운드가 끝나면 회수하고,
  `sandbox.jump.end_account`가 그 박스의 `analyst` crontab과 `at` 작업을 지우고 linger를 끄고 로그인 세션을 끝낸 뒤
  남은 프로세스를 모두 죽입니다. `nohup`, cron, `at`, `systemd --user`로 띄운 것이 다음 라운드까지 남지 않습니다.
- 터미널에서 reload한 내용은 다음 요청의 읽기(`training.defence.rules.record_terminal_reload`)에서 기록됩니다.
  `analyst`가 sudo로 돌리는 reload는 래퍼(WAF는 `/usr/local/sbin/nginx`, 센서는 `/usr/local/bin/suricatasc`)를
  거치고, 래퍼는 불러올 파일을 `analyst`가 쓸 수 없는 root 0700 폴더(`/var/lib/cr-reloaded/waf`, `.../ids`)에
  복사하고, 그 복사본을 root만 쓸 수 있는 새 파일로 원래 경로에 깐 뒤 reload합니다. 성공하면 그 시각(`at`)을
  남기고, 그다음에야 `analyst`에게 쓰기 권한을 돌려줍니다. 그래서 엔진이 읽는 것은 스냅샷과 똑같고, reload 도중의
  쓰기는 거부되며, 미리 열어 둔 파일 디스크립터로 쓴 내용은 갈아 끼워진 옛 파일에 들어갈 뿐입니다. 래퍼는
  INT, TERM, HUP을 무시하고 `flock`으로 한 번에 하나만 돌며 `mktemp -d`로 만든 자기 폴더에서 준비합니다. 플랫폼은 이 스냅샷을 읽어,
  시각이 마지막 버전에 남긴 시각(`RuleSet.reloaded`)과 다르고 내용이 다르면 `source: terminal`인 새 버전으로
  기록합니다. 그래서 reload한 뒤 다음 읽기 전에 파일을 또 고쳐도, 기록되는 것은 reload한 내용이고 고친 파일은
  그대로 둡니다. 고치기만 하고 reload하지 않은 것은 돌고 있지 않으므로 기록하지 않습니다.
  `GET waf/`와 `GET ids/rules/`의 `recorded`가 지금 파일이 마지막 버전과 같은지 알려 줍니다. `GET waf/`의
  `tested`는 지금 디스크에 있는 파일을 통과시킨 이번 라운드 룰 테스트 번호이고, 없으면 null입니다. 터미널에서 고친
  파일은 `POST waf/test/`에 `files: {}`를 보내면 디스크에 있는 내용으로 테스트되고, 통과하면 터미널 reload가 받아들여집니다. 라운드 시작 때
  posture에 WAF 파일이나 IDS 룰이 없으면 지금 파일을 `source: setup`인 1번 버전으로 기록합니다.

## 점수

`training.round.lifecycle.score(round)`가 양쪽 기록을 모아 `scoring.score.score(...)`를 부르는 함수 하나뿐입니다.
`scoring/`에는 view가 없고, 점수 API는 `training/round/views.py`에 있습니다.

```
{pending,
 objectives:{lost:[{key, name, difficulty, detected, responded, response_seconds, attributed_marker, penalty, window_actions, window_origins}],
             kept:[{key, name, difficulty}], weighted},
 free_actions:{by_origin:[{ip, actions, alerts, refused, requests, alerted_requests, rule_refused, denied, limited}]}}
```

- `penalty: true`인 잃은 목표는 게임 규칙으로 잃은 것입니다. 방어 실패(`defender_failed`)로
  끝난 라운드에서 남은 목표를 모두 대응 없이 잃은 것으로 세며(`scoring.losses.penalise_kept`), 귀속(`attributed_marker`)이
  없고 난이도만큼 한 번 셉니다.
- `objectives`: 대상의 정답 데이터로만 정합니다(`penalty` 손실은 위의 예외). board는 loot가 라운드 시작 때 무작위 비밀번호로 새로 정한 뒤 읽은 해시와 정확히 같을 때, corp는
  라운드 시간 안에 바이너리 로그에 변경이 남았을 때 잃은 것입니다. 그 시각은 트랜잭션의 `original_commit_timestamp`(마이크로초)이고,
  초 단위인 `SET TIMESTAMP`는 그 값이 없을 때만 씁니다. 그 시각에 겹친 공격 행동이 없으면 `attributed_marker`는 비어 있고,
  정상 케이스는 `attributed_marker`가 되지 않습니다. 목표의 공격 행동(`domain.scoring.objectives.attack_actions`)은
  목표를 잃기 전에 공격을 보낸 출발지 모두의, 목표를 잃기 전 행동입니다(`by_origin`). 공격을 보낸 출발지는 선언된 공격
  케이스나 `expect`를 통과한 알림을 받은 행동이 있는 출발지이고, 하나도 없으면 그 전에 행동이 있는 공격자 출발지
  모두입니다. corp 손실에 그 시각에 겹친 행동이 있으면 저장된 `earliest`, `latest` 구간의 행동만 봅니다. board 손실과
  겹친 행동이 없는 corp 손실은 `earliest`, `latest`를 비워 둡니다(2026-12-03 전에 저장한 행은 2분 구간이 남아 있어 corp는 그 구간을 쓰고, board는
  그 값을 보지 않습니다). `detected`는 그 공격 행동 가운데 하나라도 `expect`를
  통과한 알림을 받았는지, `responded`는 목표를 잃기 전에 그 행동들의 출발지가 소진됐거나(`Origin.spent_by`가
  `deny`, `limit_req`) 첫 알림 뒤에(알림이 없으면 첫 행동 뒤에) 콘솔이나 터미널로 올라간 WAF 버전(`RuleSet`, `setup`
  제외) 가운데, 붙은 통과 테스트가 그 행동들의 요청을 다시 보내 공격 요청을 막은 것이 있는지입니다
  (`domain.scoring.objectives.refused_the_attack`, `ResponseRecord.replayed`, `refused`). 공격 요청은 다시 보낸 행동
  가운데 알림을 받은 것 전부이고, 알림을 받은 것이 없으면 케이스로 쏜 공격 전부입니다. 둘 다 없으면(자유 요청만
  있으면) 하나라도 막으면 됩니다. 알림 없는 평범한 요청이 통과했다고 대응이 사라지지 않습니다. IDS 버전은 알리기만 하므로
  대응이 아닙니다. `lifecycle.responses`가 이 둘을 `ResponseRecord`로 모읍니다. `weighted`는 잃은 목표의 난이도(`difficulty`) 합입니다.
  `difficulty`와 `weighted`는 플랫폼 안에서만 씁니다. 학습자 화면에는 난이도와 합이 없고(2026-12-03), 스태프 워게임 목록만 목표의 난이도를 보여 줍니다. `response_seconds`는 목표의 첫 공격 행동부터 첫 대응까지 걸린 시간을 초 단위로 올림한 정수이고 가장 작은 값은 1입니다(대응이 첫 행동보다 먼저 있었어도 1).
  대응이 없으면 비어 있습니다. `ObjectiveLoss.seen`과 방어 상태의 `seen`은 `detected`를 그대로 담습니다.
- `window_actions`: 그 목표의 공격 행동 수, `window_origins`: 그 행동들의 출발지(`penalty` 손실은 0과 빈 목록, 이 값이
  생기기 전에 저장된 점수는 null). 콘솔은 이 두 값을 쓰지 않습니다. 복기 타임라인은 판정 대기 동안 목표 행에 탐지와 대응 O/X 대신 판정 대기라고 씁니다.
- `free_actions`: 자유 행동을 출발지별로.
- 케이스마다 TP, FP, FN, TN으로 나누는 점수는 없습니다(2026-11-29). 정상 케이스는 룰 테스트의 통과 조건으로만 씁니다.
- 출발지 요청: WAF 접근 로그에서 라운드 시작부터 끝까지 이 라운드의 공격 출발지(현재 출발지와 소진된 출발지 모두, `Origin` 행)에서 온
  요청 가운데 플랫폼이 보낸 행동의 마커가 없는 줄은 그 공격자의 행동입니다(`telemetry/waf_log.origin_requests`,
  `elastic.access_record`의 `host`는 nginx `vhost`). SOCKS나 VPN 터널로 보낸 요청과 kali 셸의 `curl`이 여기에 들어갑니다.
  `training/attack/actions.actions`가 한 줄마다 `origin_request` 행동(마커 `log:<문서 id>`, 시각 상관)을 덧붙이고,
  선언된 케이스가 아니므로 `free_actions`로만 셉니다. 그 출발지가 목표의 공격 출발지면(위) 목표의 공격 행동에 들어가고,
  그 출발지를 목표를 잃기 전에 소진하면 대응 O입니다. 점수는 판정 때 접근
  로그를 읽으므로 로그가 늦게 들어와도 됩니다. loot 제출과 corp 변경 관찰은 DB의 행동만 봅니다.
  WAF 룰 테스트(`training/defence/rules.attack_requests`)는 이 요청을 자유 요청으로 함께 다시 보냅니다. 같은
  `(method, host, path)` 줄은 한 번만 보내고 결과를 그 줄의 마커 모두에 붙입니다. 접근 로그에는 헤더와 본문이 없으므로
  본문 없이 보내고 POST, PUT, PATCH는 `body_missing`으로 표시하며, 그 줄은 테스트의 `actions`에 넣지 않아 버전 대응의
  근거가 되지 않습니다. URI가 있는 알림은 요청 대상이 로그의 요청 대상과 같은 출발지 요청에만 붙습니다.
- 플레이어는 라운드가 끝난 뒤에만 읽습니다(진행 중은 `409 round_running`). `?correlation=marker|window`는 스태프만 씁니다.
  `pending`은 늦은 판정(`Round.judged_at`)이 끝나기 전까지 참입니다.

## 출발지 IP 소진

`training/attack/origins.py`가 맡습니다. 라운드의 출발지는 `Origin` 행(`spent_at`, `spent_by`)입니다.

- 소진 판정은 WAF nginx 오류 로그입니다. `log-shipper.conf`가 `/var/log/nginx/error.log`를 Tag `nginx-error`로
  보내고, filebeat가 `message`를 `error.message`로 옮겨 모듈 `nginx_error`로 넣습니다. 라운드에 API 요청이 올 때
  `telemetry.elastic.error_events`가 읽고 `telemetry.waf_log.refusal_in`이 `access forbidden by rule, client: <ip>`
  (`deny`)와 `limiting requests, excess: ... by zone "<zone>", client: <ip>`(`limit_req`)를 골라냅니다.
  dry run 줄, `delaying request`, ModSecurity의 403 줄은 고르지 않습니다.
- ModSecurity-nginx는 rewrite와 preaccess 단계에서 요청을 막고, nginx `deny`는 그 뒤 access 단계에서 돕니다.
  그래서 CRS가 먼저 막은 요청은 `deny`에 닿지 않아 `access forbidden by rule` 줄이 남지 않았습니다.
  `sites.conf`의 각 server는 `error_page 403 = @refused;`로 CRS의 403을 `location @refused`
  (`try_files /cr-refused =403;`)로 넘기고, 이 내부 이동에서 server 단계의 `deny`, `limit_req`가 다시 돌아
  deny된 출발지면 그 줄을 남깁니다. 응답은 그대로 403이고 감사 로그(알림)도 한 번만 남습니다. location 안에만 쓴
  `deny`는 `@refused`가 물려받지 않습니다.
- `limit_req` 하한은 `domain.traffic.limit_floor`입니다. `traffic.yaml`의 `users`, `origins` 가중치, `rate`(없으면
  초당 1건)로 가장 바쁜 고객 출발지의 분당 요청 수를 구하고 두 배를 합니다. `training.content.problems.snapshot`이 라운드 설정에
  `limit_floor_rpm`으로 넣습니다. `limit_req` 줄이 나오면 `training.attack.origins.zones_at`이 그 줄의 시각에
  적용돼 있던 WAF 버전(`RuleSet`, 시각은 `RuleSet.took_effect`: 기록된 reload 시각과 저장 시각 중 이른 쪽, reload 시각이 없으면 저장 시각)을
  고르고 `sandbox.crs.limit_zones_in`이 그 버전 파일에서 `limit_req_zone`의 `rate`와 키를 읽습니다. 읽는 시점의 실행 중
  설정은 보지 않습니다. 키에 `$binary_remote_addr`나 `$remote_addr`가 없는 zone은 모든 클라이언트가 나눠 쓰므로
  하한이 있든 없든 소진하지 않고 방어 쪽에 `limit.shared_key`를 한 번 남깁니다. zone의 rate가 하한보다 낮으면
  소진하지 않고 방어 쪽에 `limit.below_floor`를 한 번 남깁니다. 하한이 있을 때 그 버전이 선언하지 않은 zone도
  소진하지 않습니다.
- 출발지는 WAF에서 셉니다. Suricata는 WAF 뒤에 있어 출발지가 WAF이고, WAF가 거부한 요청을 보지 못하기 때문입니다.
- 출발지가 소진되면 `sandbox.edge.spend`가 그 주소를 `spent` 집합에 넣고 conntrack을 지웁니다. `edge.nft`에서 이
  drop 규칙은 established 허용보다 앞에 있어야 열린 연결도 끊깁니다. 이어서 그 출발지의 도구 실행을 멈추고
  (`stopped_by: origin_spent`) 다음 출발지로 바꿉니다.
- 고객 요청은 kali를 거치지 않고 infra VM에서 나갑니다. infra는 고객 주소를 dummy 링크 `customers`에 /32로 들고,
  DMZ 포트로 WAF 앞단에 바로 보냅니다. 에지를 거치지 않으므로 고객 주소는 `pool`에도 `spent`에도 들어가지
  않고, kali가 고객 주소를 붙여 보내면 `pool` 밖 주소라 에지에서 버려집니다.
- 라운드를 시작할 때 `sandbox.edge.restart`가 `pool`과 `spent`를 비우고 새 라운드의 주소로 다시 채웁니다. slot은
  할당을 반납할 때만 다시 만들어지므로, 그러지 않으면 같은 할당의 다음 라운드가 앞 라운드에서 소진된 출발지를
  물려받습니다. 라운드 중에는 다시 채우지 않습니다.
- 라운드가 끝나면 `training.attack.origins.close_edge`가 두 집합을 비웁니다. 오류 로그는 라운드 중에만 읽으므로, 비우지 않으면 kali에
  남겨 둔 프로세스가 라운드 사이에 대상을 칠 수 있습니다.
- `pool` 밖 주소도 established 허용보다 앞에서 버립니다. kali의 인터넷 포트는 모든 주소를 허용(`0.0.0.0/0`
  allowed address pair)하고 학습자는 sudo가 있으므로, 이 규칙이 없으면 출발지 서브넷의 안 쓰는 주소를 붙여
  보낸 요청은 막혀도 소진되지 않습니다.
- 그래서 출발지 서브넷에서 나가는 요청은 모두 `pool`에 든 주소로 나갑니다. 케이스, 도구, 요청, 공격 쪽 사이트
  패널은 `origins.wearing`으로 출발지를 입고(라운드에 출발지가 없으면 `pool`부터 채움; 행동에 적는 출발지는 kali가 지금 입은 것, 곧 마지막 `origin.switched`의 IP이고 없으면 첫 출발지라서, 소진된 뒤 kali가 아직 옮기지 않은 사이에 보낸 행동도 실제로 나간 IP로 적힘), 터미널도 권한을 주기 전에
  같은 식으로 채웁니다. 고객과 방어 쪽 사이트 패널은 infra에서 고객 주소로 보내고, 라운드가 없는 probe 할당은 케이스마다
  입은 출발지를 `sandbox.edge.admit`으로 넣습니다.

## 이벤트

`telemetry/events.py`가 종류마다 본문 스키마와 보는 쪽을 정합니다.

| 종류 | 보는 쪽 |
|---|---|
| `round.starting`(시작 준비에 들어감, 시작을 누른 시각을 담음), `round.started`, `round.ending`(끝내기 시작, 이유를 담음), `round.ended`, `round.judged`, `player.joined` | 양쪽 |
| `action.sent`, `tool.started`, `tool.ended`, `command.run`, `commands.stopped`, `commands.unmarked`, `origin.spent`, `origin.switched`, `origins.spent` | 공격, 스태프 |
| `alert.seen`, `rule.tested`, `rule.applied`, `rule.refused`, `limit.below_floor`, `limit.shared_key`, `defence.mistake`, `origin.refused`(deny나 limit_req로 공격자 IP 하나를 막음) | 방어, 스태프 |
| `objective.lost` | 양쪽(누구 행동인지는 스태프만, 방어 실패로 잃은 것은 `penalty: true`) |

점수와 판정은 행(`Action`, `Detection`, `ObjectiveLoss`, `RuleTest`, `RuleSet`)을 읽습니다. 이벤트는 피드로만 씁니다.

## 레슨

레슨은 다시 만들 예정입니다. 기존 레슨의 단계, 판정, 진도, 힌트, API와 화면은 지웠고,
`platform/training/lessons/`는 모델 없는 빈 패키지로 자리만 남겼습니다.

## 봇

`bots/`는 `/api/`의 클라이언트입니다. 서버는 봇 자리를 사람 자리와 똑같이 다룹니다. 자세한 규칙은
[bots/README.md](../bots/README.md)에 있습니다.

### 봇이 API를 부르는 방식

- `tools.py`가 커밋된 스키마에서 쪽별 도구 명세와 `shell`을 만듭니다. 도구는 자기 쪽 동작, 라운드 읽기, 할당
  하트비트입니다. 상대 쪽 동작, 스태프 전용 `correlation`, 사람용 `defence_kibana`는 빠집니다.
- `calls.py`가 도구 명세로 인자를 검사한 뒤 `rest.py`로 한 번 호출합니다.
- `rest.py`는 스키마의 `operationId`에서 메서드, 경로, 쿼리를 찾아 보냅니다. 생성 클라이언트는 없습니다. 상대 쪽
  도구는 보내기 전에 거부합니다.
- `play.py`의 턴 루프에 `provider.py` 인터페이스로 모델을 붙입니다.
- `shell`은 사람 플레이어와 같은 셸입니다. `attack_terminal`이나 `defence_waf_terminal`이 주는 SSH 권한으로 점프
  호스트를 거쳐, 공격 박스나 WAF(`analyst`)에서 명령 하나를 실행합니다(`shell.py`).
- 방어 봇에는 `ids_shell`도 있습니다. `defence_ids_terminal`로 센서 호스트(`analyst`)에서 실행합니다. IDS 룰은
  이것으로만 바꿉니다.
- 룰 테스트는 몇 분 걸려 Claude Code의 명령 제한(120초)을 넘깁니다. 그래서 CLI의 `defence_waf_test`와
  `defence_ids_test`는 테스트를 분리된 프로세스(`bots.cli finish-test`)에 맡기고 곧바로 작업 번호를 돌려줍니다.
  봇은 `defence_waf_test_result --job <번호>`를 `sleep`을 두고 되풀이해 결과를 받습니다.

### 누가 봇 자리를 만들고 띄우나

- 승인된 계정은 누구나 `{step}` 자리(난이도로 만든 봇 자리)가 있는 봇 라운드를 엽니다(DECISIONS 2026-12-03).
  이 자리는 플랫폼이 띄웁니다.
- `{name}` 자리(토큰을 한 번 돌려주는 외부 드라이버)는 스태프만 만듭니다.
- 라운드가 시작되면 `training/round/bot_runs.py`가 봇 자리마다 `BotRun`을 만듭니다.
- 실행기가 `bot_run_claim`(태그 `bots`, 실행기 키 `IsLauncher`)으로 실행을 가져갑니다. 이때 플레이어 토큰, 모델,
  속도, 허용 동작을 받고, 공격이면 카드도 받습니다.
- 실행기는 `bot_run_report`로 메모를, `bot_run_finish`로 종료를 알립니다.
- 속도와 허용 동작은 실행기의 프록시가 겁니다.

### 실행기(compose 서비스 `bots`)

- 실행기는 `bots/launcher.py`, 이미지는 `cr-bots`입니다. 이미지에는 `bots/`와 `openapi/schema.yaml`만 있습니다.
- 실행마다 `127.0.0.1`에 `relay.py`를 띄우고, 그 뒤에 Claude Code를 print 모드(stream-json 입력)로 실행합니다.
- 자식은 relay 주소와 실행 키만 받습니다. 플레이어 토큰은 relay만 쥡니다.
- relay는 플랫폼에 닿기 전에 거부합니다. 속도를 넘긴 호출은 `429 pace_limited`, 난이도가 주지 않는 동작이나
  케이스는 `403 not_at_this_step`입니다.
- 실행기는 플랫폼을 compose 이름 `http://platform:8000`으로 부릅니다. 그래서 플랫폼 stack이
  `DJANGO_ALLOWED_HOSTS`에 `platform`을 넣습니다.
- nginx는 세션 쿠키 없이 Bearer 헤더로 온 요청을 그 헤더로 묶습니다(`api_client`). 봇 자리마다 사람 세션처럼
  따로 셉니다.

### 실행이 끝나는 때

- 공격 봇은 첫 메시지 하나를 받고 입력이 닫힙니다. 턴이 끝나면 실행도 끝납니다.
- 방어 봇은 라운드가 끝날 때까지 세션을 그대로 둡니다. 턴이 끝나도 실행은 이어집니다.
- 실행기는 난이도의 `watch_s`(1~3단계 75, 30, 10초)마다 플레이어 토큰으로 `defence_state`, `defence_alerts`,
  `defence_traffic`를 커서를 이어 읽습니다. 새 알림, 거부, 처음 보는 출발지 주소, 단계 변화가 있으면 그것을 담은
  메시지를 하나 더 보냅니다(`watch.py`). 알림과 주소는 20개까지 보이고 나머지는 개수만 보입니다.
- 단계가 `ended`가 되면 `round_score`를 읽으라는 마지막 메시지를 보내고 입력을 닫습니다. 그 확인의 알림과 트래픽
  읽기가 실패해도 그렇게 합니다.
- `defence_state`가 `401`(실행 토큰 폐기)로 답하면 바로 입력을 닫습니다.
- 난이도의 턴 수(메시지를 합쳐 셈)나 예산을 다 써도 끝납니다.

### 자식 프로세스의 제한

- 자식은 실행마다 빈 작업 디렉터리와 자기 설정 디렉터리에서 돕니다. `--safe-mode`이고 설정 소스가 없습니다.
- 비밀을 못 읽는 별도 uid(`bot0`..`bot7`)로 실행됩니다.
- 도구는 둘입니다. Bash는 `python -m bots.cli`와 `sleep`만 허용합니다. Write는 작업 디렉터리 최상위의 `.json`만
  허용합니다(`Edit(/*.json)`).
- 명령줄 설정은 `bashOutputMaxChars` 128000 하나입니다. 기본값 30,000자를 넘는 응답(`defence_waf`는 약 42 KB)은
  파일로 빠지는데, 자식은 파일을 읽는 명령이 모두 막혀 있어 그 파일을 열지 못하기 때문입니다.
- 따옴표가 든 인자는 명령줄에 쓰지 않습니다. Write로 `call.json`에 적은 뒤
  `python -m bots.cli <도구> --json-file call.json`으로 넘깁니다.

## range

할당마다 range 하나(Heat stack `cr-slot-N`: VM kali, waf, infra, target과 LAN 다섯 개)를 쓰고, 워게임별
pool에 미리 띄워 둡니다. 네트워크 구성, 주소, 로그 경로는 `README.md`의 "구성"에, 이미지 굽기는
`docs/OPENSTACK.md` §3.6에, 그동안 다시 구운 이미지마다 바뀐 파일과 그 점검은 §3.7~§3.10에 있습니다. 아래는 역할 이미지의 파일 가운데 플랫폼
동작과 맞물리는 것입니다.

- `deploy/roles/infra/edge.nft`: `pool`, `spent` 집합과 established 허용보다 앞선 `spent` drop 규칙. `slot-boot`가
  테이블을 다시 읽으면 집합이 비고, 라운드 중에는 아무도 다시 채우지 않으므로 다음 라운드 시작까지 kali에서
  대상에 닿지 않습니다. infra 이미지에는
  `conntrack`, `tcpdump`(probes 만들기), 오프라인 룰 테스트의 임시 폴더 `/var/lib/cr-ruletest`가 더해집니다.
- `deploy/roles/waf/sites.conf`: 두 vhost의 `$refused` 맵(400, 403) 하나와 모든 요청의 JSON 접근 로그
  `/var/log/nginx/access.json`(`client_ip`, `status`, `refused`, `request_id` 등). `request_id`는 마커 모양(`^[A-Za-z0-9._:-]{1,128}$`)일 때만 남기고 아니면 비웁니다. 헤더를 부풀리거나 여러 번 넣어 줄이 64 KiB를 넘기면 `client_ip`가 사라지기 때문입니다.
  같은 파일이 오류 로그 `error_log /var/log/nginx/error.log warn;`을 정합니다.
  각 server는 403을 `location @refused`로 넘겨, CRS가 막은 요청도 방어 파일의 `deny`를 거치게 합니다(위 "출발지 IP 소진").
  각 server 블록의 `listen`은 `/etc/nginx/slot/<워게임>.listen`에서 읽고, WAF의 `slot-boot`가 `/etc/slot.env`의
  `WARGAMES`(그 stack의 워게임)에만 `default_server`를 붙입니다. 그래서 `Host`가 공인 IP인 요청도 그 stack의 사이트로
  가고, `board.com`, `corp.com` 이름으로 보낸 요청은 전처럼 이름으로 갈립니다. corp의 WordPress는
  `WORDPRESS_CONFIG_EXTRA`로 `WP_HOME`을 요청의 `Host`에 맞춰, 주소로 들어온 학습자를 `corp.com`으로 돌려보내지 않습니다.
  룰 테스트의 임시 인스턴스(`probe.conf`)는 board를 `default_server`로 두므로, 룰 테스트가 origin 요청을 다시 보낼 때
  어느 워게임의 이름도 아닌 `Host`(공인 IP 등)는 라운드 워게임의 이름으로 바꿔 보냅니다(`training/defence/rules.py`
  `origin_lines`). 그래야 라이브 WAF와 같은 사이트 설정이 적용됩니다.
  `log-shipper.conf`가 Tag `nginx-access`로 보내고, infra의 `log-relay.conf`가 collector로 넘기며, `deploy/filebeat/filebeat.yml`과
  `deploy/elastic/ingest-pipeline.json`이 모듈 `nginx_access`로 받습니다. 오류 로그는 Tag `nginx-error`, 모듈
  `nginx_error`입니다.
- `deploy/roles/waf/probe.conf`, `probe-upstream.py`: CRS 임시 인스턴스의 설정 틀과 loopback 스텁.
  `/usr/local/share/cr/`에 설치되고 임시 prefix는 `/var/lib/cr-crstest` 아래입니다.
- `deploy/roles/waf/analyst.sh`: 방어 쪽 계정 `analyst`. nginx와 CRS 설정과 로그(`adm` 그룹)를 읽고, 방어 파일
  여섯 개(root:analyst 0664)만 쓸 수 있으며, `sudo nginx -t`, `nginx -T`, `nginx -s reload`, `systemctl reload nginx`만
  root로 돌립니다. `nginx`는 sudo의 `secure_path`에서 먼저 찾는 래퍼 `/usr/local/sbin/nginx`이고(`deploy/roles/waf/nginx`),
  `-s reload`일 때만 방어 파일을 `/var/lib/cr-reloaded/waf`에 복사해 root 전용 파일로 원래 경로에 깔고, 측정용 설정
  검사와 통과한 테스트 목록(`/var/lib/cr-reloaded/waf.passed`) 확인을 거친 뒤 `nginx -t`와
  reload를 거쳐 master의 새 worker가 뜨면 파일을 root:analyst 0664로 돌려줍니다.
  `systemctl reload nginx`도 drop-in(`nginx-reload.conf`)으로 같은 래퍼를 부릅니다. 측정용 설정(`log_format`, `access_log`, rsyslog, 로그 전송)은 읽기 전용이고, ssh 포워딩이 막혀
  있으며 네트워크는 loopback만 닿습니다.
- `deploy/roles/infra/analyst.sh`: 센서 쪽 계정 `analyst`. `local.rules`만 ACL(`u:analyst:rw`)로 쓸 수 있습니다.
  센서 컨테이너가 시작할 때 룰 폴더 소유자를 자기 사용자로 바꾸는데(`chown -R`), ACL은 그대로 남기 때문입니다.
  root 명령은 `/usr/local/bin/suricata -T`(센서 컨테이너에서 `-T`만 돌리는 래퍼)와
  `/usr/local/bin/suricatasc -c reload-rules`뿐입니다. 이 래퍼는 reload 전에 룰 파일을 `/var/lib/cr-reloaded/ids`에
  복사하고, `config: logging` 룰이 있거나 그 해시가 통과한 테스트 목록(`/var/lib/cr-reloaded/ids.passed`)에 없으면
  불러오지 않고 멈추고, 아니면 원래 경로에 root 전용으로 깔고, reload가 끝나면 ACL을 돌려줍니다(`/var/lib/cr-reloaded`는 두 박스 모두 root 0700). `suricata.yaml`, 룰 폴더, eve 로그, rsyslog는 읽기 전용이고,
  `/usr/local/share/slot`(edge.nft, 로그 중계)과 `/var/lib/cr-ruletest`는 root 0700, 고객 홈과 프로그램 폴더는
  `cr-users` 0750입니다. nft 울타리(`/etc/nftables.conf`)는 WAF보다 좁아서 `lo`로 나가는 패킷도 목적지가
  `127.0.0.0/8`, `::1`일 때만 통과시킵니다(로그 중계가 자기 주소의 514번에 있기 때문). 이 파일에는 그 테이블만
  있어 `nftables.service`를 켜도 `slot-boot`가 읽는 edge 테이블은 그대로입니다.
- `deploy/roles/infra/`: 고객 계정 `cr-users`, `/usr/local/lib/cr-users/customers.py`, 켜지 않은 유닛
  `cr-customers.service`(플랫폼이 라운드 시작 때 켜고 끝날 때 끔). `slot-boot`가 고객 주소를 dummy 링크 `customers`에
  /32로 붙이고 사이트 이름을 `WAF_FRONT`로 `/etc/hosts`에 적습니다.
- `wargames/board/`: `set_passwords` 명령. `objectives.yaml`의 비밀값이 `rotate`로 이 명령을 선언하고, 라운드
  시작 때 `scoring.loot.rotate`가 target VM에서 돌립니다. target 이미지가 이 명령이 든 `cr-board`를 받아야 합니다.
- `deploy/roles/kali/web-proxy.py`: kali의 웹 프록시(`web-proxy.service`, `/usr/local/lib/web-proxy.py`). 역할 디렉터리의
  파일은 원본이고, `deploy/roles/infra/`의 `suricata.yaml`, `local.rules`와 `deploy/roles/target/`의
  compose 파일만 `deploy/suricata/`와 `wargames/<id>/`를 가리키는 링크입니다.

## DB

플랫폼 DB는 PostgreSQL 18.4입니다(compose 서비스 `postgres`, 컨테이너 `cr-postgres`, 볼륨 `cr_storedata`). 2026-11-25에
SQLite에서 옮겼습니다. SQLite는 파일 하나에 쓰는 쪽이 하나뿐이라 라운드 셋이 동시에 돌 때 봇 메모, 판정,
`bot_run_finish`가 30초 잠금 대기를 넘겼기 때문입니다(`docs/DECISIONS.md` 2026-11-25).

- `platform`과 `refill`이 `CR_DB_HOST=postgres`로 붙고, 비밀번호는 compose secret `store_password`에서 읽습니다.
  `cr-postgres`는 내부 네트워크 `store`에만 있고 포트를 열지 않습니다.
- 원격 장비에 ssh로 닿는 동안에는 DB 쓰기 트랜잭션을 열어 두지 않습니다. `apply_waf`, `apply_ids`와 라이브
  룰 기록은 WAF와 센서에 먼저 쓰고, 그 결과를 짧은 트랜잭션에서 버전 확인과 함께 기록합니다. 같은 라운드와 엔진의
  적용은 프로세스 안의 잠금(`training/defence/rules.py`의 `engine_held`)으로 차례를 지킵니다.
- 백업은 `bin/backup`(`pg_dump -Fc`, `backups/store-<UTC+9 시각>.pgdump`), 복원은 `bin/backup --restore`입니다.
  `bin/cloud up --replace`는 이전 VM을 백업하고 새 VM에 복원합니다. 이전 VM이 아직 SQLite면 `db-<UTC+9 시각>.sqlite3`로
  받고, 새 VM에서 `manage.py load_sqlite_store`가 PostgreSQL로 옮깁니다. 새 VM은 이전 VM 옆에 다른 stack 이름으로
  만들고, API가 응답한 뒤에 이전 stack을 지웁니다(`docs/OPENSTACK.md` §5.3). 백업은 `auth_user` 밖의 행이나 첫
  마이그레이션이 만드는 계정 하나보다 많은 계정이 있을 때만 남깁니다.
- 단위 테스트는 SQLite에서 돕니다(`CR_DB_HOST`가 비면 `cr/settings.py`가 SQLite를 고름).
- 시각은 저장소와 API에서 UTC ISO 시각입니다. 콘솔은 브라우저 시간대와 상관없이 `front/src/format.ts`(`timeZone: "Asia/Seoul"`)로
  모든 시각을 UTC+9로 보여 주고, Kibana 공간은 `sandbox/kibana.py`가 넣는 `dateFormat:tz`로 같은 시간대를 씁니다.
  터미널 출력은 도구가 찍는 그대로입니다.

## 아직 없는 것

- API에 없어서 목업과 다른 곳: 로비의 연 시각, CRS 미리 보기가 없습니다.
- range에서 아직 돌리지 않은 것(밖에서 들어오는 학습자의 UDP 등)을 포함해 남은 일은 지시 목록 `~/.cache/fsl-work/user-orders.md`에 한 번씩 적고, `docs/STATE.md`의 "Not live-verified"는 그 번호만 적습니다.
