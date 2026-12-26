# DBA

DBA(Defend & Breach Arena)는 동아리 서버를 맡기 전에 웹 공격을 막는 연습을 하는 훈련장입니다. OpenStack에 연습용 웹 사이트를
띄우고, 한쪽은 공격하고 다른 쪽은 방어합니다. 상대는 다른 부원이거나 AI Agent입니다. 공격과 방어 한 판을 라운드라고 부릅니다.

방어하는 사람은 Kibana에서 로그를 보고, 터미널에서 WAF(nginx, ModSecurity, OWASP CRS) 설정과 Suricata 룰을 고쳐 공격을
막습니다. 사이트에는 정상 고객, 검색엔진 크롤러, 스캐너의 요청도 계속 들어옵니다. 정상 고객의 요청을 막으면 실수가 1회 올라가고 WAF
설정이 고치기 전으로 돌아갑니다. 실수가 3회가 되면 방어 실패로 라운드가 끝납니다.

공격하는 사람은 Kali 터미널에서 사이트를 공격합니다. 무엇을 탈취해야 하는지는 문제마다 정해져 있습니다. 예를 들면 회원 계정이나 게시판
관리자 권한입니다. 라운드가 끝나면 결과 화면에 목표별 탈취 여부가 O와 X로, 탈취 시각과 함께 나옵니다.

![방어 콘솔에서 라운드 로그를 Kibana로 보는 화면](docs/images/defence-console.png)

## 워게임

워게임은 공격하고 방어할 웹 사이트입니다. 관리자가 워게임으로 문제를 만들어 공개하면 부원이 그 문제를 풉니다. 예제 워게임은 다음과
같습니다.

| 번호 | 사이트 | 소프트웨어 | 공격 목표 |
|---|---|---|---|
| w1 | 커뮤니티 게시판 | Django, MySQL | 회원 계정 |
| w2 | 동아리 웹사이트 | WordPress, PHP, MariaDB | 회원 DB, 게시판 관리자 권한, 보안뉴스 사진 |

자기 사이트로 워게임을 만드는 순서는 [워게임 만들기 가이드](docs/WARGAME-GUIDE.md)에 있습니다.

## 대전 방식

| 방식 | 내용 |
|---|---|
| 1:1 | 다른 부원과 공격과 방어를 나눠 맡음 |
| Agent | AI Agent를 상대로 공격이나 방어를 맡음 |
| Sandbox | 혼자서 공격과 방어를 모두 맡음 |

## 구성

플랫폼 VM 1대에서 웹 화면과 API, Elasticsearch, Kibana가 돌아갑니다. 부원이 문제를 열면 라운드에 쓸 VM 4대가 배정됩니다. 이 VM 4대를
range라고 부릅니다.

| VM | 역할 |
|---|---|
| kali | 공격하는 사람이 쓰는 Kali Linux |
| waf | 사이트 앞에서 공격 요청을 막는 웹 방화벽. nginx, ModSecurity, OWASP CRS |
| infra | range의 라우터. IDS인 Suricata와, 정상 고객처럼 요청을 보내는 프로그램을 실행함 |
| target | 공격받는 웹 사이트 |

미리 만들어 둔 range가 있으면 2초쯤 뒤에 열리고, 없으면 그 시점에 만들어서 1분쯤 걸립니다. 미리 만들어 둘 range의 수는 관리자 화면에서
정합니다.

## 요구 사항

### OpenStack

Kolla-Ansible로 설치한 OpenStack 2025.1 이상이 필요합니다. CPU는 x86_64여야 하고, 다음 조건을 갖춰야 합니다.

| 항목 | 조건 |
|---|---|
| 서비스 | Keystone, Glance, Nova, Placement, Neutron, Heat |
| 외부 네트워크 | 인터넷에 연결되어 있고, floating IP를 2개 더 만들 수 있음. 없으면 [외부 네트워크](docs/OPENSTACK.md#25-external-network-and-floating-ips-admin-once)를 보고 만듦 |

동시에 띄울 range 수에 따라 다음 자원이 필요합니다. 플랫폼 VM, 이미지를 만드는 VM, 설치하는 동안 잠시 뜨는 VM까지 더한 값입니다.

| 동시에 띄울 range | VM | vCPU | RAM | 보안 그룹 |
|---|---|---|---|---|
| 2개 | 14 | 17 | 40 GB | 10 |
| 4개 | 22 | 28 | 56 GB | 10 |

### 컨트롤러 노드

설치 명령은 OpenStack 컨트롤러 노드에서 `kolla-ansible post-deploy`를 실행한 계정으로 실행합니다. 다음 프로그램이 필요합니다.

- `git`, `ssh`, `curl`, `qemu-utils`
- Python 3.12 이상
- [uv](https://docs.astral.sh/uv/getting-started/installation/)

## 설치

1. 저장소를 받고, VM 크기를 정하는 flavor를 만듭니다. 같은 이름의 flavor가 이미 있으면 그 줄은 건너뜁니다. range를 4개 띄우려면
   `m1.large`를 `--vcpus 4`로 만듭니다.

   ```bash
   git clone https://github.com/Nekonic/fsl-project-mvp.git
   cd fsl-project-mvp
   source /etc/kolla/admin-openrc.sh
   uv run openstack flavor create --vcpus 2 --ram 8192 --disk 60 m1.large
   uv run openstack flavor create --vcpus 2 --ram 4096 --disk 30 m1.medium
   uv run openstack flavor create --vcpus 1 --ram 2048 --disk 30 dba.small
   ```

2. `init`을 실행합니다. `fsl-range` 프로젝트와 계정, ssh 키, Ubuntu 이미지, 설정 파일 `deploy/openstack/cloud.yaml`이 생깁니다.
   오류가 나오면 [문제 해결](#문제-해결)의 표를 보고 고친 뒤 다시 실행합니다.

   ```bash
   uv run bin/cloud init
   ```

   끝나면 `fsl-range` 프로젝트의 quota를 [요구 사항](#openstack) 표의 값으로 맞춥니다. 다음은 range 2개의 값입니다.

   ```bash
   uv run openstack quota set --instances 14 --cores 17 --ram 40960 --secgroups 10 fsl-range
   ```

3. 새 셸을 열고, 이미지를 만드는 VM이 쓸 네트워크와 보안 그룹을 만듭니다. `EXTERNAL`과 `CONTROLLER`는 자기 환경의 값으로 바꿉니다.

   ```bash
   cd fsl-project-mvp
   export OS_CLOUD=fsl-range
   EXTERNAL=provider        # 외부 네트워크의 이름
   CONTROLLER=192.0.2.10    # 컨트롤러 노드의 IP
   uv run openstack keypair create --public-key ~/.ssh/fsl_claude.pub fsl-claude
   uv run openstack network create bake
   uv run openstack subnet create --network bake --subnet-range 10.20.0.0/24 --dns-nameserver 8.8.8.8 bake
   uv run openstack router create --external-gateway $EXTERNAL bake
   uv run openstack router add subnet bake bake
   uv run openstack security group create cr-bake
   uv run openstack security group rule create --proto tcp --dst-port 22 --remote-ip 10.20.0.0/24 cr-bake
   uv run openstack security group rule create --proto tcp --dst-port 22 --remote-ip $CONTROLLER/32 cr-bake
   ```

4. 같은 셸에서 Kali 이미지를 받아 OpenStack에 올립니다. 디스크가 2 GB 필요하고 4분쯤 걸립니다.

   ```bash
   F=kali-linux-2026.3-cloud-genericcloud-amd64.tar.xz
   curl -fLO https://kali.download/cloud-images/kali-2026.3/$F
   curl -fLO https://kali.download/cloud-images/kali-2026.3/SHA256SUMS
   sha256sum --ignore-missing -c SHA256SUMS
   tar -xOf $F disk.raw | cp --sparse=always /dev/stdin disk.raw
   qemu-img convert -c -O qcow2 disk.raw cr-kali-base.qcow2
   uv run openstack image create --disk-format qcow2 --container-format bare --min-disk 25 \
     --file cr-kali-base.qcow2 cr-kali-base
   rm $F SHA256SUMS disk.raw cr-kali-base.qcow2
   ```

5. 같은 셸에서 range에 쓸 이미지를 만들 개발 VM을 띄웁니다.

   ```bash
   uv run openstack server create --image ubuntu-24.04 --flavor m1.medium --network bake \
     --security-group cr-bake --key-name fsl-claude --wait dev
   DEV=$(uv run openstack floating ip create $EXTERNAL -f value -c floating_ip_address)
   uv run openstack server add floating ip dev $DEV
   until ssh -i ~/.ssh/fsl_claude -o StrictHostKeyChecking=accept-new ubuntu@$DEV true </dev/null; do sleep 5; done
   ssh -i ~/.ssh/fsl_claude ubuntu@$DEV 'mkdir -p ~/.config/openstack
     curl -LsSf https://astral.sh/uv/install.sh | sh
     git clone https://github.com/Nekonic/fsl-project-mvp.git'
   scp -i ~/.ssh/fsl_claude ~/.ssh/fsl_claude ~/.ssh/fsl_claude.pub ubuntu@$DEV:.ssh/
   scp -i ~/.ssh/fsl_claude ~/.config/openstack/clouds.yaml ubuntu@$DEV:.config/openstack/
   scp -i ~/.ssh/fsl_claude deploy/openstack/cloud.yaml ubuntu@$DEV:fsl-project-mvp/deploy/openstack/
   ```

6. 개발 VM에 `ssh -i ~/.ssh/fsl_claude ubuntu@$DEV`로 들어가 이미지 4개를 차례로 만듭니다. 모두 1시간 40분쯤 걸립니다.

   ```bash
   cd fsl-project-mvp
   uv run bin/bake deploy/roles/kali
   uv run bin/bake deploy/roles/waf
   uv run bin/bake deploy/roles/infra
   uv run bin/bake wargames/w1/image
   ```

   동아리 사이트 파일 `site.tar.gz`를 받은 사람은 [w2 이미지](docs/OPENSTACK.md#36-images)를 보고 w2의 이미지도 만듭니다. 받지 않았으면 w2를
   빼고 설치하도록 컨트롤러 노드에서 `mv wargames/w2 ~/`를 실행합니다.

7. 만든 이미지를 컨트롤러 노드의 설정 파일에 적습니다.

   - 개발 VM의 `deploy/openstack/cloud.yaml`에서 `images:` 아래 `kali`, `waf`, `infra` 줄을 복사해 컨트롤러 노드의 `cloud.yaml`에 붙여
     넣습니다.
   - w1 이미지를 만들 때 마지막 줄에 나온 `id`를 컨트롤러 노드의 `wargames/w1/wargame.json`에 `"image"` 값으로 적습니다.
     w2 이미지도 만들었으면 같은 방법으로 `wargames/w2/wargame.json`에 적습니다.

8. 컨트롤러 노드의 `deploy/openstack/cloud.yaml`에 다음 값을 적습니다.

   | 항목 | 값 |
   |---|---|
   | `network.address` | 플랫폼 VM의 floating IP. 3번의 셸에서 `uv run openstack floating ip create $EXTERNAL`을 실행해 나온 주소를 적음 |
   | `platform.site_domain` | 연습용 사이트의 주소에 쓸 도메인. `range.example.com`으로 적으면 w1의 주소는 `w1.range.example.com`이 됨. range 안에서만 쓰므로 가지고 있는 도메인이 아니어도 됨 |
   | `compute.max_ranges` | 동시에 띄울 range 수 |

9. 컨트롤러 노드에서 플랫폼을 띄웁니다. 1시간쯤 걸립니다.

   ```bash
   uv run bin/cloud up
   ```

   끝나면 `the range is ready; the platform is at http://<주소>:8000/`이 나옵니다. 오류가 나오면 고치고 같은 명령을 다시 실행합니다.

10. 브라우저에서 9번에 나온 주소를 열고 `admin` / `123456`으로 로그인한 뒤, 상단 메뉴에서 비밀번호를 바꿉니다. 그 뒤로는 `bin/cloud`를 실행하기
    전에 새 비밀번호를 환경 변수에 넣습니다.

    ```bash
    export CR_ADMIN_PASSWORD='<새 비밀번호>'
    ```

11. AI Agent를 쓰려면 [Agent 토큰](#agent-토큰)을 넣습니다.

개발 VM은 새 워게임의 이미지를 만들 때 다시 씁니다. 워게임을 더 만들지 않으면 3번의 셸에서 `uv run openstack server delete dev`로 지웁니다.

## 사용법

1. 부원이 `/signup`에서 가입하면 관리자가 관리자 메뉴의 계정 화면에서 승인합니다. 관리자가 직접 계정을 추가할 수도 있습니다.
2. 메인 화면에서 문제를 고르고 range 열기를 누릅니다.
3. 대전 방식과 역할(공격, 방어)을 고르고 시작합니다. 1:1은 상대가 메인 화면에서 참여해야 시작할 수 있습니다.
4. 방어하는 사람은 왼쪽 메뉴에서 Kibana, WAF, IDS를 엽니다. WAF와 IDS는 터미널입니다. 설정을 고친 뒤 문법을 검사하고 적용합니다.

   | 설정 | 문법 검사 | 적용 |
   |---|---|---|
   | WAF | `sudo nginx -t` | `sudo nginx -s reload` |
   | IDS | `sudo suricata -T` | `sudo suricatasc -c reload-rules` |

5. 공격하는 사람은 왼쪽 메뉴의 Kali에서 공격하고, 빼낸 데이터를 탈취 데이터에 붙여 넣고 제출을 누릅니다.
6. 라운드가 끝나면 결과 화면이 열립니다. 지난 결과는 내 기록 메뉴에서 다시 봅니다.

## 문제 해결

`bin/cloud init`이 멈추면 출력된 메시지를 아래 표에서 찾아 고치고 다시 실행합니다. 표에서 고치라고 한 `cloud.yaml`이 아직 없으면
`cp deploy/openstack/cloud.example.yaml deploy/openstack/cloud.yaml`로 먼저 만듭니다.

| 메시지 | 해결 |
|---|---|
| `no admin credentials`, `are not an admin's` | `source /etc/kolla/admin-openrc.sh`를 실행함 |
| `no external network` | [외부 네트워크](docs/OPENSTACK.md#25-external-network-and-floating-ips-admin-once)를 만듦 |
| `more than one external network` | 쓸 네트워크의 이름을 `cloud.yaml`의 `network.external`에 적음 |
| `no flavor dba.small` | 설치 1번의 `dba.small` 명령을 실행함 |
| `no flavor fits` | 출력된 `openstack flavor create` 명령을 실행함 |
| `not active` | 출력된 `openstack image delete` 명령을 실행함 |
| `cannot hold the platform and ... ranges` | 출력된 값만큼 quota를 늘리거나 `cloud.yaml`의 `compute.max_ranges`를 줄임 |
| `no working entry fsl-range` | `uv run bin/cloud init --reset-password`를 실행함. 플랫폼 VM이 이미 있으면 `uv run bin/cloud up --replace`도 실행함 |

설치한 뒤에 생기는 문제는 다음과 같습니다. `docker`, `df` 명령은 `ssh -i ~/.ssh/fsl_claude ubuntu@<주소>`로 플랫폼 VM에 들어가 실행하고,
`uv run` 명령은 컨트롤러 노드에서 실행합니다.

| 증상 | 해결 |
|---|---|
| range가 만들어지지 않음 | 관리자 메뉴의 range 화면에서 이유를 보고, 고친 뒤 다시 만들기를 누름 |
| range를 만들다가 `No valid host was found`가 나옴 | compute 노드의 자원이 모자람. `cloud.yaml`의 `compute.max_ranges`를 줄이고 `uv run bin/cloud up`을 실행함 |
| DBA 웹 화면이 열리지 않음 | `sudo docker logs cr-platform`에서 오류를 확인함 |
| 플랫폼 VM에 ssh 접속이 안 됨 | `uv run openstack --os-cloud fsl-range server reboot --hard cr-platform`을 실행함. 그래도 안 되면 [플랫폼 VM이 망가졌을 때](#플랫폼-vm이-망가졌을-때)를 따름 |
| 라운드의 로그가 Kibana에 나오지 않음 | `df -h /`의 사용량이 90%를 넘었으면 `sudo docker image prune -a`로 쓰지 않는 이미지를 지움 |
| 상대 Agent가 멈춰서 라운드가 끝남 | `sudo docker logs cr-bots`에 `401`이나 `OAuth token`이 있으면 [Agent 토큰](#agent-토큰)을 새로 넣음 |

그 밖의 문제는 [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)에 있습니다.

## 운영

컨트롤러 노드의 저장소 폴더에서 실행합니다.

| 명령 | 하는 일 | DBA 접속이 끊기는 시간 |
|---|---|---|
| `uv run bin/cloud up` | `cloud.yaml`에서 바꾼 range 수, 이미지, range VM의 flavor를 적용함 | 1분 |
| `uv run bin/cloud up --refresh --ref <버전>` | DBA를 다른 버전으로 바꾸고 `cloud.yaml`의 `platform` 항목을 적용함. 버전은 태그나 브랜치 이름 | 1분 |
| `uv run bin/cloud up --replace` | 플랫폼 VM을 새로 만들고 데이터를 옮김 | 25분 |
| `uv run bin/cloud down` | 데이터를 `backups/`에 백업하고 플랫폼과 range를 모두 지움 | `up`을 다시 할 때까지 |

range를 쓰는 사람이 있으면 `up --refresh`, `up --replace`, `down`은 실행되지 않습니다. 관리자 메뉴의 range 화면에서 range가 모두
반납됐는지 확인하고 다시 실행합니다.

### 매달 점검

플랫폼 VM에 들어가 확인합니다.

1. `systemctl --failed`에 `cr-`로 시작하는 줄이 없어야 합니다.
2. `sudo ls -lt /var/backups/cr | head`에 오늘이나 어제 백업이 있어야 합니다.
3. `df -h /`의 사용량이 80%를 넘으면 `sudo docker image prune -a`를 실행합니다.
4. `/var/run/reboot-required` 파일이 있으면, range를 쓰는 사람이 없을 때 `sudo reboot`을 실행합니다.

### Agent 토큰

AI Agent를 쓰려면 Claude 구독 계정의 토큰이 필요합니다. 토큰은 1년 뒤에 만료되므로 그 전에 새 토큰을 넣습니다.

1. Claude Code를 설치한 PC에서 `claude setup-token`을 실행하고 브라우저에서 로그인합니다. 터미널에 나온 토큰은 다시 볼 수 없으니 복사해
   둡니다.
2. 플랫폼 VM에서 다음 명령을 실행하고, 토큰을 붙여 넣은 뒤 Enter와 Ctrl+D를 누릅니다.

   ```bash
   sudo sh -c 'cat > /opt/cr/claude-oauth-token'
   ```

3. 새 토큰을 적용합니다. 진행 중인 Agent 라운드는 끝납니다.

   ```bash
   sudo docker compose -f /opt/cr/compose.yaml restart bots
   ```

4. Agent를 상대로 방어 라운드를 시작해 공격이 들어오는지 봅니다.

## 백업과 복원

플랫폼 VM은 매일 04:00에 계정, 문제, 워게임, 라운드 결과를 `/var/backups/cr`에 백업하고 14일 동안 보관합니다. 백업 1회는 이름에 같은
시각이 붙은 파일 여러 개입니다.

플랫폼 VM이 망가지면 백업도 함께 없어집니다. 컨트롤러 노드의 저장소 폴더에서 다음 명령을 매일 실행해 마지막 백업을 복사해 둡니다. 비밀번호 해시가
들어 있으니 다른 사람이 읽지 못하게 합니다.

```bash
mkdir -p -m 700 backups
ssh -i ~/.ssh/fsl_claude ubuntu@<주소> "sudo sh -c 'cd /var/backups/cr && ls -t | head -4 | tar -cT -'" | tar -xC backups/
```

지금 바로 백업하려면 플랫폼 VM에서 `sudo systemctl start cr-backup.service`를 실행합니다.

### 백업으로 되돌리기

플랫폼 VM에서 실행합니다. `store-…pgdump`는 되돌릴 백업의 파일 이름으로 바꿉니다.

```bash
cd /opt/cr
sudo docker compose stop platform
sudo CR_CERTIFICATES_EXEC="bash -s" bin/backup --restore /var/backups/cr/store-20261215T040000+0900.pgdump
sudo docker compose start platform
```

### 플랫폼 VM이 망가졌을 때

플랫폼 VM을 새로 만들고 마지막 백업을 넣습니다. 마지막 백업 뒤에 생긴 데이터는 복원되지 않습니다. 컨트롤러 노드에서 실행합니다.

1. 저장소의 `backups/` 폴더에 복사해 둔 마지막 백업의 파일이 있는지 봅니다.
2. `uv run openstack --os-cloud fsl-range stack list`에서 플랫폼 stack의 이름을 봅니다. `cr-platform`이나 `cr-platform-b`입니다.
3. `uv run openstack --os-cloud fsl-range stack delete --yes --wait <stack 이름>`으로 지웁니다.
4. `uv run bin/cloud up`을 실행합니다.
5. `ssh-keygen -R <주소>`를 실행하고 [Agent 토큰](#agent-토큰)을 다시 넣습니다.

## 문서

| 문서 | 내용 |
|---|---|
| [docs/WARGAME-GUIDE.md](docs/WARGAME-GUIDE.md) | 워게임과 문제 만들기 |
| [docs/OPENSTACK.md](docs/OPENSTACK.md) | OpenStack 설정, 이미지, 포트, HTTPS |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 설계와 코드 구조 |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | 테스트와 화면 개발 |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | 그 밖의 문제 해결 |
| [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md) | 테스트가 흉내 내는 공격 |
| [docs/DECISIONS.md](docs/DECISIONS.md) | 규칙과 결정 기록 |
| [docs/STATE.md](docs/STATE.md) | 배포 기록 |
| [bots/README.md](bots/README.md) | AI Agent |
| [test/README.md](test/README.md) | range를 띄워서 하는 테스트 |
