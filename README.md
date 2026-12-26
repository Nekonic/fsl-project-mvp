# DBA

DBA(Defend & Breach Arena)는 동아리 서버를 맡기 전에 웹 공격을 막는 연습을 하는 훈련장입니다. OpenStack에 연습용 웹 사이트를
띄우고, 한쪽은 공격하고 다른 쪽은 방어합니다. 상대는 다른 부원이거나 AI Agent입니다.

방어하는 사람은 Kibana에서 로그를 보고, 터미널에서 WAF(nginx, ModSecurity, OWASP CRS) 설정과 Suricata 룰을 고쳐 공격을
막습니다. 사이트에는 정상 고객, 검색엔진 크롤러, 스캐너의 요청도 계속 들어옵니다. 정상 고객의 요청을 막으면 실수 1회로 세고, WAF
설정이 이전 상태로 돌아갑니다. 3번째 실수에서 라운드가 방어 실패로 끝납니다.

공격하는 사람은 Kali 터미널에서 사이트를 공격합니다. 목표는 회원 계정이나 게시판 관리자 권한처럼 문제에 적힌 데이터입니다. 라운드가
끝나면 목표마다 탈취됐는지 O와 X로 나오고, 탈취된 시각도 나옵니다.

![방어 콘솔에서 라운드 로그를 Kibana로 보는 화면](docs/images/defence-console.png)

## 워게임

DBA를 설치하면 예제 워게임 2개가 들어 있습니다.

| 번호 | 사이트 | 소프트웨어 | 공격 목표 |
|---|---|---|---|
| w1 | 커뮤니티 게시판 | Django, MySQL | 회원 계정 |
| w2 | 동아리 웹사이트 | WordPress, PHP, MariaDB(2024년 7월 버전) | 회원 DB, 게시판 관리자 권한, 보안뉴스 사진 |

자기 사이트로 워게임을 만드는 순서는 [워게임 만들기 가이드](docs/WARGAME-GUIDE.md)에 있습니다.

## 대전 방식

문제를 열고 다음 중 하나를 고릅니다.

| 방식 | 내용 |
|---|---|
| 1:1 | 다른 부원과 공격과 방어를 나눠 맡음 |
| Agent | AI Agent를 상대로 공격이나 방어를 맡음 |
| Sandbox | 혼자 공격하고 그 공격을 직접 막아 봄 |

## 구성

플랫폼 VM 1대에서 웹 화면과 API, Elasticsearch, Kibana가 돌아갑니다.

문제를 열면 학습자는 자기만 쓰는 VM 4대를 받습니다. 이 VM 4대를 range라고 부릅니다.

| VM | 역할 |
|---|---|
| kali | 공격하는 사람이 쓰는 Kali Linux |
| waf | 사이트 앞에서 공격 요청을 막는 웹 방화벽. nginx, ModSecurity, OWASP CRS |
| infra | 라우터. IDS(Suricata)가 여기서 돌고, 정상 고객의 요청도 여기서 보냄 |
| target | 공격받는 웹 사이트 |

미리 만들어 둔 range가 있으면 2초 안팎에 받고, 없으면 그 시점에 만들기 시작해서 1분쯤 걸립니다. 미리 만들어 둘 range의 수는 관리자
화면에서 정합니다.

## 요구 사항

### OpenStack

Kolla-Ansible 2025.1 이상으로 설치한 x86_64 클라우드에 다음이 있어야 합니다. Cinder, Octavia, Designate는 쓰지 않습니다.

| 항목 | 조건 |
|---|---|
| 서비스 | Keystone, Glance, Nova, Placement, Neutron, Heat |
| compute 노드 | KVM 권장 |
| 네트워크 | 인터넷에 연결된 외부 네트워크와 floating IP 2개. 만드는 방법은 [외부 네트워크](docs/OPENSTACK.md#25-external-network-and-floating-ips-admin-once)에 있음 |

다음 flavor 3개도 있어야 합니다. 없으면 OpenStack 관리자 계정으로 만듭니다.

```bash
openstack flavor create --vcpus 2 --ram 8192 --disk 60 m1.large    # 플랫폼 VM
openstack flavor create --vcpus 2 --ram 4096 --disk 30 m1.medium   # 이미지를 만드는 VM
openstack flavor create --vcpus 1 --ram 2048 --disk 30 dba.small   # range의 VM
```

프로젝트의 quota는 동시에 띄울 range 수에 따라 정합니다. 예제 워게임 2개를 설치하려면 range가 2개 이상이어야 합니다.

| 동시에 띄울 range | VM | vCPU | RAM |
|---|---|---|---|
| 2개 | 14 | 17 | 40 GB |
| 4개 | 22 | 25 | 56 GB |

보안 그룹은 10개까지 만들 수 있어야 합니다. range 4개가 함께 라운드를 하면 플랫폼 VM에 vCPU가 4개 필요합니다.

### 설치 명령을 실행하는 컴퓨터

OpenStack 컨트롤러 노드에서 `kolla-ansible post-deploy`를 실행한 계정으로 설치합니다. 인터넷에 연결되어 있고 다음이 설치되어 있어야
합니다.

- `git`, `ssh`, `qemu-utils`
- Python 3.12 이상
- [uv](https://docs.astral.sh/uv/getting-started/installation/)

## 설치

1. 저장소를 받고 OpenStack 프로젝트를 만듭니다.

   ```bash
   git clone https://github.com/Nekonic/fsl-project-mvp.git
   cd fsl-project-mvp
   uv run bin/cloud init
   ```

   `init`은 `fsl-range` 프로젝트와 계정, ssh 키, Ubuntu 이미지, 설정 파일 `deploy/openstack/cloud.yaml`을 만듭니다. 실패하면 이유를
   고치고 다시 실행합니다. 메시지마다 고치는 방법은 [문제 해결](#문제-해결)에 있습니다.

2. 새 셸을 열고, 이미지를 만들 네트워크와 보안 그룹을 만듭니다. 첫 3줄의 값은 자기 환경에 맞게 고칩니다.

   ```bash
   export OS_CLOUD=fsl-range
   EXTERNAL=provider        # 외부 네트워크의 이름
   CONTROLLER=192.0.2.10    # 이 컴퓨터의 IP
   cd fsl-project-mvp
   uv run openstack keypair create --public-key ~/.ssh/fsl_claude.pub fsl-claude
   uv run openstack network create bake
   uv run openstack subnet create --network bake --subnet-range 10.20.0.0/24 --dns-nameserver 8.8.8.8 bake
   uv run openstack router create --external-gateway $EXTERNAL bake
   uv run openstack router add subnet bake bake
   uv run openstack security group create cr-bake
   uv run openstack security group rule create --proto tcp --dst-port 22 --remote-ip 10.20.0.0/24 cr-bake
   uv run openstack security group rule create --proto tcp --dst-port 22 --remote-ip $CONTROLLER/32 cr-bake
   ```

3. Kali 이미지를 받아 OpenStack에 올립니다. 5번에서 range의 kali VM을 만들 때 씁니다. 디스크가 2 GB 필요하고 4분쯤 걸립니다.

   ```bash
   F=kali-linux-2026.3-cloud-genericcloud-amd64.tar.xz
   curl -fLO https://kali.download/cloud-images/kali-2026.3/$F
   curl -fLO https://kali.download/cloud-images/kali-2026.3/SHA256SUMS
   sha256sum --ignore-missing -c SHA256SUMS
   tar -xOf $F disk.raw | cp --sparse=always /dev/stdin disk.raw
   qemu-img convert -c -O qcow2 disk.raw cr-kali-base.qcow2
   uv run openstack image create --disk-format qcow2 --container-format bare --min-disk 25 \
     --file cr-kali-base.qcow2 cr-kali-base
   ```

4. 이미지를 만드는 명령을 실행할 VM을 띄웁니다. 이 VM을 개발 VM이라고 부릅니다. `floating ip create`가 출력한 주소를 `DEV`에
   넣습니다.

   ```bash
   uv run openstack server create --image ubuntu-24.04 --flavor m1.medium --network bake \
     --security-group cr-bake --key-name fsl-claude --wait dev
   DEV=$(uv run openstack floating ip create $EXTERNAL -f value -c floating_ip_address)
   uv run openstack server add floating ip dev $DEV
   ssh -i ~/.ssh/fsl_claude ubuntu@$DEV 'mkdir -p ~/.config/openstack
     curl -LsSf https://astral.sh/uv/install.sh | sh
     git clone https://github.com/Nekonic/fsl-project-mvp.git'
   scp -i ~/.ssh/fsl_claude ~/.ssh/fsl_claude ~/.ssh/fsl_claude.pub ubuntu@$DEV:.ssh/
   scp -i ~/.ssh/fsl_claude ~/.config/openstack/clouds.yaml ubuntu@$DEV:.config/openstack/
   scp -i ~/.ssh/fsl_claude deploy/openstack/cloud.yaml ubuntu@$DEV:fsl-project-mvp/deploy/openstack/
   ```

5. 개발 VM에 `ssh -i ~/.ssh/fsl_claude ubuntu@$DEV`로 들어가 이미지 4개를 차례로 만듭니다. 1시간 40분쯤 걸립니다.

   ```bash
   cd fsl-project-mvp
   uv run bin/bake deploy/roles/kali
   uv run bin/bake deploy/roles/waf
   uv run bin/bake deploy/roles/infra
   uv run bin/bake wargames/w1/image
   ```

   w2의 이미지에는 동아리 사이트의 파일 `site.tar.gz`가 필요합니다. 공개 저장소에는 올리지 않은 파일입니다. 이 파일이 있으면
   [w2 이미지](docs/OPENSTACK.md#36-images)를 보고 만들고, 없으면 컨트롤러 노드에서 `wargames/w2` 폴더를 저장소 밖으로 옮깁니다.

6. 개발 VM에서 만든 이미지를 컨트롤러 노드의 설정 파일에 적습니다.

   - 개발 VM의 `deploy/openstack/cloud.yaml`에서 `images:` 아래 3줄(`kali`, `waf`, `infra`)을 컨트롤러 노드의 `cloud.yaml`에 옮깁니다.
   - w1 이미지를 만들 때 마지막 줄에 나온 `id`를 `wargames/w1/wargame.json`의 `"image"`에 적습니다.

7. 컨트롤러 노드의 `cloud.yaml`에 다음 값을 적습니다.

   | 항목 | 값 |
   |---|---|
   | `network.address` | 플랫폼이 쓸 주소. `uv run openstack floating ip create $EXTERNAL`이 출력한 주소 |
   | `platform.site_domain` | range 안에서 사이트 주소에 쓸 도메인. `range.example.com`으로 적으면 w1의 주소는 `w1.range.example.com`이 됨. DNS에 등록하지 않아도 됨 |
   | `compute.max_ranges` | 동시에 띄울 range 수 |

8. 컨트롤러 노드에서 플랫폼을 띄웁니다.

   ```bash
   uv run bin/cloud up
   ```

   플랫폼 VM을 만들고 예제 워게임을 점검한 뒤 range를 미리 만들어 둡니다. 끝나면 `the range is ready; the platform is at
   http://주소:8000/`이 나옵니다. 실패하면 이유를 고치고 같은 명령을 다시 실행합니다.

9. 브라우저에서 8번에 나온 주소를 열고 `admin` / `123456`으로 로그인한 뒤, 상단 메뉴에서 비밀번호를 바꿉니다. 바꾼 뒤에 `bin/cloud`를
   쓸 때는 새 비밀번호를 환경 변수로 알려 줍니다.

   ```bash
   export CR_ADMIN_PASSWORD='새 비밀번호'
   ```

10. AI Agent를 쓰려면 [Agent 토큰](#agent-토큰)을 넣습니다.

개발 VM은 새 워게임의 이미지를 만들 때 다시 씁니다. 워게임을 더 만들지 않으면 `uv run openstack server delete dev`로 지웁니다.

## 사용법

1. 부원이 `/signup`에서 가입하면 관리자가 관리자 메뉴의 계정에서 승인합니다. 관리자가 직접 계정을 추가할 수도 있습니다.
2. 메인 화면에서 문제를 고르고 range 열기를 누릅니다.
3. 1:1, Agent, Sandbox 중 하나와 공격이나 방어를 고르고 시작합니다. 1:1은 상대가 메인 화면에서 참여한 뒤에 시작합니다.
4. 방어하는 사람은 왼쪽 메뉴에서 Kibana, WAF 터미널, IDS 터미널을 엽니다. 고친 설정은 다음 명령으로 적용합니다.

   | 설정 | 확인 | 적용 |
   |---|---|---|
   | WAF | `sudo nginx -t` | `sudo nginx -s reload` |
   | IDS | `sudo suricata -T` | `sudo suricatasc -c reload-rules` |

5. 공격하는 사람은 Kali 터미널과 사이트 창을 씁니다. 빼낸 데이터는 제출에 붙여 넣습니다.
6. 라운드가 끝나면 결과 화면이 열립니다. 지난 결과는 내 기록에 남습니다.

## 문제 해결

`bin/cloud init`이 멈췄을 때는 출력된 메시지에 따라 고칩니다. `cloud.yaml`이 아직 없으면
`cp deploy/openstack/cloud.example.yaml deploy/openstack/cloud.yaml`로 만들고 고칩니다.

| 메시지 | 해결 |
|---|---|
| `no admin credentials` | `source /etc/kolla/admin-openrc.sh`를 실행함 |
| `are not an admin's` | 새 셸에서 실행함 |
| `no external network` | [외부 네트워크](docs/OPENSTACK.md#25-external-network-and-floating-ips-admin-once)를 만듦 |
| `more than one external network` | 쓸 네트워크의 이름을 `cloud.yaml`의 `network.external`에 적음 |
| `no flavor fits` | 출력된 `openstack flavor create` 명령을 실행함 |
| `not active` | 출력된 `openstack image delete` 명령을 실행함 |
| `cannot hold the platform and ... ranges` | 출력된 값만큼 quota를 늘리거나 `compute.max_ranges`를 줄임 |
| `no working entry fsl-range` | `uv run bin/cloud init --reset-password`와 `uv run bin/cloud up --replace`를 차례로 실행함 |

설치한 뒤에 생기는 문제는 다음과 같습니다. 명령은 `ssh -i ~/.ssh/fsl_claude ubuntu@주소`로 플랫폼 VM에 들어가 실행합니다.

| 증상 | 해결 |
|---|---|
| range가 만들어지지 않음 | 관리자 메뉴의 range에서 이유를 보고, 고친 뒤 다시 만들기를 누름. `No valid host was found`는 compute 노드의 자원이 모자랄 때 나오므로 `compute.max_ranges`를 줄이고 `uv run bin/cloud up`을 실행함 |
| 사이트가 열리지 않음 | `sudo docker logs cr-platform`에서 이유를 봄 |
| 플랫폼 VM에 ssh로 들어가지지 않음 | 컨트롤러 노드에서 `uv run openstack --os-cloud fsl-range server reboot --hard cr-platform`을 실행함. 그래도 안 되면 [플랫폼 VM을 잃었을 때](#플랫폼-vm을-잃었을-때)를 따름 |
| 라운드의 로그가 Kibana에 나오지 않음 | `df -h /`를 봄. 90%를 넘었으면 `sudo docker image prune -a`로 쓰지 않는 이미지를 지움 |
| 라운드가 상대 Agent 멈춤으로 끝남 | `sudo docker logs cr-bots`에 `401`이나 `OAuth token`이 있으면 [Agent 토큰](#agent-토큰)을 새로 넣음 |

다른 문제는 [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)에 있습니다.

## 운영

컨트롤러 노드의 저장소 폴더에서 실행합니다.

| 명령 | 하는 일 | 사이트가 끊기는 시간 |
|---|---|---|
| `uv run bin/cloud up` | `cloud.yaml`의 바뀐 설정을 적용함 | 없음 |
| `uv run bin/cloud up --refresh --ref <버전>` | DBA를 다른 버전으로 바꿈. 버전은 태그나 브랜치 이름 | 1분 |
| `uv run bin/cloud up --replace` | 플랫폼 VM을 새로 만들고 데이터를 옮김 | 25분 |
| `uv run bin/cloud down` | 데이터를 `backups/`에 백업하고 플랫폼과 range를 모두 지움 | 다시 `up`을 할 때까지 |

range를 쓰는 사람이 있으면 아래 3개는 실행되지 않습니다. 관리자 메뉴의 range에서 모두 반납된 것을 보고 다시 실행합니다.

### 매달 점검

플랫폼 VM에 들어가 확인합니다.

1. `systemctl --failed`에 `cr-`로 시작하는 줄이 없어야 합니다.
2. `sudo ls -lt /var/backups/cr | head`에 오늘이나 어제 백업이 있어야 합니다.
3. `df -h /`의 사용량이 80%를 넘으면 `sudo docker image prune -a`를 실행합니다.
4. `/var/run/reboot-required` 파일이 있으면, range를 쓰는 사람이 없을 때 `sudo reboot`을 실행합니다.

### Agent 토큰

AI Agent는 Claude 구독으로 움직입니다. 토큰은 1년 뒤에 끝나므로 그 전에 새로 넣습니다.

1. Claude Code를 설치한 PC에서 `claude setup-token`을 실행하고 브라우저에서 로그인합니다. 토큰이 터미널에 한 번만 나옵니다.
2. 플랫폼 VM에서 다음 명령을 실행하고, 토큰을 붙여 넣은 뒤 Enter와 Ctrl+D를 누릅니다. 파일의 소유자는 바꾸지 않습니다.

   ```bash
   sudo sh -c 'cat > /opt/cr/claude-oauth-token'
   sudo docker compose -f /opt/cr/compose.yaml restart bots
   ```

3. Agent를 상대로 방어 라운드를 시작해 공격이 들어오는지 봅니다.

## 백업과 복원

플랫폼 VM은 매일 04:00에 계정, 문제, 워게임, 기록과 키를 `/var/backups/cr`에 백업하고 14일치를 남깁니다. 라운드 로그는 백업하지 않습니다.

VM을 잃으면 이 백업도 없어지므로 다른 컴퓨터에도 매일 복사합니다. 비밀번호 해시와 키가 들어 있으니 다른 사람이 읽지 못하는 폴더에 둡니다.

```bash
ssh -i ~/.ssh/fsl_claude ubuntu@주소 "sudo sh -c 'cd /var/backups/cr && ls -t | head -4 | tar -cT -'" | tar -xC backups/
```

지금 바로 백업하려면 플랫폼 VM에서 `sudo systemctl start cr-backup.service`를 실행합니다.

### 백업으로 되돌리기

플랫폼 VM에서 되돌릴 백업의 파일 이름을 넣어 실행합니다.

```bash
cd /opt/cr
sudo docker compose stop platform
sudo CR_CERTIFICATES_EXEC="bash -s" bin/backup --restore /var/backups/cr/store-20261215T040000+0900.pgdump
sudo docker compose start platform
```

### 플랫폼 VM을 잃었을 때

VM을 새로 만들고 가장 최근 백업을 넣습니다. 백업한 뒤에 생긴 데이터는 돌아오지 않습니다. 컨트롤러 노드에서 실행합니다.

1. 다른 컴퓨터에 복사해 둔 가장 최근 백업 파일을 모두 저장소의 `backups/` 폴더에 넣습니다.
2. `uv run openstack --os-cloud fsl-range stack list`에서 플랫폼 stack의 이름을 봅니다. `cr-platform`이나 `cr-platform-b`입니다.
3. `uv run openstack --os-cloud fsl-range stack delete --yes --wait <stack 이름>`으로 지웁니다.
4. `uv run bin/cloud up`을 실행합니다.
5. `ssh-keygen -R 주소`를 실행하고 [Agent 토큰](#agent-토큰)을 다시 넣습니다.

## 문서

| 문서 | 내용 |
|---|---|
| [docs/WARGAME-GUIDE.md](docs/WARGAME-GUIDE.md) | 워게임과 문제 만들기 |
| [docs/OPENSTACK.md](docs/OPENSTACK.md) | OpenStack 설정, 이미지, 포트, HTTPS |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 설계와 코드 구조 |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | 테스트와 화면 개발 |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | 겪은 문제와 해결 |
| [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md) | 테스트가 흉내 내는 공격 |
| [docs/DECISIONS.md](docs/DECISIONS.md) | 규칙과 결정 기록 |
| [docs/state/now.md](docs/state/now.md), [docs/STATE.md](docs/STATE.md) | 지금 도는 버전, 지난 배포 |
| [bots/README.md](bots/README.md), [test/README.md](test/README.md) | Agent, 실제 range 테스트 |
