# DBA

DBA는 Defend & Breach Arena의 약자로, 동아리 서버 운영을 앞둔 신입 부원이 AI 에이전트와 봇의 웹 공격을 막아 보는
훈련장입니다.

동아리 서버에는 AI 에이전트와 봇의 공격이 계속 들어오지만, 운영 중인 서버로 막는 연습을 할 수는 없습니다.
이 훈련장은 OpenStack에 연습용 웹 사이트를 따로 띄우고, 라운드마다 공격 쪽과 방어 쪽에 플레이어를 하나씩
둡니다. 한쪽은 사람이 맡고,
다른 쪽은 사람이나 Agent가 맡습니다. Agent는 AI 플레이어입니다. 방어자는 Kibana에서 로그를 읽고, 터미널에서 WAF(nginx, ModSecurity,
OWASP CRS) 설정과 Suricata 룰을 고쳐 공격을 막습니다.

라운드에는 정상 고객 요청과 검색엔진 크롤러, 스캐너 요청이 함께 들어옵니다. 방어자는 그중에서 공격을
골라내야 합니다. 정상 고객의 요청을 막는 WAF 설정을 적용하면 실수 1회로 세고, 플랫폼이 직전 설정으로 되돌립니다.
실수가 3회면 라운드가 방어 실패로 끝납니다.

신입 부원은 동아리 레슨을 다 들은 뒤에 이곳에서 실전처럼 공방을 합니다. 주로 방어를 맡고, 공격이 어떻게 들어오는지 보려고 공격 쪽을 맡기도 합니다. 기존 부원은 문제를 만들고
1:1에서 상대 플레이어를 맡습니다.

목표는 사이트에서 공격자가 빼내거나 바꾸려는 데이터입니다. w1은 회원 계정, w2는 회원 DB, 게시판 관리자 권한,
보안뉴스 사진입니다. 목표를 잃었는지는 사이트의 실제 데이터로 정합니다. 라운드가 끝나면 결과 화면의 탈취 칸에 목표마다
O나 X가 나오고, 잃은 목표에는 탈취 시각이 함께 나옵니다. 점수나 합격, 불합격은 없습니다.

![방어 콘솔에서 라운드 로그를 Kibana로 보는 화면](docs/images/defence-console.png)

## 워게임

| 워게임 | 사이트 | 앱 | 구성 |
|---|---|---|---|
| `w1` | `w1.range.fsl.aps.or.kr` | `apps/board` | Django 게시판, MySQL |
| `w2` | `w2.range.fsl.aps.or.kr` | `wargames/w2/image` | 2024년 7월의 동아리 웹사이트. WordPress, PHP, MariaDB |

워게임은 관리자가 관리자 화면(`/staff`)이나 관리자 API로 만들고 고칩니다. 내용은 플랫폼의 DB에 저장되고, 고칠 때마다
버전이 하나 늘어납니다. 번호는 w1부터 w50까지이고, 번호를 주고 돌려주는 규칙은 [ARCHITECTURE.md](docs/ARCHITECTURE.md)
"용어"의 워게임에 있습니다. 자기 서비스로 워게임을 만들어 학습자가 풀게 하기까지는
[docs/WARGAME-GUIDE.md](docs/WARGAME-GUIDE.md)를 처음부터 따라 합니다.

w1과 w2는 예제입니다. `uv run bin/cloud up`은 워게임 버전이 하나도 없는 DB에 `wargames/w1/wargame.json`과
`wargames/w2/wargame.json`을 가져옵니다. target 이미지를 만드는 파일은 `wargames/w<번호>/image/`에, w1의 앱 코드는
`apps/board/`에 있습니다. w2의 사이트 파일과 DB는 저장소에 없습니다.

지금은 웹 공격만 다룹니다.

## 대전 방식

| 화면 이름 | API 이름 | 공격 | 방어 |
|---|---|---|---|
| 공격 Agent | `def_vs_bot` | AI | 사람 |
| 방어 Agent | `atk_vs_bot` | 사람 | AI |
| 1:1 | `pvp` | 사람 | 사람 |
| Sandbox | `sandbox` | 사람 | 같은 사람 |

문제는 워게임마다 하나이고, 학습자가 문제 화면에서 1:1, Agent, Sandbox 중 하나를 고릅니다. 1:1과 Agent에서는 공격이나 방어를
고릅니다. Sandbox에서는 한 사람이 공격하고 그 공격을 직접 막아 봅니다.

## 구성

플랫폼 VM 1대에서 콘솔과 API, Elasticsearch, Kibana가 돌아갑니다. 라운드는 range 하나에서 진행합니다. range는 아래 VM
4대로 된 OpenStack Heat stack입니다. 미리 만들어 둔 대기 range가 있으면 문제를 열 때 그것을 받고, 없으면 그때 만듭니다.
걸리는 시간은 [docs/state/now.md](docs/state/now.md)의 "누른 뒤 준비까지"에, 대기 range 개수를 정하는 법은 아래
[운영](#운영)에 있습니다.

| VM | 역할 |
|---|---|
| kali | 공격 박스. 공격 출발지 IP를 가짐 |
| infra | 라우터, 사이트 HTTPS를 받아 WAF로 넘기는 nginx, 모든 사이트 요청과 WAF 응답 기록, Suricata 센서, 로그 중계, 정상 고객 트래픽 |
| waf | nginx, ModSecurity, CRS |
| target | 워게임의 앱. 워게임마다 자기 이미지로 뜸(w1은 Django 게시판, w2는 WordPress) |

네트워크 구성, 라운드 흐름, 점수, 코드 구조는 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)에 있습니다.

## 요구 사항

설치 명령을 실행하는 컨트롤러 노드에는 다음이 필요합니다.

- `git`, `ssh`, `ssh-keygen`, `qemu-img`(패키지 `qemu-utils`)
- Python 3.12 이상
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- github.com, ghcr.io, pypi.org, files.pythonhosted.org, cloud-images.ubuntu.com, kali.download 접속

클라우드에는 다음이 필요합니다.

- x86_64 호스트, Kolla-Ansible 2025.1 이상, Heat. compute node는 KVM을 권장합니다.
- [외부 네트워크](docs/OPENSTACK.md#25-external-network-and-floating-ips-admin-once)와 floating IP pool, [인터넷 연결](docs/OPENSTACK.md#26-internet-egress)
- [flavor](docs/OPENSTACK.md#33-flavors-admin-once-init-chooses). `init`은 flavor를 만들지 않습니다.
- Glance의 역할 이미지 3개(kali, waf, infra)와 워게임마다 target 이미지 1개. [설치](#설치)에서 `bin/bake`로 만듭니다. 이
  클라우드가 지금 쓰는 이름은 [docs/state/now.md](docs/state/now.md)에 있습니다.
- Glance의 Kali 베이스 이미지 `cr-kali-base`. kali 역할 이미지를 이 이미지로 만듭니다. `init`이 올리지 않으므로
  [설치](#설치) 1번에서 직접 올립니다.
- w2 이미지를 만들려면 베이스 이미지 `ubuntu-22.04-20240726`도 1번에서 올립니다. w2에 넣을 `site.tar.gz`가 없으면
  필요 없습니다.
- range 사이트의 도메인(기본 `range.fsl.aps.or.kr`). 다른 도메인을 쓰는 방법은 [설치](#설치) 6번에
  있습니다. 이 이름은 range 안의 `/etc/hosts`에서만 풀리므로 공개 DNS에 A 레코드를 만들지 않습니다.
- 그 도메인이 속한 zone의 DNS를 고칠 수 있는 Cloudflare API 토큰. 컨트롤러 노드의
  `~/.cache/fsl-work/cloudflare-dns-token`에 첫 `up` 전에 저장합니다. 플랫폼 VM이 이 토큰으로
  사이트용 Let's Encrypt 와일드카드 인증서를 받고 갱신합니다([사이트 인증서](docs/OPENSTACK.md#58-the-range-sites-certificate)).

| VM | flavor 키 | 조건 |
|---|---|---|
| 플랫폼 VM | `compute.flavors.platform` | 2 vCPU, 8 GB RAM, 40 GB 디스크 이상(예: `m1.large`). 라운드 4개를 함께 돌리려면 4 vCPU, 8 GB |
| range의 VM | `compute.flavors.<역할>` | 디스크가 이미지의 `min_disk` 이상(지금 이미지는 모두 30 GB). 지정하지 않으면 `dba.small` |
| kali 이미지를 만드는 VM | `m1.medium`(`deploy/roles/kali/image.yaml`) | 디스크가 `compute.flavors.kali`의 디스크 이하(`dba.small`이면 30 GB). 더 크면 만든 이미지로 range를 띄우지 못함. 프로젝트가 쓸 수 있어야 하고 `init`은 확인하지 않음 |

프로젝트 quota는 다음 양 이상이어야 합니다. N은 동시에 서는 range 수입니다.

| 자원 | 필요한 양 |
|---|---|
| 인스턴스 | 4 + 4 × N |
| vCPU, RAM | 플랫폼 flavor 1개분 + 역할 flavor 4개분 × N + kali, waf, infra flavor 1개분씩 |
| floating IP | 1개 |
| 보안 그룹 | 9개. range 수와 상관없음. 이미지를 만드는 동안 쓰는 `cr-bake`를 남겨 두면 10개 |

4대 가운데 1대는 플랫폼 VM이고, 3대는 `up`이 역할 이미지를 compute 노드에 미리 받아 두려고 잠시 띄웠다가 지우는 VM입니다. `--replace`는 그 VM을 지운 뒤에 새 플랫폼 VM을 이전 VM 옆에 띄웁니다. 그래서 플랫폼 flavor의 vCPU나 RAM이 그 3대의 합보다 크면 그만큼 더 필요합니다.

예제 워게임 2개를 함께 설치하려면 N이 2 이상이어야 합니다. `up`이 두 워게임의 점검용 range를 동시에 띄웁니다. 플랫폼 VM을
`m1.large`로, range 2개를 `dba.small`로 띄우면 인스턴스 12개, vCPU 13개, RAM 30720 MB가 필요하고, `--replace`를 하려면 RAM이 32768 MB여야 합니다. 이미지를 만드는 동안에는
`m1.medium` VM 2대와 floating IP 1개를 더 씁니다. 계산 방법과 target VM의 메모리
측정값은 [Quotas](docs/OPENSTACK.md#32-quotas-admin-once-init-checks)와
[Flavors](docs/OPENSTACK.md#33-flavors-admin-once-init-chooses)에 있습니다.

N은 `cloud.yaml`의 `compute.max_ranges`이고, 0이면 플랫폼이 quota에서 계산합니다. `bin/cloud init`은 `max_ranges`와 1 중 큰
수로 quota를 확인합니다. compute 노드에 실제로 올라가는 range가 quota보다 적으면 올라가는 수를 `max_ranges`에 적습니다.
프로젝트 계정(member)은 노드에 남은 vCPU, RAM, 디스크를 읽을 수 없어서, 적지 않으면 range를 만들다
`No valid host was found`로 실패합니다. 적어 두면 그 수를 넘는 요청은 바로 `range_quota_full`로 거절됩니다. 지금 클라우드의
값은 [docs/state/now.md](docs/state/now.md)에 있습니다.

VM 1대에 클라우드 전체를 올려 시험하려면 [VM 1대로 시험하기](docs/OPENSTACK.md#9-try-it-in-one-vm-virtualbox-or-vmware)를 보세요.

## 설치

컨트롤러 노드에서 `kolla-ansible post-deploy`를 실행한 계정으로 설치합니다.

```bash
git clone https://github.com/Nekonic/fsl-project-mvp.git && cd fsl-project-mvp
uv run bin/cloud init
```

`init`이 끝나면 `deploy/openstack/cloud.yaml`이 생깁니다. 그다음 순서는 다음과 같습니다.

1. 새 셸을 열고 `fsl-project-mvp` 폴더에서 ssh 키를 Nova에 등록하고, 이미지를 만들 때 쓸 네트워크와 보안 그룹을 만듭니다. `admin-openrc.sh`를 읽은 셸에서는
   admin 프로젝트에 만들어지므로 쓰지 않습니다. `provider` 자리에는 외부 네트워크의 이름을, `CONTROLLER` 자리에는 컨트롤러 노드의
   IP를 적습니다.

   ```bash
   export OS_CLOUD=fsl-range
   uv run openstack keypair create --public-key ~/.ssh/fsl_claude.pub fsl-claude
   uv run openstack network create bake
   uv run openstack subnet create --network bake --subnet-range 10.20.0.0/24 --dns-nameserver 1.1.1.1 bake
   uv run openstack router create --external-gateway provider bake
   uv run openstack router add subnet bake bake
   uv run openstack security group create cr-bake
   uv run openstack security group rule create --proto tcp --dst-port 22 --remote-ip 10.20.0.0/24 cr-bake
   uv run openstack security group rule create --proto tcp --dst-port 22 --remote-ip CONTROLLER/32 cr-bake
   ```

   같은 셸에서 [이미지](docs/OPENSTACK.md#36-images)의 "Bases uploaded by hand"에 있는 명령으로 `cr-kali-base`를 올립니다. w2를 만들려면
   `ubuntu-22.04-20240726`도 올립니다.

2. 그 네트워크에 작업용 VM을 1대 띄웁니다. `bin/bake`가 이미지를 만들 VM을 같은 네트워크에 띄워 ssh로 들어가기 때문입니다. `BAKER`
   자리에는 `floating ip create`가 출력한 주소를 적습니다.

   ```bash
   uv run openstack server create --image ubuntu-24.04 --flavor m1.medium --network bake \
     --security-group cr-bake --key-name fsl-claude --wait baker
   uv run openstack floating ip create provider
   uv run openstack server add floating ip baker BAKER
   ssh -i ~/.ssh/fsl_claude ubuntu@BAKER 'mkdir -p ~/.config/openstack
     curl -LsSf https://astral.sh/uv/install.sh | sh
     git clone https://github.com/Nekonic/fsl-project-mvp.git'
   scp -i ~/.ssh/fsl_claude ~/.ssh/fsl_claude ~/.ssh/fsl_claude.pub ubuntu@BAKER:.ssh/
   scp -i ~/.ssh/fsl_claude ~/.config/openstack/clouds.yaml ubuntu@BAKER:.config/openstack/
   scp -i ~/.ssh/fsl_claude deploy/openstack/cloud.yaml ubuntu@BAKER:fsl-project-mvp/deploy/openstack/
   ```

   w2를 만들려면 `site.tar.gz`도 작업용 VM의 홈 폴더로 옮깁니다.

3. 작업용 VM의 `fsl-project-mvp` 폴더에서 역할 이미지 3개와 예제 워게임의 target 이미지를 만듭니다. `site.tar.gz`는 저장소에 없습니다. 이 파일이 없으면
   마지막 명령을 건너뛰고, 컨트롤러 노드의 `wargames/w2` 폴더를 `up` 전에 `wargames` 밖으로 옮깁니다.

   ```bash
   uv run bin/bake deploy/roles/kali
   uv run bin/bake deploy/roles/waf
   uv run bin/bake deploy/roles/infra
   uv run bin/bake wargames/w1/image
   uv run bin/bake wargames/w2/image ~/site.tar.gz
   ```

4. 역할 이미지의 이름은 작업용 VM의 `cloud.yaml`에 적힙니다. `compute.images`의 3줄을 컨트롤러 노드의 `cloud.yaml`로 옮깁니다. w1과
   w2의 이미지는 끝에 나온 id를 컨트롤러 노드의 `wargames/w<번호>/wargame.json`에 있는 `image`에 적습니다. 다 옮겼으면
   작업용 VM을 삭제합니다.

   ```bash
   uv run openstack server delete --wait baker
   uv run openstack security group delete cr-bake
   ssh-keygen -R BAKER
   ```

   작업용 VM이 쓰던 floating IP는 플랫폼 VM에 씁니다. 컨트롤러 노드의 `cloud.yaml`에서 `network.address`에 `BAKER` 주소를 적습니다. 비워 두면
   `--replace`를 할 때마다 플랫폼 주소가 바뀌고 floating IP가 2개 필요합니다. `ssh-keygen -R`은 지운 작업용 VM의 호스트 키를 잊게 합니다. 지우지
   않으면 같은 주소를 받은 플랫폼 VM에 ssh로 들어갈 때 거절됩니다.

5. 컨트롤러 노드에서 플랫폼을 띄웁니다.

   ```bash
   uv run bin/cloud up
   ```

   사이트 인증서가 아직 없으므로 처음에는 예제 워게임의 점검이 통과하지 못하고 멈춥니다.
6. 플랫폼 VM에 `ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS`로 들어가 인증서를 받습니다. `ADDRESS`는 플랫폼 VM의 floating IP입니다.
   다른 도메인을 쓰면 먼저 `/opt/cr/openstack.env`에 `CR_SITE_DOMAIN=<도메인>`을 적고 `sudo docker compose -f /opt/cr/compose.yaml up -d
   --force-recreate platform`을 돌린 뒤, 아래 명령에도 그 도메인을 적습니다. `up --replace`는 이 파일을 새로 쓰므로 그 뒤에 다시 적습니다.

   ```bash
   sudo /usr/local/sbin/cr-range-certificate range.fsl.aps.or.kr
   ```

7. 컨트롤러 노드에서 `uv run bin/cloud up`을 다시 돌립니다. 끝나면 `the range is ready; the platform is at
   http://ADDRESS:8000/`가 나옵니다. 아래 명령의 `ADDRESS`도 이 주소입니다.

### init

관리자 인증 정보는 셸에 `OS_AUTH_URL`이 있으면 셸의 `OS_*` 변수에서, 없으면 `/etc/kolla/clouds.yaml`의 `kolla-admin`
항목에서 읽습니다. 다시 실행하면 없는 것만 만듭니다.
실패했을 때의 메시지와 조치는 아래 "문제 해결"에 있습니다.

| 항목 | 동작 |
|---|---|
| 외부 네트워크 | `router:external` 네트워크를 찾음 |
| 프로젝트, 사용자 | `fsl-range` 프로젝트와 member 사용자 생성. 비밀번호는 무작위 |
| 인증 정보 | `~/.config/openstack/clouds.yaml`의 `fsl-range` 항목(0600)에 씀 |
| flavor | 플랫폼은 `compute.flavors.platform`(예시 파일은 `m1.large`)이 있고 조건에 맞으면 그것, 아니면 조건에 맞는 가장 작은 것, range의 VM은 역할마다 `compute.flavors.<역할>`(없으면 `dba.small`). private flavor는 프로젝트에 공유 |
| 베이스 이미지 | `ubuntu-24.04`가 없으면 noble amd64 클라우드 이미지를 받아 `SHA256SUMS`로 확인하고 public으로 올림 |
| quota | 플랫폼 VM과 미리 띄울 stack이 들어가는지 확인 |
| ssh 키 | `~/.ssh/fsl_claude`가 없으면 생성 |
| `cloud.yaml` | 찾은 값을 `deploy/openstack/cloud.yaml`에 씀 |

### up

`up`은 다음 순서로 진행합니다.

1. `cloud.yaml`의 `cloud`가 가리키는 `clouds.yaml` 항목으로 로그인합니다.
2. `keys.key_name` Nova 키페어가 없으면 `keys.key_file`의 공개키로 등록합니다.
3. 플랫폼 stack을 만듭니다.
4. 워게임 버전이 하나도 없는 저장소면 예제 워게임 w1, w2를 가져옵니다.
5. 공용 네트워크 `cr-mgmt`와 보안 그룹을 만들고 이전 range가 남긴 자원을 지웁니다.
6. 가져온 예제, 통과한 버전이 없는 예제, 가져오기만 하고 점검하지 않은 워게임 버전을 점검합니다. 하나라도 통과하지
   못하면 점검 줄을 출력하고 멈춥니다.
7. 워게임마다 관리자 화면의 "대기 range" 개수(기본 1)만큼 range stack을 만듭니다. 모든 워게임이 0이면
   stack을 만들지 않고, 아니면 부팅과 IDS 기본 룰 적용을 기다립니다.

실패하면 원인을 출력하고 멈춥니다. 원인을 고친 뒤 같은 명령을 다시 실행하면 멈춘 곳부터 이어 갑니다.
플랫폼 VM과 waf, infra 이미지는 apt 패키지를 카카오 미러(`mirror.kakao.com`)에서 받습니다.

### cloud.yaml

클라우드마다 다른 값은 모두 `deploy/openstack/cloud.yaml`에 적습니다. 비밀값은 넣지 않습니다. 이 파일은 `init`이
`cloud.example.yaml`을 바탕으로 만듭니다.

| 섹션 | 항목 |
|---|---|
| `cloud` | `clouds.yaml` 항목 이름 |
| `network` | 외부 네트워크, 고정 floating IP, DNS, platform과 mgmt CIDR, 플랫폼에 접속할 수 있는 대역(`allowed`) |
| `compute` | 베이스 이미지, availability zone, 동시에 설 수 있는 range 수(`max_ranges`, 0이면 quota에서 계산), 역할별 flavor와 kali, waf, infra 이미지 |
| `keys` | Nova 키페어 이름과 개인키 경로, 플랫폼의 range ssh 키 |
| `platform` | stack 이름, 저장소, ref, 공개 주소(`public_url`), 신뢰하는 프록시(`trusted_proxies`) |
| `backups` | `backups/`에 남길 백업 수 |

## 사용법

1. 브라우저로 `http://ADDRESS:8000/`에 접속해 관리자 계정 `admin` / `123456`으로 로그인합니다. 플랫폼은 이
   비밀번호를 바꾸라고 요구하지 않으므로 상단의 "비밀번호 변경"에서 직접 바꿉니다. 바꾼 뒤에는 `bin/cloud`,
   `bin/acceptance` 같은 스크립트를 실행할 때 `CR_ADMIN_PASSWORD`에 새 비밀번호를 넣습니다.
2. 부원은 `/signup`에서 가입합니다. 관리자가 상단 메뉴 "관리자"의 계정 화면(`/staff/users`)에서 승인해야 로그인할 수 있습니다.
   같은 화면에서 관리자가 아이디만 적어 계정을 추가할 수도 있습니다. 임시 비밀번호는 한 번만 보이고, 부원은 로그인한 뒤 비밀번호부터 바꿉니다.
3. 워게임은 관리자가 상단 메뉴 "관리자"의 워게임 화면(`/staff`)에서 만들고 점검합니다. 문제는 그 워게임의
   문제 탭에서 만들고 공개합니다. 순서는 [docs/WARGAME-GUIDE.md](docs/WARGAME-GUIDE.md)에 있습니다.
4. 메인 화면의 "문제"에서 문제를 고르고 "range 열기"를 누르면 range 하나를 받습니다. 준비된 range가
   없으면 그때 만들고, range 화면에 "준비 중"과 누른 뒤 지난 시간이 보입니다.
5. 대전 방식을 고릅니다. Agent를 골랐으면 역할과 Agent 난이도를 정하고 시작을 누릅니다. 1:1을 골랐으면 역할을 정하고 만들기를 누릅니다.
   상대가 메인 화면에서 참여하면 range를 연 사람이 시작을 누릅니다. Sandbox는 혼자 양쪽을 맡아 바로 시작합니다.
6. 방어 콘솔의 왼쪽 메뉴에는 Kibana, 구성도, WAF, IDS가 있습니다. WAF 파일은 WAF 터미널에서 고친 뒤
   `sudo nginx -t`와 `sudo nginx -s reload`로 적용하고, IDS 룰은 IDS 터미널에서 고친 뒤 `sudo suricata -T`와
   `sudo suricatasc -c reload-rules`로 적용합니다.
7. 공격 콘솔에는 Kali 터미널과 대상 사이트 창이 있습니다.
8. 라운드가 끝나면 결과 화면을 봅니다. 방어자는 결과 화면의 "로그 보기"로 그 라운드의 Kibana를 다시 엽니다. range를
   반납하거나 그 range에서 새 라운드를 시작하면 이 버튼이 없어집니다. 지난 라운드는 "내 기록"에 남습니다.

공격 API와 방어 API로 라운드 하나를 처음부터 끝까지 돌리는 순서는 `test/plays.py`와
[test/README.md](test/README.md)에 있습니다.

### range 상태 확인

관리자 화면의 range(`/staff/range`)에서 stack마다 워게임과 상태를 봅니다. API로 보려면 먼저 로그인합니다.

```bash
curl -s -c jar http://ADDRESS:8000/api/auth/csrf/ >/dev/null
T=$(awk '$6=="cr_csrf"{print $7}' jar)
curl -s -b jar -c jar -H "X-CSRFToken: $T" -H 'Content-Type: application/json' \
  -d '{"username": "admin", "password": "123456"}' http://ADDRESS:8000/api/auth/login/
curl -s -b jar http://ADDRESS:8000/api/staff/range/
```

stack마다 누가 받아 쓰고 있는지와 다시 만드는 상태(`refill.state`)가 나옵니다. `refill.state`가 `idle`이고 아무도 쓰고
있지 않은 stack을 새로 range를 여는 사람이 받습니다. stack의 서버 상태는 `GET /api/staff/range/pool/`로 봅니다.

## 문제 해결

원인을 고친 뒤에는 `uv run bin/cloud init`이나 `uv run bin/cloud up`을 다시 실행합니다. 다른 명령이 필요한 경우만
조치 칸에 적었습니다. 처음 돌린 `init`이 멈추면 `deploy/openstack/cloud.yaml`이 아직 없습니다. `cloud.yaml`에 적어야 하는 조치는
`cp deploy/openstack/cloud.example.yaml deploy/openstack/cloud.yaml`로 파일을 만든 뒤 적습니다.

| `init` 출력 | 조치 |
|---|---|
| `no admin credentials` | `source /etc/kolla/admin-openrc.sh` |
| `are not an admin's` | 새 셸에서 실행 |
| `no external network` | [외부 네트워크](docs/OPENSTACK.md#25-external-network-and-floating-ips-admin-once) 만들기 |
| `more than one external network` | 출력된 이름 하나를 `cloud.yaml`의 `network.external`에 적기 |
| `no flavor fits` | 출력된 `openstack flavor create` 실행 |
| `not active` | 출력된 `openstack image delete` 실행 |
| `cannot hold the platform and ... ranges` | 출력된 값만큼 `openstack quota set`을 하거나 `compute.max_ranges` 줄이기 |
| `no flavor ... for the slot role` | 있는 flavor 이름을 `compute.flavors.<역할>`에 적기. 없으면 [flavor](docs/OPENSTACK.md#33-flavors-admin-once-init-chooses)의 명령으로 만들기 |
| `no working entry fsl-range` | `uv run bin/cloud init --reset-password` 후 `uv run bin/cloud up --replace` |

| 증상 | 확인할 곳 | 조치 |
|---|---|---|
| stack이 `SETUP_FAILED`이거나 `refill.state`가 `failed` | 관리자 화면의 range(`/staff/range`)에서 그 워게임 줄에 나온 이유. VM이 남긴 실패 이유이고, stack이 지워져도 그 slot에 range가 다시 준비될 때까지 남음. target은 사이트 포트가 600초 안에 2초 연속 답하지 않으면 그 주소와 포트가 나옴 | 원인을 고친 뒤 같은 화면에서 "다시 만들기" |
| `GET /api/staff/range/pool/`의 `blocked`에 `no active image ... in Glance` | `compute.images`의 이름과 Glance의 이미지 | 이미지를 굽거나 있는 이름을 `compute.images.<역할>`에 적고 `uv run bin/cloud up` |
| stack이 `CREATE_FAILED` | 관리자 화면의 range에서 그 워게임 줄에 나온 Heat의 오류. 플랫폼은 실패한 stack을 바로 지움 | 원인을 고친 뒤 같은 화면에서 "다시 만들기" |
| 플랫폼이 응답하지 않음 | `ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS`로 들어가 `systemctl status cr-platform`, `sudo docker logs cr-platform` | |
| 플랫폼 VM에 ssh가 안 됨. `bin/cloud`는 `took no ssh`나 `cannot tell whether ... holds the platform's store`를 출력하고 멈춤 | `uv run openstack --os-cloud fsl-range server show cr-platform -c status` | `SHUTOFF`면 `uv run openstack --os-cloud fsl-range server start cr-platform`, `ACTIVE`면 `uv run openstack --os-cloud fsl-range server reboot --hard cr-platform`. VM이 없거나 `ERROR`면 [플랫폼 VM을 잃었을 때](#플랫폼-vm을-잃었을-때) |
| 플랫폼 VM의 디스크가 거의 참. Elasticsearch는 사용량이 90%를 넘으면 새 로그 인덱스를 만들지 못하고 95%를 넘으면 쓰기를 막음. 그러면 라운드의 로그가 Kibana에 나오지 않고, 결과의 요청 수가 비거나 적게 나옴 | VM에서 `df -h /`, `sudo docker system df`, `sudo du -sh /var/backups/cr` | VM에서 `sudo docker image prune -a`. 배포할 때마다 쌓인 이전 버전 이미지를 지우고, 지금 도는 이미지는 남김 |
| Agent와 붙는 라운드가 "상대 Agent 멈춤"으로 끝남 | VM에서 `sudo docker logs cr-bots 2>&1 \| grep -E 'failed [a-z_]+:'` | 줄에 `OAuth token`, `401`, `authenticate`가 있으면 [Agent 토큰](#agent-토큰)을 새로 넣음. 배포 때문에 멈춘 라운드면 새로 시작 |
| `docker ps`에 `cr-platform`이 없음 | `sudo cloud-init status --long`. VM이 인터넷에 나가지 못하면 이렇게 됨([인터넷 연결](docs/OPENSTACK.md#26-internet-egress)) | `uv run bin/cloud up --replace` |
| 플랫폼 Heat stack 생성 실패 | `bin/cloud`가 마지막에 출력한 `Heat's events`. 실패한 자원과 이유가 나옴. 실패한 stack은 명령이 지움 | |

그 밖에 겪은 문제는 [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)에 있습니다.

## 운영

| 명령 | 하는 일 |
|---|---|
| `uv run bin/cloud up` | `cloud.yaml`대로 없는 자원만 만들고 대기 range를 정한 개수에 맞춤. 그 전에 역할 이미지마다 서버를 하나 띄웠다 지워 compute 노드의 이미지 캐시에 올림 |
| `uv run bin/cloud up --refresh --ref <ref>` | 플랫폼 VM을 그대로 두고 checkout을 ref로 옮겨 이미지를 받고 컨테이너만 다시 만듦. DB, 볼륨, range는 그대로. 역할 이미지, flavor, stack 템플릿이 바뀌었을 때는 쓸 수 없음. 사이트가 1분쯤 끊기고 Agent와 붙는 라운드가 끝남 |
| `uv run bin/cloud up --replace` | 플랫폼 VM을 새로 만들고 range stack까지 맞춤. DB는 백업 후 복원. 사이트가 10분 넘게 끊김 |
| `uv run bin/cloud down` | DB 백업 후 range stack, `cr-mgmt`, 플랫폼 VM 삭제 |
| `uv run bin/bake <폴더> [파일 ...]` | 폴더 하나로 이미지를 만듦. `deploy/roles/<역할>`이면 역할 이미지를 만들어 이름을 `cloud.yaml`에 적고, 다른 폴더면 워게임의 target 이미지를 만들어 id를 찍음([이미지](docs/OPENSTACK.md#36-images)) |

`<ref>`는 브랜치, 태그, 40자리 커밋 해시 중 하나입니다. 이전 버전으로 되돌릴 때는 그 버전의 태그를 적습니다.

`--refresh`, `--replace`, `down`은 누가 range를 쓰고 있으면 그 range를 출력하고, 아무것도 바꾸지 않고 멈춥니다. 관리자 화면의
range(`/staff/range`)에서 모두 반납된 것을 보고 다시 실행합니다. 쓰는 사람이 있어도 진행하려면 `--interrupt`를 붙입니다.
플랫폼이 응답하지 않으면 묻지 않고 진행합니다.

`--replace`는 다음 순서로 진행합니다.

1. 이전 VM의 DB를 `backups/store-<UTC+9 시각>.pgdump`로 받습니다. 백업이 실패하면 아무것도 지우지 않습니다.
   `down`도 같습니다.
2. 새 플랫폼 stack을 이전 stack 옆에 다른 이름으로 만듭니다. `cr-platform`과 `cr-platform-b`를 번갈아 씁니다.
3. `network.address`의 floating IP와 `cr-mgmt` 포트(`cr-platform.mgmt`), range ssh 키(`keys.range`)를 새 VM으로 옮깁니다. 그래서
   `cr-mgmt` 주소는 그대로입니다. `network.address`가 비어 있으면 새 floating IP를 받아 플랫폼 주소가 바뀝니다. VM이 바뀌었으므로 다음에 ssh로 들어가기 전에
   `ssh-keygen -R ADDRESS`를 실행합니다.
4. DB 복원과 API 응답을 확인한 뒤에 이전 stack을 지웁니다. 중간에 실패하면 floating IP와 포트를 이전 VM에 돌려주고
   새 stack을 지웁니다.
5. 템플릿, 이미지, flavor가 같은 range stack은 그대로 씁니다. 달라진 stack은, 그 워게임의 대기 range가 정한 개수보다
   모자라면 다시 만들고 아니면 지웁니다. 개수가 0이면 모두 지웁니다.

- 플랫폼 VM은 GitHub에서 커밋을, GHCR에서 이미지를 받습니다. 그래서 push한 커밋만 올릴 수 있습니다. 재구축 단계는
  [재구축과 삭제](docs/OPENSTACK.md#53-rebuild-and-delete--lossless)에 있습니다.
- 워게임마다 대기 range 개수(기본 1)는 관리자 화면(`/staff`)에서 바꾸며 바로 적용됩니다. 모자란 만큼
  새로 만들고, 넘는 만큼 아무도 쓰지 않은 range를 지웁니다. 쓰는 중이거나 만드는 중인 range는 지우지 않습니다. 0이면
  학습자가 문제를 누를 때 range를 만듭니다. 관리자는 통과한 버전이 있는 워게임을 모두 합쳐 slot 수보다 1개
  적게까지만 올릴 수 있습니다. 새 워게임의 첫 버전이 점검을 통과할 때 이 한도에 자리가 없으면 기본값이 1 대신 0이 됩니다.
- `bin/cloud`가 쓰는 range API(`/api/staff/range/fabric/`, `/leftovers/`, `/pool/`)는
  [range](docs/OPENSTACK.md#6-the-range-substrate-openstack)에 있습니다.

### 매달 점검

실패를 알려 주는 알림은 없습니다. 한 달에 한 번 플랫폼 VM에 `ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS`로 들어가 확인합니다.

1. `systemctl --failed`에 `cr-`로 시작하는 줄이 없어야 합니다. 백업, 인증서 갱신, GeoIP 갱신이 실패하면 여기에 나오고,
   이유는 `sudo journalctl -u cr-backup.service`처럼 그 이름으로 봅니다.
2. `sudo ls -lt /var/backups/cr | head -5`에 나온 파일 4개가 오늘이나 어제 것이어야 합니다. VM 밖에 복사한 백업의 날짜도 봅니다.
3. `sudo certbot certificates`의 `VALID` 뒤가 30일보다 적으면 자동 갱신이 실패하고 있습니다. 이유는
   `sudo journalctl -u cr-certbot.service`에 있습니다.
4. `df -h /`의 `Use%`가 80%를 넘으면 `sudo docker image prune -a`로 이전 버전 이미지를 지웁니다.
5. `ls /var/run/reboot-required`에 파일이 있으면 보안 업데이트가 재부팅을 기다립니다. 아무도 range를 쓰지 않을 때
   `sudo reboot`합니다. 컨테이너는 부팅하면 저절로 켜집니다.
6. `sudo docker logs cr-bots 2>&1 | grep -E 'failed [a-z_]+:'`에 줄이 나오면 Agent가 멈춘 적이 있습니다. [Agent 토큰](#agent-토큰)이
   끝나는 날도 봅니다.

### Agent 토큰

Agent는 플랫폼 VM의 `/opt/cr/claude-oauth-token`에 든 토큰으로 Claude를 씁니다. 토큰은 만든 사람의 Claude 구독으로 동작하고 만든
날부터 1년 뒤에 끝납니다. 넣은 날은 [docs/state/now.md](docs/state/now.md)의 "Agent 토큰" 줄에 적습니다.

1. Claude Code를 설치한 PC에서 `claude setup-token`을 실행하고 브라우저에서 로그인합니다. 토큰은 터미널에 한 번만 나옵니다.
2. 플랫폼 VM에서 다음 명령을 실행하고, 토큰을 붙여 넣은 뒤 Enter와 Ctrl+D를 누릅니다. 이 파일은 컨테이너의 계정(uid 10001)이
   읽으므로 새로 만들거나 `chown`하지 않습니다.

   ```bash
   sudo sh -c 'cat > /opt/cr/claude-oauth-token'
   ```

3. `sudo docker compose -f /opt/cr/compose.yaml restart bots`로 새 토큰을 읽게 합니다. 이때 진행 중인 Agent 라운드는 끝납니다.
4. 문제를 열고 Agent와 방어로 라운드를 시작해 라운드 로그에 공격이 쌓이는지 봅니다.

## 포트

| 포트 | 서비스 | 누가 쓰나 |
|---|---|---|
| 8000 | 콘솔, `/api/`, Kibana(`/kibana/`), 터미널(`/vm-terminal/`), 대상 사이트 창(`/site/<라운드 id>/<host>/<path>`) | 브라우저, 봇, `test/`, `bin/` |
| 2222 | SSH 점프 호스트(플랫폼 컨테이너 안 sshd) | Agent와 acceptance 테스트의 `ssh`. 공유기에서 열지 않음. 셸 없이 포워딩만. 공격 플레이어는 Kali 22번, 방어 플레이어는 WAF 22번과 infra 22번(`analyst`) |
| 5140/tcp | collector | range infra VM의 log-server, `cr-mgmt`에서만 |
| 5141/tcp | 박스 알림(플랫폼 컨테이너 안) | range infra VM의 log-server가 kali, waf, infra의 `cr_notice` 줄을 넘김, `cr-mgmt`에서만 |
| 5601 | Kibana 직접 접속, VM loopback 전용 | ssh 터널. 인증 없음 |
| 9200 | Elasticsearch, VM loopback 전용 | acceptance 테스트. 인증 없음 |

- 플랫폼 VM의 보안 그룹은 22, 80, 443, 2222, 8000을 `network.allowed` 대역에만 엽니다. 기본값은
  `0.0.0.0/0`입니다. 80과 443은 플랫폼이 직접 TLS를 받을 때만 쓰고, 컨테이너는 기본으로 이 둘을 열지 않습니다
  ([HTTPS](docs/OPENSTACK.md#57-the-public-address-over-https)).
- 사이트 이름 `w<번호>.range.fsl.aps.or.kr`은 Kali와 infra의 `/etc/hosts`에서 edge의 주소 121.134.88.42로 풀리고,
  그 주소에는 range 안에서만 닿습니다. 사이트는 `https://`로만 받고 80은 https로 넘깁니다. 공격 플레이어가 사이트 창에서 보낸 요청은 공격 API와 같은 길로 나갑니다. 방어 플레이어의 요청은 infra
  VM에서 고객 주소로 나가고, 공격 행동으로 세지 않습니다.
- 사이트 창이 붙이는 보안 헤더는 [ARCHITECTURE.md](docs/ARCHITECTURE.md) "보안"에 있습니다.
- API 계약은 `openapi/schema.yaml`입니다.

## 백업과 복원

DB는 플랫폼 VM의 `cr-postgres` 컨테이너(PostgreSQL 18.4, 볼륨 `cr_storedata`)입니다. 계정, range 사용 기록, 라운드,
공격 기록, 탐지 기록, 목표, 룰 버전, 룰 테스트, 워게임 버전이 여기에 있습니다. 워게임 버전 점검이 기록한 probes는
볼륨 `cr_platformdata`의 `/data/probes`에 있고, 백업은 이것도 같은 시각 이름으로 함께 받습니다. Elasticsearch 데이터는
백업하지 않습니다. 로그 인덱스는 rollover 뒤 30일이 지나면 Elasticsearch가 지웁니다(`docs/DECISIONS.md` 2026-12-15).

### 매일 백업

플랫폼 VM의 `cr-backup.timer`가 매일 04:00(UTC+9)에 VM 안에서 root로 `bin/backup --into /var/backups/cr --keep 14`를
돌립니다. 아래 백업과 같은 `store-<시각>.pgdump`, `probes-<시각>.tar`, `keys-<시각>.tar`, `certificates-<시각>.tar`가
`/var/backups/cr`(root만 읽음)에 쌓이고 최근 14개만 남습니다. VM이 꺼져 있던 날은 다음 부팅 때 받습니다. 결과는
`sudo journalctl -u cr-backup.service`에 있습니다.

이 백업은 플랫폼 VM의 디스크에만 있어서 VM을 잃으면 함께 없어집니다. 이 클라우드 밖의 PC에서 하루에 한 번(cron 등) 다음
명령으로 가장 최근 백업을 복사합니다. 비밀번호 해시와 키가 들어 있으므로 다른 사람이 읽지 못하는 디렉터리에 둡니다.
하루치가 300 MB쯤이라 오래된 파일은 지웁니다.

```bash
ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS "sudo sh -c 'cd /var/backups/cr && ls -t | head -4 | tar -cT -'" | tar -xC backups/
```

### 백업

```bash
CR_STORE_EXEC="ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS sudo docker exec -i cr-postgres bash -s" \
CR_PROBES_EXEC="ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS sudo docker compose -f /opt/cr/compose.yaml run --rm --no-deps -T --user cr --entrypoint bash data -s" \
CR_KEYS_EXEC="ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS sudo docker compose -f /opt/cr/compose.yaml run --rm --no-deps -T --user root --entrypoint bash data -s" \
CR_CERTIFICATES_EXEC="ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS sudo bash -s" \
  bin/backup --keep 2
```

- 플랫폼이 도는 동안 `pg_dump` custom format으로 받아 `backups/store-<UTC+9 시각>.pgdump`에 저장합니다.
- 이어서 `/data/probes`를 tar로 받아 `backups/probes-<같은 시각>.tar`에 저장합니다. `data` 서비스의 새 컨테이너로
  볼륨을 읽으므로 `platform`이 멈춰 있어도 됩니다.
- 다음으로 jump host 키가 든 `/data/jump`, 로그인 세션에 서명하는 키 `/data/secret-key`, range 키 `id_ed25519`와
  slot VM의 `known_hosts`가 든 `/data/ssh`를 root로 받아 `backups/keys-<같은 시각>.tar`(0600)에 저장합니다.
  jump host 키는 root만 읽을 수 있어서 `CR_KEYS_EXEC`는 `--user root`로 들어갑니다. 3개 가운데 없는 것은 빼고 받고, 받은 것의
  경로를 출력합니다.
- `CR_CERTIFICATES_EXEC`가 있으면 플랫폼 VM의 `/etc/letsencrypt`를 tar로 받아 `backups/certificates-<같은 시각>.tar`(0600)에
  저장합니다. 계정 키와 인증서 키가 들어 있습니다. 인증서가 없는 VM이면 만들지 않습니다.
- tar를 하나라도 받지 못하면 방금 받은 `store-<시각>.pgdump`, `probes-<시각>.tar`, `keys-<시각>.tar`도 지우고 실패로
  끝나므로, probes나 키나 인증서가 빠진 store가 가장 새 백업으로 남지 않습니다.
- 컨테이너 안에서 `pg_restore --list`로 읽히는지 확인한 뒤에만 이 이름을 붙입니다.
- 첫 계정 하나와 워게임, 워게임 버전 말고 아무 행도 없는 DB는 백업하지 않고, 이전 백업도 지우지 않습니다.
- `--keep`(기본 1)보다 많은 이전 백업은 지웁니다. 예전 UTC 이름(`...Z.pgdump`)도 시각 순서로 함께 셉니다.
  손으로 이름 붙인 파일과 예전 SQLite 백업(`db-<시각>.sqlite3`)은 지우지 않습니다.

### 복원

DB 내용 전체를 한 트랜잭션으로 바꾸고, 같은 시각의 `probes-<시각>.tar`가 옆에 있으면 `/data/probes`도 그것으로 바꿉니다.
옆에 없으면 그 파일 이름과 `/data/probes`를 그대로 두었다는 줄을 출력합니다. `bin/cloud up --replace`의 복원도 같은 줄을 출력합니다.
같은 시각의 `keys-<시각>.tar`가 옆에 있으면 `/data/jump`, `/data/secret-key`, `/data/ssh` 가운데 그 tar에 든 것을 통째로
바꾸고 파일 주인과 권한은 백업한 그대로 둡니다. 옆에 없으면 키를 그대로 두었다는 줄을 출력합니다.
`certificates-<시각>.tar`가 옆에 있고 `CR_CERTIFICATES_EXEC`가 있으면 `/etc/letsencrypt`도 바꾸고 인증서마다 deploy hook을 다시 돌립니다.

```bash
ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS 'cd /opt/cr && sudo docker compose stop platform'
CR_STORE_EXEC="ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS sudo docker exec -i cr-postgres bash -s" \
CR_PROBES_EXEC="ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS sudo docker compose -f /opt/cr/compose.yaml run --rm --no-deps -T --user cr --entrypoint bash data -s" \
CR_KEYS_EXEC="ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS sudo docker compose -f /opt/cr/compose.yaml run --rm --no-deps -T --user root --entrypoint bash data -s" \
CR_CERTIFICATES_EXEC="ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS sudo bash -s" \
  bin/backup --restore backups/store-20261126T110000+0900.pgdump
ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS 'cd /opt/cr && sudo docker compose start platform'
```

매일 백업 하나로 되돌릴 때는 VM 안에서 같은 명령을 돌립니다.

```bash
ssh -i ~/.ssh/fsl_claude ubuntu@ADDRESS
cd /opt/cr && sudo docker compose stop platform
sudo CR_CERTIFICATES_EXEC="bash -s" bin/backup --restore /var/backups/cr/store-20261215T040000+0900.pgdump
sudo docker compose start platform
```

`platform`을 먼저 멈춰야 합니다. 남은 연결이 잠금을 쥐고 있으면 복원은 그 잠금을 300초까지 기다리고,
그래도 풀리지 않으면 DB를 그대로 두고 실패합니다.

### 플랫폼 VM을 잃었을 때

VM이 없어졌거나 다시 켜도 ssh가 되지 않으면 VM을 새로 만들고 가장 최근 백업을 복원합니다. 백업 뒤에 생긴 계정, 문제, 워게임
버전, 라운드 기록은 돌아오지 않습니다. `bin/cloud`를 실행하는 컴퓨터에서 다음을 차례로 합니다.

1. VM 밖에 복사해 둔 백업에서 시각이 가장 최근인 `store-`, `probes-`, `keys-`, `certificates-` 파일 4개를 저장소의 `backups/`에
   넣습니다.
2. `uv run openstack --os-cloud fsl-range stack list`에서 플랫폼 stack 이름을 봅니다. `cr-platform`이나 `cr-platform-b`입니다.
3. `uv run openstack --os-cloud fsl-range stack delete --yes --wait <stack 이름>`을 실행합니다. 이전 VM의 디스크가 함께 지워지므로
   1번의 파일이 있는지 먼저 확인합니다.
4. `uv run bin/cloud up`을 실행합니다. `restoring ...` 줄에 1번에서 넣은 파일이 나와야 합니다.
5. `ssh-keygen -R ADDRESS`로 이전 VM의 호스트 키를 지웁니다. 백업에는 Agent 토큰이 없으므로 [Agent 토큰](#agent-토큰)대로 다시 넣습니다.

## 개발

로컬에서는 단위 테스트만 돌립니다. range는 OpenStack에만 있습니다.

```bash
uv sync --frozen
git config core.hooksPath .githooks
```

| 명령 | 언제 |
|---|---|
| `bin/verify` | push 전에 한 번, 커밋한 뒤. 스키마, 단위 테스트와 API 테스트 전체, front. `origin/dev`와 견주어 문서만 바뀌었으면 문서를 읽는 테스트만 돌림 |
| `.venv/bin/python bin/acceptance --only <모듈>` | range에 닿는 코드를 바꿨을 때. 바뀐 코드가 닿는 `test/` 모듈만 실제 range에서 돌림 |
| `CR_FINAL_CHECK=1 .venv/bin/python bin/acceptance --only <group>` | 플랫폼 VM에서 acceptance(`test/`)를 1시간 안에 끝나는 묶음으로 나눠 돌림. 주소 기본값은 `http://localhost:8000`([test/README.md](test/README.md)) |

`CR_FINAL_CHECK` 규칙과 `main`에 올리기 전의 최종 검사는 [CLAUDE.md](CLAUDE.md) "Verifying"에, git hook이 막는 것은
[docs/DECISIONS.md](docs/DECISIONS.md) 맨 위 "Process"에 있습니다.

- `bin/verify`는 먼저 `openapi/schema.yaml`을 다시 내보내(`manage.py spectacular`) 저장된 파일과 비교합니다. 다르면
  내보낸 스키마를 파일에 써 두고 실패로 끝나므로, 그 파일을 바뀐 코드와 함께 커밋하고 다시 돌립니다.
- 단위 테스트 다음에 `front/`를 타입 검사하고 빌드한 뒤 vitest를 돌립니다. node가 없으면 건너뜁니다.
- 문서는 `docs/` 아래 파일과 `.md` 파일입니다. `bots/`의 `.md`는 Agent가 읽는 프롬프트라 코드로 칩니다. 문서를 읽는
  테스트를 새로 만들면 `bin/verify`의 `DOCUMENT_TESTS`에 더합니다. 빠뜨리면 그 테스트는 문서만 바꾼 push에서
  돌지 않고, CI가 `dev`에서 전체를 돌릴 때 실패합니다.
- vitest 설정의 `isolate: false`로 한 worker의 테스트 파일들이 모듈과 happy-dom 창을 함께 씁니다.
  `src/testing/setup.ts`가 테스트가 끝날 때마다 모듈에 남은 값, storage, 쿠키, 주소, 화면을 지웁니다. 값을 모듈
  수준에 두고 바꾸는 파일에는 그 값을 비우는 `forget…` 함수를 만들어 setup에서 부릅니다.
  `src/testing/setup.test.ts`는 모듈 수준에 `let`이나 빈 Map, Set(`new Map()`)을 둔 파일 가운데 setup이 `forget…`
  함수를 부르지 않는 파일이 있으면 실패합니다. 모듈 수준의 배열과 객체는 찾지 않고, 함수가 값을 모두 비우는지도
  보지 않습니다.
- 화면 테스트는 `src/testing/serve.ts`의 `serve`로 API 응답을 정하고, 라운드 화면은 `src/testing/round.ts`의
  `serveRound`로 엽니다. 버튼과 입력 칸은 `src/testing/page.ts`로 찾습니다.
- `npm run layout`은 vite 개발 서버와 가짜 응답으로 콘솔을 Chromium에 띄워 배치 검사 33개를 돌립니다.
  `bin/verify`와 CI는 돌리지 않으므로 콘솔 배치를 바꾸면 직접 돌립니다.
- `platform/tests/` 아래 테스트 파일은 프로세스 4개에 나눠 동시에 돌립니다. CPU가 4개보다 적으면 CPU 수만큼 띄우고, `domain`은 Django 없이 따로 돌립니다. 파일은
  `platform/tests/durations.json`에 적힌 파일별 실행 시간으로 나누고, 적히지 않은 파일은 적힌 시간의 중앙값으로
  칩니다. 실패한 프로세스는 pytest 출력을 모두 보여 줍니다.
- 테스트 파일이 많이 바뀌면 `CR_UNIT_DURATIONS=platform/tests/durations.json`을 붙여 `bin/verify`를 돌린 뒤 다시 써진
  `durations.json`을 커밋합니다.
- 단위 테스트의 DB는 SQLite입니다. `CR_DB_HOST`가 비어 있으면 `cr/settings.py`가 SQLite를 고릅니다.
  PostgreSQL에만 있는 경로(`bin/backup`)는 `platform/tests/test_store_postgres.py`가 PostgreSQL 컨테이너를 잠깐
  띄워 시험합니다. 전체를 PostgreSQL에서 돌리려면 `CR_DB_HOST`, `CR_DB_PORT`, `CR_DB_PASSWORD`를 주고 pytest를
  실행합니다.
- 컨테이너를 띄우는 테스트는 다음과 같습니다. Docker나 표의 마지막 칸에 적은 것이 없으면 건너뜁니다.

  | 테스트(`platform/tests/`) | 컨테이너 | Docker 말고 필요한 것 |
  |---|---|---|
  | `test_store_postgres.py` | PostgreSQL | |
  | `test_front.py`, `test_access_log.py`, `test_waf_scratch.py` | `nginx:1.27` | |
  | `seams/test_edge.py` | `nginx:1.27` | 호스트의 `nft`, `ip`, `nsenter`, `unshare` |
  | `test_log_relay.py` | `nginx:1.27` | 호스트의 `rsyslogd`, `logger`, `python3` |
  | `seams/test_suricata_replay.py` | `platform/cr/config.py`의 `SURICATA_IMAGE` | 미리 받아 둔 그 이미지 |

  `seams/test_platform_vm.py`와 `seams/test_openstack_ssh.py`는 호스트의 `sshd`를 쓰고, `sshd`가 없으면 실패합니다.

- `platform/pytest.ini`가 `--no-migrations`를 주므로 pytest-django는 단위 테스트의 DB를 마이그레이션 없이 모델에서
  바로 만듭니다. 마이그레이션은 `test_store_postgres.py`, `test_migrations_complete.py`, `users/test_first_account.py`가
  따로 돌려 시험합니다.

한 계층만 돌릴 때:

```bash
cd platform && ../.venv/bin/python -m pytest tests/domain -q
```

콘솔 화면을 가짜 응답(`front/mock/`)으로 띄우면 `http://localhost:5173`에서 열립니다. 화면마다 고칠 파일은
[ARCHITECTURE.md](docs/ARCHITECTURE.md) "화면 바꾸는 법"에 있습니다.

```bash
cd front && npm ci && npm run types && npm run dev
npm run build && npx vitest run
npm run layout
```

워게임을 더하는 순서는 [docs/WARGAME-GUIDE.md](docs/WARGAME-GUIDE.md)에 있고, 화면 없이 API로 넣는 법은
[ARCHITECTURE.md](docs/ARCHITECTURE.md) "워게임 추가"에 있습니다.

## 문서

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): 구성, 라운드 흐름, 매치업과 문제, API, 점수, 출발지 IP 소진, 보안, 코드 구조
- [CLAUDE.md](CLAUDE.md): 지켜야 할 것과 작업 규칙. 점수 정의는 [docs/DECISIONS.md](docs/DECISIONS.md) 맨 위 "Scoring"과 "Defence"
- [docs/OPENSTACK.md](docs/OPENSTACK.md): 클라우드 준비, 역할 이미지 굽기, 플랫폼 VM 운영
- [docs/WARGAME-GUIDE.md](docs/WARGAME-GUIDE.md): 워게임 만들기. target 이미지부터 워게임 화면, 점검, 문제, 직접 해보기, 막힐 때까지
- [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md): 테스트 케이스가 흉내 내는 공격자와 range의 한계
- [bots/README.md](bots/README.md): Agent가 플레이어로 들어가는 방법
- [test/README.md](test/README.md): acceptance 테스트
- [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md): 겪은 문제와 해결
- [docs/DECISIONS.md](docs/DECISIONS.md): 지금 유효한 규칙(맨 앞)과 결정 기록
- [docs/state/now.md](docs/state/now.md): 클라우드에서 지금 도는 버전과 확인 결과
- [docs/STATE.md](docs/STATE.md): 지난 배포 기록
- [docs/specs/2026-11-19-side-split-design.md](docs/specs/2026-11-19-side-split-design.md): 2026-11-19에 승인한 처음 설계
