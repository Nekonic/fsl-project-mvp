# fsl-project-mvp

사이버 공격과 방어를 실습하는 플랫폼입니다. 레드팀은 웹사이트를 공격하고, 블루팀은 WAF(ModSecurity와 OWASP CRS)와
IDS(Suricata)로 방어합니다. 공격이 성공했는지는 공격당한 사이트가 자기 DB에 남긴 기록으로 정합니다.
학습자 화면은 모두 한국어입니다. 공격이나 방어 한쪽을 AI 봇이 맡을 수 있습니다.

## 어디부터 읽을지

| 알고 싶은 것 | 문서 |
|---|---|
| 지금 클라우드에서 도는 버전과 확인한 것 | [docs/state/now.md](docs/state/now.md) |
| 점수를 어떻게 매기는지, 작업 규칙 | [CLAUDE.md](CLAUDE.md) |
| 코드 구조, 파일 지도, 용어, 라운드 흐름, API | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| OpenStack 준비, 이미지 굽기, 플랫폼 VM 운영(영어) | [docs/OPENSTACK.md](docs/OPENSTACK.md) |
| 봇이 플레이어로 들어가는 방법(영어) | [bots/README.md](bots/README.md) |
| acceptance 테스트 | [test/README.md](test/README.md) |
| 위협 모델 | [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md) |
| 겪은 문제와 해결(영어) | [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) |
| 지금 유효한 규칙과 결정 기록(영어) | [docs/DECISIONS.md](docs/DECISIONS.md) 맨 앞 |
| 지난 배포 기록(영어) | [docs/STATE.md](docs/STATE.md)의 "Past deploys" |
| 2026-11-19에 승인한 처음 설계(지금 구조와 다른 곳이 있음) | [docs/specs/2026-11-19-side-split-design.md](docs/specs/2026-11-19-side-split-design.md) |

## 무엇을 하는 제품인가

### 워게임

워게임은 공격 대상 사이트와 그 목표, 케이스(미리 정해 둔 공격 요청과 정상 요청)를 묶은 것입니다. 지금 두 개입니다.

| 워게임 | 사이트 | 구성 |
|---|---|---|
| `board` | `board.com` | Django 게시판, MySQL |
| `corp` | `corp.com` | WordPress 회사 사이트, MySQL |

### 실전 라운드

학습은 실전 라운드로 합니다. 레슨은 다시 만들 예정이고, 지금 `platform/training/lessons/`는 빈 패키지입니다.

라운드는 한 판이고, range 하나에서 돕니다. range는 VM 네 대(kali, waf, infra, target)입니다.
공격 플레이어와 방어 플레이어가 하나씩 붙고, 플레이어는 사람이거나 봇입니다.

| 매치업 | 공격 | 방어 | 라운드 내용 |
|---|---|---|---|
| `pvp` | 사람 | 사람 | 워게임의 목표와 케이스 전부. 시간 제한은 `CR_PVP_TIME_LIMIT_SECONDS`(기본 900초) |
| `def_vs_bot` | AI 공격 봇 | 사람 | 스태프가 만든 문제 |
| `atk_vs_bot` | 사람 | AI 방어 봇 | 스태프가 만든 문제 |
| `sandbox` | 사람(만든 사람) | 같은 사람 | `pvp`와 같음. 화면 이름은 샌드박스 |

- `pvp`와 `sandbox`는 문제 없이 워게임 목록에서 엽니다. 문제를 주면 `400 problem_not_allowed`입니다.
- `sandbox`는 만든 사람이 공격과 방어 자리를 모두 맡아 혼자 합니다. 학습자가 다른 계정을 넣으면 `400 creator_unseated`입니다.
- 봇 매치업은 문제가 있어야 합니다. 없으면 `400 required`입니다.

### 공격 플레이어와 방어 플레이어가 하는 일

| 쪽 | 쓰는 것 | 하는 일 |
|---|---|---|
| 공격 | Kali 터미널, 대상 사이트 창, 공격 API | 사이트를 공격하고, 빼낸 값을 loot로 제출 |
| 방어 | Kibana, WAF 터미널, IDS 터미널, 구성도, 알림 목록, 방어 API | WAF 파일과 IDS 룰을 고쳐 공격을 막음 |

- IDS 룰은 IDS 터미널에서 룰 파일을 고친 뒤 `sudo suricata -T`로 검사하고 `sudo suricatasc -c reload-rules`로 반영합니다.
  콘솔에는 IDS 룰 편집 폼이 없고, 지금 룰과 변경 이력, 룰 테스트만 있습니다.
- WAF 파일은 콘솔에서 고쳐 적용하거나, WAF 터미널에서 고친 뒤 `sudo nginx -t`, `sudo nginx -s reload`로 반영합니다.
- 라운드 내내 플랫폼이 정상 고객 트래픽을 보냅니다.

### 룰 테스트와 반영

WAF나 IDS 변경은 같은 파일로 통과한 룰 테스트가 있어야 올라갑니다. 콘솔에서도 터미널에서도 같습니다.

1. 룰 테스트는 정상 케이스와 공격 케이스의 저장된 요청(probes)과, 이 라운드에서 공격자가 지금까지 보낸 요청을 다시 보냅니다.
   WAF는 임시 인스턴스에, IDS는 센서의 오프라인 실행(`-r`)에 보냅니다.
2. 엔진이 파일을 받아들이고, 정상 케이스를 하나도 막지 않으면(WAF) 또는 정상 케이스에서 알림이 하나도 나지 않으면(IDS) 통과입니다.
3. 통과한 파일의 해시는 WAF VM과 인프라 VM의 root 전용 파일 `/var/lib/cr-reloaded/<waf|ids>.passed`에 적힙니다.
   라운드를 시작할 때 비웁니다.
4. 콘솔은 통과한 테스트가 없으면 `409 not_tested`로 거절합니다. 터미널 reload도 목록에 없는 해시면 불러오지 않습니다.
5. 로그 설정을 건드린 파일은 reload 전에 거부됩니다. reload가 도는 동안은 그 파일을 저장할 수 없습니다.
6. 터미널에서 reload한 내용은 스냅샷으로 남아, 다음 요청 때 새 버전으로 기록됩니다.

자세한 규칙은
[ARCHITECTURE.md](docs/ARCHITECTURE.md) "방어 API와 룰 테스트"에 있습니다.

### 라운드가 끝나는 경우

- 시간 제한이 지남
- 목표를 모두 잃음
- 공격 출발지 IP를 모두 소진함(정상 케이스가 한 바퀴 이상 돈 뒤에만)
- 운영자가 끝냄
- 한쪽이 기권함
- 사람 방어자가 실수를 3번 함(방어 실패, `defender_failed`)

### 문제(스태프)

봇 매치업용 문제는 매치업, 시작 방어 설정(posture), 룰 테스트에 쓸 케이스, 목표, 고객 트래픽, 시간 제한을 정합니다.

- git 저장소에는 문제가 없습니다. 예전 레슨 F1~F6, 과정 c1·c2, 시나리오 1.1~4.1은 지웠습니다.
- 문제 본문은 DB에만 있습니다. 다른 환경으로 옮길 때는 내보내기(`/api/staff/problems/<id>/export/`)와
  가져오기(`/api/staff/problems/import/`)만 씁니다.
- 스태프 페이지(`/staff/problems/`)가 아래 API를 그대로 씁니다.

| 스태프 API | 용도 |
|---|---|
| `GET\|POST /api/staff/problems/`, `GET\|PUT\|DELETE /api/staff/problems/<id>/` | 문제, 라운드 설정, 시작 posture를 한 문서로 저장. `base_revision`이 최신이 아니면 `PUT`은 `409 stale_revision` |
| `POST /api/staff/problems/validate/` | 저장하지 않고 검증. 오류는 필드 경로(`round.matchups[0]`)로 옴 |
| `GET\|POST /api/staff/postures/`, `GET\|PUT /api/staff/postures/<id>/` | 시작 방어 설정(Suricata 룰, WAF 파일 텍스트) |
| `POST /api/staff/wargames/<id>/probes/record/` | 룰 테스트용 probes 만들기 |

### 사람과 봇이 쓰는 API

공격 API는 `/api/rounds/<id>/attack/`, 방어 API는 `/api/rounds/<id>/defence/` 하나씩입니다. 봇은 사람과 같은 endpoint를 같은
권한으로 부르고, 터미널도 같습니다. 지금은 Claude Code가 봇을 맡고(`bots/cli.py`), 다른 모델은 `bots/provider.py`
인터페이스로 붙입니다.

## 점수

정의 전체는 [CLAUDE.md](CLAUDE.md) "How the score works", 계산과 API 응답은 [ARCHITECTURE.md](docs/ARCHITECTURE.md) "점수"에 있습니다.

- 점수는 공격자가 빼앗은 목표입니다. 목표를 잃었는지는 대상 사이트의 데이터가 정합니다.
  - board: 제출한 loot가 라운드 시작 때 새로 정한 계정 비밀번호 해시와 정확히 같으면 잃은 것입니다.
    이전 라운드의 해시나 기본 비밀번호로는 맞지 않습니다.
  - corp: MySQL 바이너리 로그에 관리자 추가, 회원 가입 설정 변경, 글 생성이나 덮어쓰기가 남으면 잃은 것입니다.
- 잃은 목표마다 탐지와 대응을 O/X로 매기고, 첫 공격부터 첫 대응까지 걸린 초를 옆에 적습니다.
  - 탐지 O: 그 목표의 공격 행동 가운데 하나라도 `expect`를 통과한 알림을 받음
  - 대응 O: 목표를 잃기 전에 그 공격의 출발지 IP를 소진시킴, 또는 그 공격을 실제로 막는 WAF 버전을 올림.
    IDS 버전은 알리기만 하므로 대응이 아닙니다.
- 학습자 화면에는 점수, 난이도, 합계가 없습니다(2026-12-03). 케이스별 TP, FP, FN, TN 점수도 없습니다(2026-11-29).
- 방어 실패로 끝나면 남은 목표를 대응 없이 잃은 것으로 세고 `penalty`로 표시합니다. 이 목표는 게임 규칙으로 잃은 것이고, 점수와 복기도 그렇게 보여 줍니다.
- 점수는 `GET /api/rounds/<id>/score/`입니다. 플레이어는 라운드가 끝난 뒤에, 운영자와 스태프는 언제든 읽습니다.
  끝난 뒤 `CR_JUDGE_AFTER_SECONDS`(기본 30초)가 지나고 처음 읽을 때 마지막 판정을 합니다. 그 전까지는 `pending: true`입니다.

## 출발지 IP 소진

공격자는 출발지 IP 여러 개로 공격합니다. 방어자가 WAF에서 그 IP를 막으면 소진됩니다. 자세한 동작은
[ARCHITECTURE.md](docs/ARCHITECTURE.md) "출발지 IP 소진"에 있습니다.

| 막은 방법 | 소진되나 |
|---|---|
| nginx `deny`(오류 로그 `access forbidden by rule`) | 됨 |
| nginx `limit_req`(오류 로그 `limiting requests`) | 됨. 단 `rate`가 하한보다 낮거나 키에 클라이언트 주소가 없으면 안 됨 |
| CRS 룰의 403 | 안 됨 |
| `geo`와 `return 403` | 안 됨. 오류 로그에 남지 않음 |

- `limit_req` 하한은 `traffic.yaml`에서 가장 바쁜 정상 고객 출발지의 분당 요청 수의 두 배입니다(`limit_floor_rpm`).
  하한에 걸리면 방어 쪽에 `limit.below_floor`, 주소 없는 키는 `limit.shared_key` 이벤트가 갑니다.
- 소진되면 인프라 VM의 라우터가 그 주소를 끊고(이미 맺은 연결 포함), 돌던 도구를 멈추고, 다음 출발지로 바꿉니다.
- 출발지가 다 떨어지면 공격 API 쓰기는 `409 origins_spent`이고 라운드가 끝납니다.
- 공격 API 응답에는 남은 출발지가 실립니다. 성공 응답은 `remaining` 블록, 모든 응답은 `X-Origin`, `X-Origins-Left` 헤더입니다.
  콘솔에는 "남은 IP"로 보입니다.
- 정상 고객 요청은 인프라 VM에서 고객 주소로 나갑니다. 고객 주소는 소진 대상이 아니고 공격 출발지와 겹치지 않습니다.

## 구성

플랫폼 VM 한 대가 API, 채점, 로그 수집을 맡습니다. range 하나는 OpenStack Heat stack 하나(`cr-slot-<n>`, VM 4대)이고,
워게임별로 미리 띄워 둔 pool에서 꺼내 줍니다. `<n>`은 다시 쓰는 stack 번호(slot)입니다.

```mermaid
flowchart TB
  user(["브라우저, ssh, WireGuard"]) -->|"8000, 2222, 51820-51919/udp"| fip["floating IP<br/>provider 네트워크"]
  subgraph os["OpenStack 프로젝트 fsl-range"]
    fip --- pnet["cr-platform 네트워크 10.20.0.0/24"]
    pnet --- pvm
    subgraph pvm["VM cr-platform"]
      platform["platform: API, 채점, ssh 점프"]
      refill["refill: 반납된 slot stack 재생성"]
      elk["Elasticsearch, Kibana"]
      collector["collector"]
    end
    pvm --- mgmt["cr-mgmt 네트워크 10.31.0.0/24<br/>range VM마다 제어 포트 1개"]
    mgmt --- stack
    subgraph stack["range마다 Heat stack cr-slot-N: VM 4대, 모든 stack이 같은 주소"]
      kali["VM kali<br/>출발지 주소 30개, auditd"] --- inet["internet 121.134.88.40/29"]
      inet --- edge["VM infra: 라우터<br/>wan .42"]
      edge --- dmz["dmz 10.30.0.0/24"]
      dmz --- waf["VM waf .247"]
      waf --- outer["web-outer 10.30.128.0/24"]
      outer --- ids["VM infra: Suricata 인라인 브리지 br0"]
      ids --- inner["web-inner 10.30.128.0/24"]
      inner --- target["VM target<br/>board .59 또는 corp .60"]
      target --- db["DB 컨테이너<br/>Docker 내부망"]
      waf --- smgmt["mgmt 172.29.0.0/24"]
      smgmt --- logsrv["VM infra: log-server .10"]
    end
    logsrv -->|"5140/udp"| collector
  end
```

### range VM 네 대

| VM | 맡는 일 |
|---|---|
| kali | 공격 박스이자 인터넷 역할. 30개국의 /24 대역마다 출발지 주소를 하나씩, 모두 30개 씀 |
| infra | 라우터(nftables, 공인 IP 121.134.88.42), Suricata 센서(인라인 브리지 `br0`), log-server, 정상 고객 프로그램 |
| waf | nginx와 ModSecurity, CRS. 모든 공격이 여기를 지남 |
| target | board 또는 corp의 Docker 컨테이너. DB는 VM 안 Docker 내부망에만 있음 |

- 라우터는 80/tcp를 WAF로 포트포워딩합니다. Kali에서 `board.com`, `corp.com`은 공인 IP 121.134.88.42로 풀립니다.
  VPN으로 들어온 학습자는 `http://121.134.88.42/`를 입력합니다. WAF는 이름 없는 `Host`를 그 stack의 사이트로 보냅니다.
- 센서는 WAF와 대상 사이 트래픽을 봅니다. WAF가 막은 요청은 센서에 닿지 않고 WAF 로그에만 남습니다.
  센서가 보는 출발지는 WAF이므로, 알림의 출발지는 같은 요청의 `X-Forwarded-For`로 정합니다.
- stack마다 LAN 다섯 개(internet, dmz, web-outer, web-inner, mgmt)를 따로 만들고 Neutron 라우터는 두지 않습니다.
  그래서 모든 stack이 같은 주소를 씁니다.
- 격리는 Neutron 보안 그룹과 port security가 맡습니다. Kali나 WAF의 root로도 바꿀 수 없습니다.
- VM은 `deploy/roles/<역할>/install.sh`로 미리 구운 Glance 이미지로 부팅하고, 부팅할 때 인터넷에 나가지 않습니다.

### 연결

| 연결 | 경로 |
|---|---|
| 브라우저 → 콘솔 | floating IP의 8000 |
| 학습자 ssh → Kali | floating IP의 2222(플랫폼 컨테이너의 sshd) → `cr-mgmt`의 Kali 22번. 공격 플레이어만 |
| 학습자 ssh → WAF | 같은 2222 → WAF 22번, `analyst` 계정. 방어 플레이어만 |
| 학습자 ssh → 센서 | 같은 2222 → infra 22번, `analyst` 계정. 방어 플레이어만 |
| 플랫폼 → range VM | `cr-mgmt`의 제어 포트로 ssh. 관리 계정 `ubuntu`(비밀번호 없는 sudo). 대상 컨테이너는 target VM에서 `docker exec` |
| WAF → log-server | stack의 `mgmt`로 syslog 514/tcp |
| Kali → log-server | `internet`으로 121.134.88.42의 syslog 514/tcp. Kali 자기 주소에서 온 것만 받음. 학습자 명령의 auditd 기록과 30초마다 생존 신호 |
| log-server → collector | `cr-mgmt`로 syslog 5140/udp(센서 알림, WAF audit log, nginx 접근 로그, Kali 명령 기록). 명령 기록은 `commands-<slot>` 인덱스로 가서 방어 쪽 Kibana(`logs-<slot>-*`)에 보이지 않음 |

### 플랫폼 VM의 서비스(`compose.yaml`)

| 서비스(컨테이너) | 하는 일 |
|---|---|
| `platform`(`cr-platform`) | 콘솔, API, 채점, SSH 점프, WireGuard 중계 |
| `refill`(`cr-refill`) | 반납된 range의 stack을 다시 만들고, 진행 중이거나 판정 전인 라운드를 읽고, 만료된 할당을 닫음(`manage.py refill_slots`) |
| `bots`(`cr-bots`) | 대기 중인 봇 실행을 REST API로 가져가 실행마다 Claude Code를 하나 띄움 |
| `postgres`(`cr-postgres`) | DB |
| `elasticsearch`, `kibana`, `collector` | 로그 저장, 방어 쪽 Kibana, syslog 수집 |

- 알림 수집, 출발지 소진, corp 변경 관찰 같은 라운드 읽기는 그 라운드에 API 요청이 올 때와 `refill`이 돌 때 합니다.
  흐름은 [ARCHITECTURE.md](docs/ARCHITECTURE.md) "라운드 흐름"에 있습니다.
- 라운드 시간은 시작 준비(방어 초기 설정, baseline, 출발지 채우기)가 끝난 때부터 셉니다.

### pool과 할당

1. stack은 워게임별 pool에 미리 띄워 둡니다(`cloud.yaml`의 `compute.pool`, 기본 board 3개, corp 1개).
2. 학습자가 range를 열면(`POST /api/allocations/`) 준비된 stack 하나를 받습니다. 이것이 할당입니다.
   - 학습자는 라운드 없는 할당을 하나만 잡습니다. 같은 워게임을 다시 열면 `200`과 잡고 있는 할당을, 다른 워게임은 `409 range_held`를 받습니다. 스태프는 제한이 없습니다.
3. 할당 하나에서 라운드를 여러 번 열 수 있습니다.
   - corp는 목표를 하나라도 잃은 할당에서 새 라운드를 시작하지 않습니다(`409 objective_fallen`). board는 라운드마다 비밀번호를 새로 정하므로 이 제한이 없습니다.
4. 할당을 닫거나 하트비트 없이 만료되면 그 stack을 지우고 새로 만듭니다.

코드 구조(다섯 단위 `users/`, `sandbox/`, `telemetry/`, `training/`, `scoring/`)는 [ARCHITECTURE.md](docs/ARCHITECTURE.md)에 있습니다.

## 요구 사항

컨트롤러 노드(설치 명령을 돌리는 곳):

- `git`, `ssh`, `ssh-keygen`
- Python 3.10 이상
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- github.com, ghcr.io 접속

클라우드:

- x86_64 호스트, Kolla-Ansible 2025.1 이상, Heat. compute node는 KVM 권장
- [외부 네트워크](docs/OPENSTACK.md#25-external-network-and-floating-ips-admin-once)와 floating IP pool, [인터넷 연결](docs/OPENSTACK.md#26-internet-egress)
- [flavor](docs/OPENSTACK.md#33-flavors-admin-once-init-chooses). `init`은 flavor를 만들지 않습니다.
- Glance에 역할 이미지 4개. 기본 이름은 `cr-kali-bake1`, `cr-waf-bake1`, `cr-infra-bake1`, `cr-target-bake1`이고
  `compute.images`로 바꿉니다. 이 클라우드가 지금 쓰는 이름은 [docs/state/now.md](docs/state/now.md)에 있습니다.
  굽는 법은 [이미지](docs/OPENSTACK.md#36-images)에 있습니다.
  - 이미지의 `min_disk`는 빌더 VM의 디스크 크기가 됩니다. 빌더 디스크가 range VM flavor보다 크면 stack이 뜨지 않습니다.
  - target 이미지를 구울 때 받은 board, corp 이미지의 태그를 `compute.target_tag`에 적습니다.

| VM | flavor 키 | 조건 |
|---|---|---|
| 플랫폼 VM | `compute.flavors.platform` | 2 vCPU, 8 GB RAM, 40 GB 디스크 이상(예: `m1.large`) |
| range VM | `compute.flavors.<역할>` | 디스크가 이미지의 `min_disk` 이상(지금 이미지는 모두 30 GB). 지정하지 않으면 `dba.small` |

- quota: 인스턴스는 1 + 4 × stack 수입니다. vCPU와 RAM은 플랫폼 flavor에 stack마다 역할 flavor 네 개를 더한 만큼이고, floating IP는 1개입니다.
  기본 pool(stack 4개)을 `m1.large`와 `dba.small`로 띄우면 인스턴스 17개, vCPU 18개, RAM 40960 MB입니다. 보안 그룹은 stack 수와 상관없이 9개입니다.
- 라운드가 없을 때 `dba.small`(RAM 1967 MB) target VM은 RAM을 약 890 MB 쓰고 약 1080 MB가 남습니다.
  컨테이너 메모리는 board 137 MiB, board-db 472 MiB, corp-wp 168 MiB, corp-db 477 MiB이고, compose 제한은 board 512 MiB, 나머지 768 MiB입니다
  (2026-12-05 `free -m`, `docker stats`).

VM 한 대에 클라우드 전체를 올려 시험하려면 [VM 1대로 시험하기](docs/OPENSTACK.md#9-try-it-in-one-vm-virtualbox-or-vmware)를 보세요.

## 설치

컨트롤러 노드에서, `kolla-ansible post-deploy`를 실행한 계정으로 합니다.

```bash
git clone https://github.com/Nekonic/fsl-project-mvp.git && cd fsl-project-mvp
uv run bin/cloud init
uv run bin/cloud up
```

끝나면 `the range is ready; the platform is at http://ADDRESS:8000/`가 나옵니다.

### init이 하는 일

관리자 인증 정보는 `/etc/kolla/clouds.yaml`의 `kolla-admin` 항목에서 읽습니다. 다시 실행하면 빠진 것만 만듭니다.

| 항목 | 동작 |
|---|---|
| 외부 네트워크 | `router:external` 네트워크를 찾음 |
| 프로젝트, 사용자 | `fsl-range` 프로젝트와 member 사용자 생성. 비밀번호는 무작위 |
| 인증 정보 | `~/.config/openstack/clouds.yaml`의 `fsl-range` 항목(0600)에 씀 |
| flavor | 플랫폼은 조건에 맞는 가장 작은 것, range VM은 역할마다 `compute.flavors.<역할>`(없으면 `dba.small`). private flavor는 프로젝트에 공유 |
| 베이스 이미지 | `ubuntu-24.04`가 없으면 noble amd64 클라우드 이미지를 받아 `SHA256SUMS`로 확인하고 public으로 올림 |
| quota | 플랫폼 VM과 pool의 stack이 들어가는지 확인 |
| ssh 키 | `~/.ssh/fsl_claude`가 없으면 생성 |
| `cloud.yaml` | 찾은 값을 `deploy/openstack/cloud.yaml`에 씀 |

| `init` 출력 | 조치 |
|---|---|
| `no admin credentials` | `source /etc/kolla/admin-openrc.sh` 후 다시 실행 |
| `are not an admin's` | 새 셸에서 실행 |
| `no external network` | [외부 네트워크](docs/OPENSTACK.md#25-external-network-and-floating-ips-admin-once)를 만들고 다시 실행 |
| `more than one external network` | 출력된 이름 하나를 `cloud.yaml`의 `network.external`에 적고 다시 실행 |
| `no flavor fits` | 출력된 `openstack flavor create` 명령을 실행하고 다시 실행 |
| `not active` | 출력된 `openstack image delete` 명령을 실행하고 다시 실행 |
| `cannot hold the platform and the pool` | 출력된 값만큼 `openstack quota set`을 하거나 `compute.pool`의 stack 수를 줄이고 다시 실행 |
| `no flavor ... for the slot role` | 있는 flavor 이름을 `compute.flavors.<역할>`에 적고 다시 실행 |
| `no working entry fsl-range` | `uv run bin/cloud init --reset-password` 후 `uv run bin/cloud up --replace` |

### up이 하는 일

1. `cloud.yaml`의 `cloud`가 가리키는 `clouds.yaml` 항목으로 로그인합니다.
2. `keys.key_name` Nova 키페어가 없으면 `keys.key_file`의 공개키로 등록합니다.
3. 플랫폼 stack, 공용 네트워크 `cr-mgmt`와 보안 그룹을 만듭니다.
4. 이전 range가 남긴 자원을 정리합니다.
5. slot stack을 만들고 부팅을 기다린 뒤 IDS 기본 룰을 올립니다.

실패하면 원인을 출력하고 멈춥니다. 원인을 고친 뒤 같은 명령을 다시 실행하면 멈춘 곳부터 이어 갑니다.
플랫폼 VM과 역할 이미지는 apt 패키지를 카카오 미러(`mirror.kakao.com`)에서 받습니다.

## 동작 확인

스태프 range 페이지(`/staff/range/`)가 slot마다 워게임과 상태를 보여 줍니다. API로는 이렇게 봅니다.

```bash
curl -s -c cookies.txt http://ADDRESS:8000/api/auth/csrf/
curl -s -b cookies.txt http://ADDRESS:8000/api/staff/range/
```

두 번째 요청은 스태프 계정으로 로그인한 쿠키가 있어야 합니다. slot마다 할당과 재생성 상태(`refill.state`)가 나오고,
`idle`이면서 할당이 없는 slot을 새 할당이 받습니다. stack의 서버 상태는 `GET /api/staff/range/pool/`에 있습니다.

라운드 하나를 처음부터 끝까지 돌리는 순서(할당 열기, 라운드 만들기, 시작, 케이스 발사, 종료, 점수 읽기)는
`test/plays.py`와 [test/README.md](test/README.md)에 있습니다.

## 문제 해결

| 증상 | 확인 | 조치 |
|---|---|---|
| stack이 `SETUP_FAILED` | 그 VM의 `/var/lib/cr/failed`와 `/var/log/cloud-init-output.log`. target은 이미지 태그가 `compute.target_tag`와 다르면 그 `image:` 줄이 남음 | 고친 뒤 `uv run bin/cloud up` |
| stack이 `NOT_STANDING`, `no active image ... in Glance` | `compute.images`의 이름과 Glance의 이미지 | 이미지를 굽거나 있는 이름을 `compute.images.<역할>`에 적고 `uv run bin/cloud up --replace` |
| stack이 `CREATE_FAILED` | `GET /api/staff/range/pool/`의 `failures`(Heat의 `stack_status_reason`) | 고친 뒤 `uv run bin/cloud up` |
| 플랫폼이 응답하지 않음 | `ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS`로 들어가 `systemctl status cr-platform`, `sudo docker logs cr-platform` | 고친 뒤 `uv run bin/cloud up` |
| `docker ps`에 `cr-platform`이 없음 | `sudo cloud-init status --long`. 대개 VM이 인터넷에 못 나감([인터넷 연결](docs/OPENSTACK.md#26-internet-egress)) | 고친 뒤 `uv run bin/cloud up --replace` |
| 플랫폼 Heat stack 생성 실패 | `uvx --from python-openstackclient --with python-heatclient openstack --os-cloud fsl-range stack failures list cr-platform` | 고친 뒤 `uv run bin/cloud up` |
| slot의 `refill.state`가 `failed` | `GET /api/staff/range/`의 `refill.reason` | 고친 뒤 `uv run bin/cloud up` |

## 운영

| 명령 | 하는 일 |
|---|---|
| `uv run bin/cloud up` | 없는 것만 만들고 pool의 stack을 띄움 |
| `uv run bin/cloud up --refresh --ref <ref>` | 플랫폼 VM을 그대로 두고 checkout을 ref로 옮겨 이미지를 받고 컨테이너만 다시 만듦. DB, 볼륨, range는 그대로. 역할 이미지, flavor, stack 템플릿이 바뀌면 쓸 수 없음 |
| `uv run bin/cloud up --replace` | 플랫폼 VM을 새로 만들고 pool까지 맞춤. DB는 백업 후 복원 |
| `uv run bin/cloud down` | DB 백업 후 slot stack, `cr-mgmt`, 플랫폼 VM 삭제 |
| `uv run bin/platform-rebuild` | 플랫폼 VM만 교체. range는 맞추지 않음 |

`--replace`는 이렇게 돕니다.

1. 이전 VM의 DB를 `backups/store-<UTC+9 시각>.pgdump`로 받습니다. 백업이 실패하면 아무것도 지우지 않습니다(`down`도 같음).
2. 새 플랫폼 stack을 이전 stack 옆에 다른 이름으로 만듭니다(`cr-platform`과 `cr-platform-b`를 번갈아 씀).
3. floating IP와 `cr-mgmt` 포트(`cr-platform.mgmt`)를 새 VM으로 옮깁니다. 그래서 `cr-mgmt` 주소가 바뀌지 않습니다.
   range ssh 키(`keys.range`)도 옮깁니다.
4. DB 복원과 API 응답을 확인한 뒤에야 이전 stack을 지웁니다. 중간에 실패하면 floating IP와 포트를 이전 VM에 돌려주고 새 stack을 지웁니다.
5. 템플릿, 이미지, flavor, `target_tag`가 같은 slot stack은 그대로 씁니다. 다른 stack은 `STALE`이 되어 다시 만듭니다.

- 이전 VM이 아직 SQLite를 쓰면 `db-<UTC+9 시각>.sqlite3`로 받고, 새 VM이 PostgreSQL로 한 번 옮깁니다(아래 "백업과 복원").
- push하지 않은 이미지를 올릴 때는 `--sideload NAME=TARBALL`을 씁니다. 절차는 [재구축과 삭제](docs/OPENSTACK.md#53-rebuild-and-delete--lossless)에 있습니다.
- pool 크기(`compute.pool`)를 바꾸면 `uv run bin/cloud up --replace`를 실행합니다. 할당이 없는 stack은 새 배정에 맞는 워게임으로 다시 만들어집니다.
- `bin/cloud`가 쓰는 range API(`/api/staff/range/fabric/`, `/leftovers/`, `/pool/`)는 [range](docs/OPENSTACK.md#6-the-range-substrate-openstack)에 있습니다.

### cloud.yaml

`deploy/openstack/cloud.yaml`이 클라우드별 값을 담는 한 파일입니다(비밀값 없음). `init`이 `cloud.example.yaml`에서 만듭니다.

| 섹션 | 항목 |
|---|---|
| `cloud` | `clouds.yaml` 항목 이름 |
| `network` | 외부 네트워크, 고정 floating IP, DNS, platform과 mgmt CIDR, 플랫폼에 접속할 수 있는 대역(`allowed`) |
| `compute` | 베이스 이미지, availability zone, 워게임별 stack 수(`pool`), 역할별 flavor와 이미지, target 이미지 태그(`target_tag`) |
| `keys` | Nova 키페어 이름과 개인키 경로, 플랫폼의 range ssh 키 |
| `platform` | stack 이름, 저장소, ref, 공개 주소(`public_url`), 신뢰하는 프록시(`trusted_proxies`) |
| `backups` | `backups/`에 남길 백업 수 |

## 포트

| 포트 | 서비스 | 누가 닿나 |
|---|---|---|
| 8000 | 콘솔, `/api/`, Kibana(`/kibana/`), 터미널(`/vm-terminal/`), 대상 사이트 창(`/site/<라운드 id>/<host>/<path>`) | 브라우저, 봇, `test/`, `bin/` |
| 2222 | SSH 점프 호스트(플랫폼 컨테이너 안 sshd) | 학습자 PC의 `ssh`. 셸 없이 포워딩만. 공격 플레이어는 Kali 22번, 방어 플레이어는 WAF 22번과 infra 22번(`analyst`) |
| 51820-51919/udp | WireGuard UDP 중계(플랫폼 컨테이너 안) | 학습자 PC의 WireGuard. 계정마다 포트 하나. 라운드 동안 그 판 Kali의 51820번(`cr-mgmt`)으로 넘김 |
| 5140/udp | collector | range infra VM의 log-server, `cr-mgmt`에서만 |
| 5601 | Kibana 직접 접속, VM loopback 전용 | ssh 터널. 인증 없음 |
| 9200 | Elasticsearch, VM loopback 전용 | acceptance 테스트. 인증 없음 |

- 플랫폼 VM의 보안 그룹은 22, 80, 443, 2222, 8000과 51820-51919/udp를 `network.allowed` 대역에만 엽니다(기본 `0.0.0.0/0`).
  80과 443은 플랫폼이 직접 TLS를 받을 때만 쓰고, 컨테이너는 기본으로 이 둘을 열지 않습니다([HTTPS](docs/OPENSTACK.md#57-the-public-address-over-https)).
- 사이트 창이 대상 사이트에서 받아 넘기는 응답에는 `Content-Security-Policy: sandbox allow-forms allow-same-origin; script-src 'none'; object-src 'none'; base-uri 'none'`이 붙습니다(`platform/nginx.conf`).
  대상 사이트의 스크립트는 하나도 돌지 않고, 폼 전송과 링크 이동은 됩니다.
  로그인하지 않고 열면 로그인 페이지로 가는 302를 받고, 이 응답에는 `frame-ancestors 'self'`만 붙습니다. 로그인하면 원래 주소로 돌아옵니다.
- `board.com`과 `corp.com`은 range 안에서만 응답합니다.
  - 공격 플레이어가 사이트 창에서 보낸 요청은 공격 API와 같은 길로 나갑니다.
  - 방어 플레이어의 요청은 infra VM에서 고객 주소로 나가고, 공격 행동으로 세지 않습니다.
- API 계약은 `openapi/schema.yaml`입니다. 공격 쪽과 방어 쪽 스키마는 `/api/schema/attack/`, `/api/schema/defence/`입니다.

## 워게임 추가

1. `wargames/<이름>/`에 `wargame.yaml`(id, 제목, 이미지, 공개 URL, 호스트, 목표 판정 방식, 케이스 파일, 기본 고객 트래픽),
   `compose.yaml`, `objectives.yaml`, `topology.yaml`(stack의 LAN, VM, 고정 IP, 장치와 역할)을 둡니다. 필요하면 `traffic.yaml`도 둡니다.
2. `cases/<이름>.yaml`에 공격 케이스와 정상 케이스를 씁니다. 정상 케이스가 없으면 테스트가 실패합니다.
3. 센서의 시작 룰을 `deploy/suricata/rules/<이름>.rules`에 씁니다. 공격 케이스마다 signature 하나이고 `msg`에 케이스의 `expect`를 넣습니다.
   `topology.yaml`의 `cr-ids` 장비 `baseline:`에 그 경로를 적습니다. 없으면 slot 재생성이 실패합니다.
4. 모든 워게임의 `topology.yaml`에서 `cr-waf`의 `names:`에 사이트 이름, `upstreams:`에 대상 주소를 넣습니다.
5. `deploy/roles/target/`에 compose 파일 링크 `<이름>.yaml`을 만들고, `wargames.yaml`의 `fronts`와 `limits`, `install.sh`의 `WARGAMES`에 넣습니다.
6. `deploy/roles/waf/sites.conf`에 사이트의 `server` 블록을, `deploy/roles/waf/slot-boot`와 `deploy/roles/kali/install.sh`에 호스트 이름을 넣습니다.
7. target, waf, kali 이미지를 다시 굽고 `cloud.yaml`의 `compute.images`에 새 이름, `compute.pool`에 stack 수를 적습니다.
8. 룰 테스트용 probes를 `bin/record-probes`(스태프 API 사용)로 만들어 `wargames/<이름>/probes/`에 커밋합니다.

## 테스트

로컬에서는 단위 테스트만 돌립니다. range는 OpenStack에만 있습니다.

```bash
uv sync --frozen                        # .venv를 uv.lock에 맞춤
git config core.hooksPath .githooks     # 클론마다 한 번
```

| 명령 | 언제 |
|---|---|
| `bin/verify --changed` | 작업 중, push 전. 바뀐 파일이 닿는 테스트만 |
| `CR_FINAL_CHECK=1 bin/verify --fast` | 단위 테스트와 API 테스트 전체. 리뷰 라운드에서 결함이 0건일 때 한 번 |
| `CR_FINAL_CHECK=1 CR_PLATFORM_URL=http://<address>:8000 bin/verify` | 위와 같고, acceptance(`test/`)까지. 플랫폼 VM에서 실행 |

- `bin/verify --fast`, 전체 `bin/verify`, `--only` 없는 `bin/acceptance`는 `CR_FINAL_CHECK=1` 없이는 시작하지 않습니다.
- `.githooks/pre-push`는 `dev`로 가는 push만 봅니다. `origin/dev`와 합친 결과가 `bin/verify --changed`에 실패하면 push를 거절합니다.
- `.githooks/commit-msg`는 `Claude-Session:`, `Co-Authored-By`, claude.ai/code 링크가 든 커밋 메시지를 거절합니다.
- GitHub Actions `tests`는 `dev` push마다 같은 커밋 메시지 검사와 `bin/verify --fast`를 돌립니다.
- `bin/verify`는 먼저 `openapi/schema.yaml`을 다시 내보냅니다(`manage.py spectacular`). 스키마가 바뀌면 그 변경과 함께 커밋합니다.
- `bots/`, `test/`, `bin/`은 생성 클라이언트 없이 스키마의 `operationId`로 API를 부릅니다(`bots/rest.py`).
  `front/src/api/schema.d.ts`는 `npm run types`로 만들고 커밋하지 않습니다.
- `front/`, `strings/`, `openapi/` 아래가 바뀌면 `bin/verify`가 `front/`를 타입 검사하고 빌드한 뒤 vitest를 돌립니다. node가 없으면 건너뜁니다.
- `--fast`는 `platform/tests/` 아래를 `domain`(Django 없이), `seams`, 단위별(`users`, `telemetry`, `scoring`, `training`), `contract` 순서로 돌리고 그다음 `platform/tests/test_*.py`를 돌립니다.
- 단위 테스트의 DB는 SQLite입니다(`CR_DB_HOST`가 비어 있으면 `cr/settings.py`가 고름).
  PostgreSQL에만 있는 경로(`bin/backup`, `load_sqlite_store`)는 `platform/tests/test_store_postgres.py`가 PostgreSQL 컨테이너를 잠깐 띄워 시험하고, Docker가 없으면 건너뜁니다.
  전체를 PostgreSQL에서 돌리려면 `CR_DB_HOST`, `CR_DB_PORT`, `CR_DB_PASSWORD`를 주고 pytest를 실행합니다.

한 계층만 돌리기:

```bash
cd platform && ../.venv/bin/python -m pytest tests/domain -q
```

콘솔 화면을 가짜 응답(`front/mock/`)으로 띄우기. 화면마다 어느 파일을 고치는지는 [ARCHITECTURE.md](docs/ARCHITECTURE.md) "화면 바꾸는 법"에 있습니다.

```bash
cd front && npm ci && npm run types && npm run dev   # http://localhost:5173
npm run build && npx vitest run
```

## 백업과 복원

DB는 플랫폼 VM의 `cr-postgres` 컨테이너(PostgreSQL 18.4, 볼륨 `cr_storedata`)입니다. 계정, 할당, 라운드, 공격 기록,
탐지 기록, 목표, 룰 버전, 룰 테스트 등이 들어 있습니다. Elasticsearch 데이터는 백업하지 않습니다.

### 백업

```bash
CR_STORE_EXEC="ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS sudo docker exec -i cr-postgres bash -s" \
  bin/backup --keep 2
```

- 플랫폼이 도는 동안 `pg_dump` custom format으로 받아 `backups/store-<UTC+9 시각>.pgdump`에 저장합니다.
- 컨테이너 안에서 `pg_restore --list`로 읽히는지 확인한 뒤에만 이 이름을 붙입니다.
- 첫 계정 하나 말고 아무 행도 없는 DB는 백업을 남기지 않고, 이전 백업도 지우지 않습니다.
- `--keep`(기본 1)보다 많은 이전 백업은 지웁니다. SQLite 시절 백업(`db-<시각>.sqlite3`)과 예전 UTC 이름(`...Z.pgdump`)도 시각 순서로 함께 셉니다.
  손으로 이름 붙인 파일은 지우지 않습니다.

### 복원

DB 내용 전체를 한 트랜잭션으로 바꿉니다.

```bash
ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS 'cd /opt/cr && sudo docker compose stop platform refill'
CR_STORE_EXEC="ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS sudo docker exec -i cr-postgres bash -s" \
  bin/backup --restore backups/store-20261126T110000+0900.pgdump
ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS 'cd /opt/cr && sudo docker compose start platform refill'
```

`platform`과 `refill`을 먼저 멈춰야 합니다. 연결이 남아 있으면 복원이 그 잠금을 기다립니다.

### SQLite 백업을 PostgreSQL로 옮기기

`up --replace`는 이 경우 알아서 합니다. 손으로 할 때:

```bash
scp -i ~/.ssh/fsl_claude backups/db-20261125T042248Z.sqlite3 ubuntu@ADDRESS:/opt/cr/backups/
ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS
cd /opt/cr
sudo docker compose stop platform refill
sudo docker compose run --rm --no-deps -T -v /opt/cr/backups:/backups:ro --entrypoint gosu platform \
  cr python manage.py load_sqlite_store /backups/db-20261125T042248Z.sqlite3
sudo docker compose start platform refill
```

- `load_sqlite_store`는 백업 파일을 읽기만 합니다.
- 복사본을 지금 코드의 마이그레이션까지 올리고, PostgreSQL을 비우고, 테이블마다 행을 옮긴 뒤 행 수를 맞춰 봅니다.
- 한 트랜잭션이라 중간에 실패하면 아무것도 들어가지 않습니다.
- PostgreSQL 텍스트는 NUL 문자를 담지 못해 그 문자만 빼고 옮기고, 그런 값이 있으면 테이블별 개수를 알려 줍니다.

## 보안

실습 전용 환경입니다. 위협 모델은 [THREAT-MODEL.md](docs/THREAT-MODEL.md)에 있습니다.

### 처음 계정

- 빈 DB에 마이그레이션을 돌리면 스태프 계정 `admin` / `123456`이 생깁니다. 비밀번호를 바꾸라고 요구하지 않습니다.
- `bots/signin.py`와 acceptance는 `CR_ADMIN_USER` / `CR_ADMIN_PASSWORD`(기본 `admin` / `123456`)로 로그인합니다.

### API와 플레이어

| 표면 | 보호 |
|---|---|
| `/api/`(사람) | Django 로그인. 세션 쿠키는 HttpOnly, SameSite=Lax. 쓰기 요청은 CSRF 토큰 필요. CORS 헤더 없음 |
| `/api/`(봇) | `Authorization: Bearer <플레이어 토큰>`. 토큰은 라운드를 만들 때 한 번만 보여 주고 해시로만 저장. 자기 쪽 경로와 라운드 읽기만 닿음. 라운드가 끝나면 15분 동안 읽기만 가능 |
| 플레이어 | 상대 쪽 경로는 403. 시작 전 쓰기는 `409 round_not_started`, 끝난 뒤는 `409 round_closed`. 할당을 열고 닫거나 라운드를 끝내지 못하고 기권만 함. `pvp`에서 한 사람이 양쪽을 맡지 못함(`already_playing`) |
| 이벤트 피드 | 이벤트 종류마다 보는 쪽이 정해짐. 공격 쪽은 알림과 룰 이벤트를, 방어 쪽은 공격 행동과 출발지 이벤트를 못 봄 |
| `/vm-terminal/<attack\|defence\|ids>/<round>/` | nginx `auth_request`가 `/api/rounds/<round>/terminal-auth/<attack\|defence\|ids>/`에 그 라운드의 그 쪽 플레이어인지 물음(`ids`는 방어 플레이어). 공격은 Kali `kali` 계정, 방어는 WAF와 infra의 `analyst` 계정(root 아님). 점프 권한이 없거나 라운드가 끝났으면 안 열림. 열린 셸도 15초마다 다시 확인해 권한이 없어지면 닫음 |
| `/kibana/`, `/site/...` | nginx `auth_request`로 `/api/me/`에 로그인 세션 확인. 없으면 로그인 페이지로. 로그인 뒤 돌아가는 `next`는 콘솔 안 경로만 받음 |
| `/site/`의 대상 사이트 | 콘솔 쿠키를 지운 뒤 대상에 넘기고, 대상의 `Set-Cookie`는 브라우저로 보내지 않음. CSP로 대상의 스크립트를 막음 |

### 방어 쪽 WAF 파일

- 방어 플레이어가 고치는 파일은 `crs-setup.conf`, REQUEST-900과 RESPONSE-999 예외 파일, nginx 방어 파일(`/etc/nginx/defence/`)뿐입니다.
- `log_format`, `access_log`, `error_log`, real IP 설정, 감사 로그 설정, `include`는 측정에 쓰므로 콘솔이 거부합니다.
  터미널의 `sudo nginx -s reload`, `-t`, `-T`도 이런 설정이 든 파일은 불러오지 않습니다.
- 라운드는 `crs-setup.conf` 맨 아래 `SecRuleEngine DetectionOnly`로 시작합니다. 이 모드의 CRS는 알림만 내고 막지 않습니다. 막으려면 방어자가 `On`으로 바꿉니다.
- 정상 고객 IP를 deny하는 파일은 룰 테스트가 거부합니다.
- 사람 방어자는 정상 케이스를 막는 테스트와 정상 고객 IP deny를 실수로 한 번씩 세고, 3번이면 방어 실패로 끝납니다.

### 계정과 로그인

| 항목 | 동작 |
|---|---|
| 회원가입 | 이메일, 아이디, 비밀번호로 신청. 이메일은 대소문자 구분 없이 한 계정에 하나. 비활성으로 만들어지고 스태프가 `/staff/users`에서 승인해야 로그인 가능 |
| 가입을 받는 주소 | `CR_SIGNUP_FROM`(쉼표로 구분한 CIDR). 기본은 내부 대역 `10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.0/8`. Turnstile 키(`CR_TURNSTILE_SITE_KEY`, `CR_TURNSTILE_SECRET`)가 둘 다 있으면 기본이 모든 주소. 밖이면 `403 sign_up_internal_only` |
| Turnstile | 켜져 있으면 가입 요청의 `turnstile` 토큰을 siteverify로 확인(호스트, action `signup`, 5초 제한). 실패하면 `400 turnstile_failed`, 확인 호출이 실패하면 `503 turnstile_unavailable`. 스태프 세션은 토큰 없이 받음. 사이트 키는 `GET /api/auth/signup/`이 줌 |
| 가입 제한 | IP당 분당 1회(버스트 3), 같은 주소에서 시간당 5개. 승인 대기 계정이 50개면 받지 않음 |
| 비밀번호 변경 | 상단 "비밀번호 변경"(`POST /api/auth/password/`). Django 검사기를 거치고, 바꾸면 그 계정의 다른 세션은 모두 끝남. 현재 비밀번호를 틀리면 `400 wrong_password`이고 로그인 실패처럼 셈 |
| 비밀번호 초기화 | 스태프가 `/staff/users`에서(`POST /api/staff/users/<아이디>/password/`). 임시 비밀번호는 응답에 한 번만 나오고 해시로만 저장. 바꾸기 전까지 다른 API는 `403 password_change_required`. 스태프 계정은 초기화 불가(`409 staff_account`): 본인이 바꾸거나 `manage.py changepassword`. 이메일 재설정 기능은 없음 |
| 계정 삭제 | 스태프가 `/staff/users`에서(`DELETE /api/staff/users/<아이디>/`). 승인 대기, 사용 중, 사용 중지 계정 모두. 내 계정은 `409 own_account`, 끝나지 않은 라운드에 앉아 있거나 반납하지 않은 range를 연 계정은 `409 account_in_play`. 지난 라운드, 기록, 문제는 아이디를 글자로 남겨 그대로 읽힘 |
| 로그인 시도 | IP당 분당 5회(버스트 5), 넘으면 429. 계정은 잠그지 않고 시도한 쪽을 차단: 스태프 계정에 3번 틀린 IP는 1시간, 다른 아이디에 10번 틀린 IP는 15분. 같은 브라우저 헤더 지문이 두 IP 이상에서 같은 횟수만큼 틀려도 차단. 스태프가 `DELETE /api/staff/blocks/<id>/`로 해제 |

### 요청량과 네트워크

| 항목 | 동작 |
|---|---|
| `/api/` 요청량 | 로그인 세션당 초당 20회(버스트 40), IP당 초당 100회(버스트 200). 넘으면 429 |
| 터미널, 사이트 창 | 로그인 세션당 동시 연결 10개 |
| 제한 제외 | 플랫폼 VM 자신이 보낸 요청(loopback, Docker 게이트웨이, `DJANGO_ALLOWED_HOSTS`의 IP). VM에서 도는 acceptance가 여기에 해당 |
| HTTPS | 공개 주소는 앞단 웹 서버의 nginx가 TLS를 끝내고 8000으로 평문 HTTP로 넘김(Cloudflare → 앞단 nginx → 8000). `CR_TRUSTED_PROXIES`(`platform.trusted_proxies`)의 주소에서 온 연결만 `X-Forwarded-For`, `X-Forwarded-Proto`를 믿음. `CR_PUBLIC_URL`이 https면 그 호스트를 `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`에 넣고, https 요청의 쿠키는 모두 Secure. 앞단이 없으면 인증서를 `/data/tls`에 두어 플랫폼 nginx가 443(TLS 1.2와 1.3)을 받게 할 수 있음. 모든 응답에 HSTS, `nosniff`, `Referrer-Policy: same-origin`, `frame-ancestors 'self'`. 터미널 WebSocket은 Origin이 Host와 같아야 열림. 절차는 [OPENSTACK.md 5.7](docs/OPENSTACK.md#57-the-public-address-over-https) |
| Elasticsearch, Kibana | 9200, 5601은 플랫폼 VM loopback에만 열림. 인증은 켜지 않음. space 안 Kibana API 호출은 nginx가 플랫폼의 `/kibana-gate/`로 넘기고, Discover가 쓰지 않는 호출(개발 도구, `bsearch`, ES\|QL 등)은 한국어 안내와 함께 403 |
| 비밀값 | OpenStack 프로젝트 비밀번호 `/opt/cr/openstack-password`(0600)와 DB 비밀번호 `/opt/cr/store-password`(0640)는 compose secret으로 읽음. 컨테이너 환경 변수에는 없음 |
| DB | `cr-postgres`는 포트를 열지 않고 내부 네트워크 `store`에만 붙음. 거기에는 `platform`과 `refill`만 있고 `bots`는 없음 |
| range VM | 학습자는 Kali에서 root(`NOPASSWD:ALL`). 그래서 소진된 출발지는 학습자가 손댈 수 없는 infra 라우터에서 끊음. stack 사이, stack과 플랫폼 사이 격리는 VM 밖의 Neutron 보안 그룹과 port security가 맡음 |
| Docker 소켓 | 플랫폼 VM의 어떤 서비스에도 마운트하지 않음 |

## 시각

| 어디 | 시간대 |
|---|---|
| DB, API | UTC ISO 시각 |
| 콘솔 | 브라우저 시간대와 상관없이 UTC+9(`front/src/format.ts`) |
| Kibana | UTC+9(`sandbox/kibana.py`의 `dateFormat:tz`) |
| 백업 파일 이름, `bin/cloud` 출력, `cr-platform`과 `cr-bots` 로그 | UTC+9(`cr/logtime.py`, `bots/launcher.py`의 `log`). 예전 UTC 이름의 백업(`...Z.pgdump`)도 읽음 |
| 터미널 출력 | 도구가 찍는 그대로 |
| range VM의 nginx와 Suricata 로그 | 바꾸지 않음. 수집기가 그 형식을 읽기 때문 |

## 현재 상태

클라우드에서 지금 돌아가는 버전과 확인한 것은 [docs/state/now.md](docs/state/now.md)에만 적습니다.
