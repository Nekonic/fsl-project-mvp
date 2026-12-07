# fsl-project-mvp

동아리 서버 운영을 앞둔 신입 부원이 AI 에이전트와 봇의 웹 공격을 막아 보는 훈련장입니다.

동아리 서버에는 AI 에이전트와 봇의 공격이 계속 들어오지만, 운영 중인 서버에서 막는 연습을 할 수는 없습니다.
이 훈련장에서는 OpenStack에 연습용 웹 서비스를 따로 띄우고, AI 에이전트가 그 서비스를 공격합니다.
학습자는 방어 쪽에서 Kibana로 로그를 읽고, 터미널에서 WAF(nginx, ModSecurity, OWASP CRS)와 Suricata 룰을 고쳐
공격을 막습니다. 라운드 동안 정상 고객 요청과 검색엔진 크롤러, 스캐너 요청도 같이 들어오므로, 학습자는 그 가운데서
공격을 골라내고 고객 요청은 그대로 받아야 합니다.

공격이 어떻게 들어오는지 보려고 학습자가 공격 쪽을 맡을 수도 있습니다. 기존 부원은 문제를 만들고, 라운드 결과를
보고, 상대편을 맡습니다.

라운드가 끝나면 복기 화면에 공격자가 가져간 목표마다 탐지와 대응이 O/X로 나옵니다. 목표를 잃었는지는 공격받은
사이트가 자기 DB에 남긴 기록으로 정합니다. 이 표시는 학습자가 자기 대응을 돌아보는 데 씁니다.

![방어 콘솔에서 Kibana로 IDS 알림을 보는 화면](docs/images/defence-console.png)

## 워게임

| 워게임 | 사이트 | 구성 |
|---|---|---|
| `board` | `board.fsl.aps.or.kr` | Django 게시판, MySQL |
| `corp` | `corp.fsl.aps.or.kr` | WordPress 회사 사이트, MySQL |

지금은 웹 공격만 다룹니다. SSH 무차별 대입 공격을 다루는 워게임은 v1.0.0 다음에 만듭니다.

라운드는 사람과 AI 봇의 조합으로 엽니다.

| 매치업 | 공격 | 방어 |
|---|---|---|
| `def_vs_bot` | AI 공격 봇 | 사람 |
| `atk_vs_bot` | 사람 | AI 방어 봇 |
| `pvp` | 사람 | 사람 |
| `sandbox` | 사람 | 같은 사람 |

## 구성

플랫폼 VM 한 대에서 콘솔과 API, 채점, Elasticsearch와 Kibana가 돕니다. 라운드는 OpenStack Heat stack 하나에서
진행하고, stack마다 VM 네 대가 있습니다.

| VM | 역할 |
|---|---|
| kali | 공격 박스. 공격 출발지 IP를 들고 있음 |
| infra | 라우터, Suricata 센서, 로그 중계, 정상 고객 트래픽 |
| waf | nginx, ModSecurity, CRS |
| target | board 또는 corp |

네트워크 구성, 라운드 흐름, 채점, 코드 구조는 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)에 있습니다.

## 요구 사항

컨트롤러 노드(설치 명령을 돌리는 곳):

- `git`, `ssh`, `ssh-keygen`
- Python 3.10 이상
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- github.com, ghcr.io 접속

클라우드:

- x86_64 호스트, Kolla-Ansible 2025.1 이상, Heat. compute node는 KVM 권장
- [외부 네트워크](docs/OPENSTACK.md#25-external-network-and-floating-ips-admin-once)와 floating IP pool, [인터넷 연결](docs/OPENSTACK.md#26-internet-egress)
- [flavor](docs/OPENSTACK.md#33-flavors-admin-once-init-chooses). `init`은 flavor를 만들지 않음.
- Glance에 역할 이미지 4개. 기본 이름은 `cr-kali-bake1`, `cr-waf-bake1`, `cr-infra-bake1`, `cr-target-bake1`이고
  `compute.images`로 바꿈. 이 클라우드가 지금 쓰는 이름은 [docs/state/now.md](docs/state/now.md)에 있음.
  굽는 법은 [이미지](docs/OPENSTACK.md#36-images)에 있음.
  - 이미지의 `min_disk`는 빌더 VM의 디스크 크기가 됨. 빌더 디스크가 range VM flavor보다 크면 stack이 뜨지 않음.
  - target 이미지를 구울 때 받은 board, corp 이미지의 태그를 `compute.target_tag`에 적음.

| VM | flavor 키 | 조건 |
|---|---|---|
| 플랫폼 VM | `compute.flavors.platform` | 2 vCPU, 8 GB RAM, 40 GB 디스크 이상(예: `m1.large`) |
| range VM | `compute.flavors.<역할>` | 디스크가 이미지의 `min_disk` 이상(지금 이미지는 모두 30 GB). 지정하지 않으면 `dba.small` |

- quota: 인스턴스는 1 + 4 × stack 수임. vCPU와 RAM은 플랫폼 flavor에 stack마다 역할 flavor 네 개를 더한 만큼이고, floating IP는 1개임.
  기본 pool(stack 4개)을 `m1.large`와 `dba.small`로 띄우면 인스턴스 17개, vCPU 18개, RAM 40960 MB임. 보안 그룹은 stack 수와 상관없이 9개임.
- 라운드가 없을 때 `dba.small`(RAM 1967 MB) target VM은 RAM을 약 890 MB 쓰고 약 1080 MB가 남음(2026-12-05 `free -m`).

2026-12-05 `docker stats`로 잰 target VM의 컨테이너 메모리:

| 컨테이너 | 사용 | compose 제한 |
|---|---|---|
| board | 137 MiB | 512 MiB |
| board-db | 472 MiB | 768 MiB |
| corp-wp | 168 MiB | 768 MiB |
| corp-db | 477 MiB | 768 MiB |

VM 한 대에 클라우드 전체를 올려 시험하려면 [VM 1대로 시험하기](docs/OPENSTACK.md#9-try-it-in-one-vm-virtualbox-or-vmware)를 보세요.

## 설치

컨트롤러 노드에서, `kolla-ansible post-deploy`를 실행한 계정으로 합니다.

```bash
git clone https://github.com/Nekonic/fsl-project-mvp.git && cd fsl-project-mvp
uv run bin/cloud init
uv run bin/cloud up
```

끝나면 `the range is ready; the platform is at http://ADDRESS:8000/`가 나옵니다. 처음 계정은 스태프 `admin` /
`123456`입니다.

### init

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

### up

1. `cloud.yaml`의 `cloud`가 가리키는 `clouds.yaml` 항목으로 로그인함.
2. `keys.key_name` Nova 키페어가 없으면 `keys.key_file`의 공개키로 등록함.
3. 플랫폼 stack, 공용 네트워크 `cr-mgmt`와 보안 그룹을 만듦.
4. 이전 range가 남긴 자원을 지움.
5. slot stack을 만들고 부팅을 기다린 뒤 IDS 기본 룰을 올림.

실패하면 원인을 출력하고 멈춥니다. 원인을 고친 뒤 같은 명령을 다시 실행하면 멈춘 곳부터 이어 갑니다.
플랫폼 VM과 역할 이미지는 apt 패키지를 카카오 미러(`mirror.kakao.com`)에서 받습니다.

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

### 동작 확인

스태프 range 페이지(`/staff/range/`)가 slot마다 워게임과 상태를 보여 줍니다. API로는 이렇게 봅니다.

```bash
curl -s -c cookies.txt http://ADDRESS:8000/api/auth/csrf/
curl -s -b cookies.txt http://ADDRESS:8000/api/staff/range/
```

두 번째 요청은 스태프 계정으로 로그인한 쿠키가 있어야 합니다. slot마다 할당과 재생성 상태(`refill.state`)가 나오고,
`idle`이면서 할당이 없는 slot을 새 할당이 받습니다. stack의 서버 상태는 `GET /api/staff/range/pool/`에 있습니다.

할당을 열고 라운드를 만들어 시작하고, 케이스를 쏘고 끝낸 뒤 점수를 읽기까지 라운드 하나를 돌리는 순서는
`test/plays.py`와 [test/README.md](test/README.md)에 있습니다.

### 문제 해결

| 증상 | 확인 | 조치 |
|---|---|---|
| stack이 `SETUP_FAILED` | 그 VM의 `/var/lib/cr/failed`와 `/var/log/cloud-init-output.log`. target은 이미지 태그가 `compute.target_tag`와 다르면 그 `image:` 줄이 남음 | 고친 뒤 `uv run bin/cloud up` |
| stack이 `NOT_STANDING`, `no active image ... in Glance` | `compute.images`의 이름과 Glance의 이미지 | 이미지를 굽거나 있는 이름을 `compute.images.<역할>`에 적고 `uv run bin/cloud up --replace` |
| stack이 `CREATE_FAILED` | `GET /api/staff/range/pool/`의 `failures`(Heat의 `stack_status_reason`) | 고친 뒤 `uv run bin/cloud up` |
| 플랫폼이 응답하지 않음 | `ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS`로 들어가 `systemctl status cr-platform`, `sudo docker logs cr-platform` | 고친 뒤 `uv run bin/cloud up` |
| `docker ps`에 `cr-platform`이 없음 | `sudo cloud-init status --long`. VM이 인터넷에 못 나가면 이렇게 됨([인터넷 연결](docs/OPENSTACK.md#26-internet-egress)) | 고친 뒤 `uv run bin/cloud up --replace` |
| 플랫폼 Heat stack 생성 실패 | `uvx --from python-openstackclient --with python-heatclient openstack --os-cloud fsl-range stack failures list cr-platform` | 고친 뒤 `uv run bin/cloud up` |
| slot의 `refill.state`가 `failed` | `GET /api/staff/range/`의 `refill.reason` | 고친 뒤 `uv run bin/cloud up` |

그 밖에 겪은 문제는 [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)에 있습니다.

## 운영

| 명령 | 하는 일 |
|---|---|
| `uv run bin/cloud up` | 없는 것만 만들고 pool의 stack을 띄움 |
| `uv run bin/cloud up --refresh --ref <ref>` | 플랫폼 VM을 그대로 두고 checkout을 ref로 옮겨 이미지를 받고 컨테이너만 다시 만듦. DB, 볼륨, range는 그대로. 역할 이미지, flavor, stack 템플릿이 바뀌면 쓸 수 없음 |
| `uv run bin/cloud up --replace` | 플랫폼 VM을 새로 만들고 pool까지 맞춤. DB는 백업 후 복원 |
| `uv run bin/cloud down` | DB 백업 후 slot stack, `cr-mgmt`, 플랫폼 VM 삭제 |
| `uv run bin/platform-rebuild` | 플랫폼 VM만 교체. range는 맞추지 않음 |

`--replace`의 순서:

1. 이전 VM의 DB를 `backups/store-<UTC+9 시각>.pgdump`로 받음. 백업이 실패하면 아무것도 지우지 않음(`down`도 같음).
2. 새 플랫폼 stack을 이전 stack 옆에 다른 이름으로 만듦(`cr-platform`과 `cr-platform-b`를 번갈아 씀).
3. floating IP와 `cr-mgmt` 포트(`cr-platform.mgmt`)를 새 VM으로 옮김. 그래서 `cr-mgmt` 주소가 바뀌지 않음.
   range ssh 키(`keys.range`)도 옮김.
4. DB 복원과 API 응답을 확인한 뒤에야 이전 stack을 지움. 중간에 실패하면 floating IP와 포트를 이전 VM에 돌려주고 새 stack을 지움.
5. 템플릿, 이미지, flavor, `target_tag`가 같은 slot stack은 그대로 씀. 다른 stack은 `STALE`이 되어 다시 만듦.

- 이전 VM이 아직 SQLite를 쓰면 `db-<UTC+9 시각>.sqlite3`로 받고, 새 VM이 PostgreSQL로 한 번 옮김(아래 "백업과 복원").
- push하지 않은 이미지를 올릴 때는 `--sideload NAME=TARBALL`을 씀. 절차는 [재구축과 삭제](docs/OPENSTACK.md#53-rebuild-and-delete--lossless)에 있음.
- pool 크기(`compute.pool`)를 바꾸면 `uv run bin/cloud up --replace`를 실행함. 할당이 없는 stack은 새 배정에 맞는 워게임으로 다시 만듦.
- `bin/cloud`가 쓰는 range API(`/api/staff/range/fabric/`, `/leftovers/`, `/pool/`)는 [range](docs/OPENSTACK.md#6-the-range-substrate-openstack)에 있음.

## 포트

| 포트 | 서비스 | 누가 닿나 |
|---|---|---|
| 8000 | 콘솔, `/api/`, Kibana(`/kibana/`), 터미널(`/vm-terminal/`), 대상 사이트 창(`/site/<라운드 id>/<host>/<path>`) | 브라우저, 봇, `test/`, `bin/` |
| 2222 | SSH 점프 호스트(플랫폼 컨테이너 안 sshd) | 학습자 PC의 `ssh`. 셸 없이 포워딩만. 공격 플레이어는 Kali 22번, 방어 플레이어는 WAF 22번과 infra 22번(`analyst`) |
| 51820-51919/udp | WireGuard UDP 중계(플랫폼 컨테이너 안) | 학습자 PC의 WireGuard. 계정마다 포트 하나. 라운드 동안 그 판 Kali의 51820번(`cr-mgmt`)으로 넘김 |
| 5140/udp | collector | range infra VM의 log-server, `cr-mgmt`에서만 |
| 5601 | Kibana 직접 접속, VM loopback 전용 | ssh 터널. 인증 없음 |
| 9200 | Elasticsearch, VM loopback 전용 | acceptance 테스트. 인증 없음 |

- 플랫폼 VM의 보안 그룹은 22, 80, 443, 2222, 8000과 51820-51919/udp를 `network.allowed` 대역에만 허용함(기본 `0.0.0.0/0`).
  80과 443은 플랫폼이 직접 TLS를 받을 때만 쓰고, 컨테이너는 기본으로 이 둘을 열지 않음([HTTPS](docs/OPENSTACK.md#57-the-public-address-over-https)).
- 사이트 창이 대상 사이트에서 받아 넘기는 응답에는 `Content-Security-Policy: sandbox allow-forms allow-same-origin; script-src 'none'; object-src 'none'; base-uri 'none'`이 붙음(`platform/nginx.conf`).
  대상 사이트의 스크립트는 하나도 돌지 않고, 폼 전송과 링크 이동은 됨.
  로그인하지 않고 열면 로그인 페이지로 가는 302를 받고, 이 응답에는 `frame-ancestors 'self'`만 붙음. 로그인하면 원래 주소로 돌아옴.
- `board.fsl.aps.or.kr`과 `corp.fsl.aps.or.kr`은 공개 DNS에 있지만, 그 주소 121.134.88.42에는 range 안과 WireGuard 터널로만 닿음.
  - 공격 플레이어가 사이트 창에서 보낸 요청은 공격 API와 같은 길로 나감.
  - 방어 플레이어의 요청은 infra VM에서 고객 주소로 나가고, 공격 행동으로 세지 않음.
- API 계약은 `openapi/schema.yaml`임. 공격 쪽과 방어 쪽 스키마는 `/api/schema/attack/`, `/api/schema/defence/`임.

## 백업과 복원

DB는 플랫폼 VM의 `cr-postgres` 컨테이너(PostgreSQL 18.4, 볼륨 `cr_storedata`)입니다. 계정과 할당부터 라운드, 공격 기록,
탐지 기록, 목표, 룰 버전, 룰 테스트까지 들어 있습니다. Elasticsearch 데이터는 백업하지 않습니다.

### 백업

```bash
CR_STORE_EXEC="ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS sudo docker exec -i cr-postgres bash -s" \
  bin/backup --keep 2
```

- 플랫폼이 도는 동안 `pg_dump` custom format으로 받아 `backups/store-<UTC+9 시각>.pgdump`에 저장함.
- 컨테이너 안에서 `pg_restore --list`로 읽히는지 확인한 뒤에만 이 이름을 붙임.
- 첫 계정 하나 말고 아무 행도 없는 DB는 백업을 남기지 않고, 이전 백업도 지우지 않음.
- `--keep`(기본 1)보다 많은 이전 백업은 지움. SQLite 시절 백업(`db-<시각>.sqlite3`)과 예전 UTC 이름(`...Z.pgdump`)도 시각 순서로 함께 셈.
  손으로 이름 붙인 파일은 지우지 않음.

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

`up --replace`는 이 옮기기를 함께 합니다. 손으로 옮기는 순서:

```bash
scp -i ~/.ssh/fsl_claude backups/db-20261125T042248Z.sqlite3 ubuntu@ADDRESS:/opt/cr/backups/
ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS
cd /opt/cr
sudo docker compose stop platform refill
sudo docker compose run --rm --no-deps -T -v /opt/cr/backups:/backups:ro --entrypoint gosu platform \
  cr python manage.py load_sqlite_store /backups/db-20261125T042248Z.sqlite3
sudo docker compose start platform refill
```

- `load_sqlite_store`는 백업 파일을 읽기만 함.
- 복사본을 지금 코드의 마이그레이션까지 올리고, PostgreSQL을 비우고, 테이블마다 행을 옮긴 뒤 행 수를 맞춰 봄.
- 한 트랜잭션이라 중간에 실패하면 아무것도 들어가지 않음.
- PostgreSQL 텍스트는 NUL 문자를 담지 못해 그 문자만 빼고 옮기고, 그런 값이 있으면 테이블별 개수를 알려 줌.

## 개발

로컬에서는 단위 테스트만 돌립니다. range는 OpenStack에만 있습니다.

```bash
uv sync --frozen
git config core.hooksPath .githooks
```

| 명령 | 언제 |
|---|---|
| `bin/verify --changed` | 작업 중, push 전. 바뀐 파일이 닿는 테스트만 |
| `CR_FINAL_CHECK=1 bin/verify --fast` | 단위 테스트와 API 테스트 전체. 리뷰 라운드에서 결함이 0건일 때 한 번 |
| `CR_FINAL_CHECK=1 CR_PLATFORM_URL=http://<address>:8000 bin/acceptance --only <group>` | acceptance(`test/`)를 1시간 안에 끝나는 묶음으로 나눠 돌림. 플랫폼 VM에서 실행 |

- `main`에 올리기 전의 최종 검사는 `release` 스킬 4단계(`.claude/skills/release/SKILL.md`)를 따름.
- `bin/verify --fast`, 전체 `bin/verify`, `--only` 없는 `bin/acceptance`는 `CR_FINAL_CHECK=1` 없이는 시작하지 않음.
- `.githooks/pre-push`는 `dev`와 `main`으로 가는 push와 `v*` 태그 push를 봄. fast-forward가 아닌 push는 거절함. `dev`는 `origin/dev`와 합친 결과가 `bin/verify --changed`에 실패하면, `main`은 커밋에 `bin/release-check`를 통과하는 `v*` 태그가 없으면 거절함.
- `.githooks/commit-msg`는 `Claude-Session:`, `Co-Authored-By`, claude.ai/code 링크가 든 커밋 메시지를 거절함.
- GitHub Actions `tests`는 `dev` push마다 같은 커밋 메시지 검사와 `bin/verify --fast`를 돌림.
- `bin/verify`는 먼저 `openapi/schema.yaml`을 다시 내보냄(`manage.py spectacular`). 스키마가 바뀌면 그 변경과 함께 커밋함.
- `bots/`, `test/`, `bin/`은 생성 클라이언트 없이 스키마의 `operationId`로 API를 부름(`bots/rest.py`).
  `front/src/api/schema.d.ts`는 `npm run types`로 만들고 커밋하지 않음.
- `front/`, `strings/`, `openapi/` 아래가 바뀌면 `bin/verify`가 `front/`를 타입 검사하고 빌드한 뒤 vitest를 돌림. node가 없으면 건너뜀.
- `--fast`는 `platform/tests/` 아래를 `domain`(Django 없이), `seams`, 단위별(`users`, `telemetry`, `scoring`, `training`), `contract` 순서로 돌리고 그다음 `platform/tests/test_*.py`를 돌림.
- 단위 테스트의 DB는 SQLite임(`CR_DB_HOST`가 비어 있으면 `cr/settings.py`가 고름).
  PostgreSQL에만 있는 경로(`bin/backup`, `load_sqlite_store`)는 `platform/tests/test_store_postgres.py`가 PostgreSQL 컨테이너를 잠깐 띄워 시험하고, Docker가 없으면 건너뜀.
  전체를 PostgreSQL에서 돌리려면 `CR_DB_HOST`, `CR_DB_PORT`, `CR_DB_PASSWORD`를 주고 pytest를 실행함.

한 계층만 돌리기:

```bash
cd platform && ../.venv/bin/python -m pytest tests/domain -q
```

콘솔 화면을 가짜 응답(`front/mock/`)으로 띄우면 `http://localhost:5173`에서 열립니다. 화면마다 어느 파일을 고치는지는 [ARCHITECTURE.md](docs/ARCHITECTURE.md) "화면 바꾸는 법"에 있습니다.

```bash
cd front && npm ci && npm run types && npm run dev
npm run build && npx vitest run
```

워게임을 더하는 순서는 [ARCHITECTURE.md](docs/ARCHITECTURE.md) "워게임 추가"에 있습니다.

## 문서

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): 구성, 라운드 흐름, 매치업과 문제, API, 채점, 출발지 IP 소진, 보안, 코드 구조
- [CLAUDE.md](CLAUDE.md): 점수 정의("How the score works")와 작업 규칙
- [docs/OPENSTACK.md](docs/OPENSTACK.md): 클라우드 준비, 역할 이미지 굽기, 플랫폼 VM 운영
- [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md): 테스트 케이스가 흉내 내는 공격자와 range의 한계
- [bots/README.md](bots/README.md): 봇이 플레이어로 들어가는 방법
- [test/README.md](test/README.md): acceptance 테스트
- [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md): 겪은 문제와 해결
- [docs/DECISIONS.md](docs/DECISIONS.md): 지금 유효한 규칙(맨 앞)과 결정 기록
- [docs/state/now.md](docs/state/now.md): 클라우드에서 지금 도는 버전과 확인 결과
- [docs/STATE.md](docs/STATE.md): 지난 배포 기록
- [docs/specs/2026-11-19-side-split-design.md](docs/specs/2026-11-19-side-split-design.md): 2026-11-19에 승인한 처음 설계
