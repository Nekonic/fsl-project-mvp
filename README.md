# DBA

DBA(Defend & Breach Arena)는 동아리 서버를 맡기 전에 웹 공격을 막는 연습을 하는 훈련장입니다. OpenStack에 연습용 웹 사이트를
띄우고, 한쪽은 공격하고 다른 쪽은 방어합니다. 상대는 다른 부원이거나 AI Agent입니다. 공격과 방어 한 판을 라운드라고 부릅니다.

방어하는 사람은 Kibana에서 로그를 보고, 터미널에서 WAF(nginx, ModSecurity, OWASP CRS) 설정과 Suricata 룰을 고쳐 공격을
막습니다. 사이트에는 일반 사용자가 보내는 정상 트래픽도 계속 들어옵니다. 정상 트래픽을 막으면 실수가 1회 올라가고 WAF 설정이 고치기 전으로
돌아갑니다. 실수가 3회가 되면 방어 실패로 라운드가 끝납니다.

공격하는 사람은 Kali 터미널에서 사이트를 공격합니다. 공격 목표는 문제마다 정해져 있습니다. 예를 들면 회원 계정이나 게시판
관리자 권한입니다. 라운드가 끝나면 결과 화면에 목표별 공격 성공 여부가 O와 X로, 성공 시각과 함께 나옵니다.

![방어 콘솔에서 라운드 로그를 Kibana로 보는 화면](docs/images/defence-console.png)

## 워게임

워게임은 공격하고 방어할 웹 사이트입니다. 관리자가 워게임으로 문제를 만들어 공개하면 부원이 그 문제를 풉니다. 예제는 다음과 같습니다.

| 번호 | 사이트 | 소프트웨어 | 공격 목표 |
|---|---|---|---|
| w1 | 커뮤니티 게시판 | Django, MySQL | 회원 계정 유출 |
| w2 | 동아리 웹사이트 | WordPress, PHP, MariaDB | 회원 DB 유출, 게시판 관리자 권한 획득, 보안뉴스 사진 삭제 |

자기 사이트로 워게임을 만드는 순서는 [워게임 만들기 가이드](docs/WARGAME-GUIDE.md)에 있습니다.

## 대전 방식

| 방식 | 내용 |
|---|---|
| 1:1 | 다른 부원과 공격과 방어를 나눠 맡음 |
| Agent | AI Agent를 상대로 공격이나 방어를 맡음 |
| Sandbox | 혼자서 공격과 방어를 모두 맡음 |

## 구성

플랫폼 VM 1대에서 웹 화면과 API, Elasticsearch, Kibana가 돌아갑니다. 부원이 문제를 열면 라운드에 쓸 VM 4대를 배정하고, 이 4대를 range라고 부릅니다.

| VM | 역할 |
|---|---|
| kali | 공격하는 사람이 쓰는 Kali Linux |
| waf | 사이트 앞에서 공격 요청을 막는 웹 방화벽. nginx, ModSecurity, OWASP CRS |
| infra | range의 라우터. IDS인 Suricata와, 정상 트래픽을 보내는 프로그램을 실행함 |
| target | 공격받는 웹 사이트 |

미리 만들어 둔 range가 있으면 2초쯤 뒤에 열리고, 없으면 그 시점에 만들어서 1분쯤 걸립니다. 미리 만들어 둘 수는 관리자 화면에서 정합니다.

## 요구 사항

Kolla-Ansible로 설치한 OpenStack 2025.1 이상이 필요합니다. CPU는 x86_64여야 하고, 다음 조건을 갖춰야 합니다.

| 항목 | 조건 |
|---|---|
| 서비스 | Keystone, Glance, Nova, Placement, Neutron, Heat |
| 외부 네트워크 | 인터넷에 연결되어 있고, 쓸 수 있는 IP가 2개 더 있음(플랫폼 VM, Kali의 인터넷 연결용 라우터). 없으면 [외부 네트워크](docs/OPENSTACK.md#25-external-network-and-floating-ips-admin-once)를 보고 만듦 |
| 컨트롤러 노드 | `openstack` 명령과 `/etc/kolla/admin-openrc.sh`가 있음 |
| 네트워크 연결 | 컨트롤러 노드와 부원 PC에서 floating IP로, 플랫폼 VM에서 OpenStack public API로 접속할 수 있음 |

동시에 띄울 range 수에 따라 다음 자원이 필요합니다. 플랫폼 VM과, 설치하는 동안 잠시 뜨는 VM까지 더한 값입니다.

| 동시에 띄울 range | VM | vCPU | RAM | compute 노드의 디스크 |
|---|---|---|---|---|
| 2개 | 12 | 13 | 30 GB | 390 GB |
| 4개 | 20 | 23 | 46 GB | 630 GB |

## 설치

1번과 2번은 OpenStack 컨트롤러 노드의 한 셸(bash)에서, 3번부터는 2번에서 만든 플랫폼 VM에서 실행합니다.

1. 프로젝트와 계정, VM 크기를 정하는 flavor, Ubuntu 이미지를 만들고, 계정의 접속 정보를 `~/dba-clouds.yaml`에 저장합니다. 명령의 값은
   range를 동시에 2개 띄우는 기준입니다. 4개를 띄우려면 quota를 `--instances 20 --cores 23 --ram 47104`로, `dba.platform`을
   `--vcpus 4`로 바꿉니다. 먼저 `source /etc/kolla/admin-openrc.sh`를 실행하고 `openstack flavor list`와
   `openstack image list`로 이미 있는 이름을 확인합니다. 같은 이름이 있으면 다음 명령에서 그 flavor나 이미지를 만드는 줄은 건너뜁니다. 이미 있는
   `m1.medium`의 디스크가 30 GB보다 크면 `dba.small`의 `--disk`를 그 크기로 바꿉니다.

   ```bash
   PASSWORD=$(openssl rand -hex 16)
   openstack project create fsl-range
   openstack user create --project fsl-range --password "$PASSWORD" fsl-range
   openstack role add --project fsl-range --user fsl-range member
   openstack quota set --instances 12 --cores 13 --ram 30720 --secgroups 20 fsl-range
   openstack flavor create --vcpus 2 --ram 8192 --disk 60 dba.platform
   openstack flavor create --vcpus 2 --ram 4096 --disk 30 m1.medium
   openstack flavor create --vcpus 1 --ram 2048 --disk 30 dba.small
   curl -fLO https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img
   openstack image create --public --disk-format qcow2 --container-format bare \
     --file noble-server-cloudimg-amd64.img ubuntu-24.04
   KEYSTONE=$(openstack endpoint list --service identity --interface public -f value -c URL)
   install -m 600 /dev/null ~/dba-clouds.yaml
   cat > ~/dba-clouds.yaml <<EOF
   clouds:
     fsl-range:
       auth:
         auth_url: $KEYSTONE
         username: fsl-range
         password: $PASSWORD
         project_name: fsl-range
         user_domain_name: Default
         project_domain_name: Default
       region_name: $OS_REGION_NAME
       interface: public
   EOF
   ```

2. 외부 네트워크의 이름을 확인해 `EXTERNAL`에 넣습니다.

   ```bash
   openstack network list --external
   EXTERNAL=<외부 네트워크 이름>
   ```

   같은 셸에서 네트워크와 플랫폼 VM을 만들고, `~/dba-clouds.yaml`을 VM에 복사한 뒤 접속합니다. 22번은 ssh, 8000번은 DBA 웹 화면,
   2222번은 Agent가 Kali에 ssh로 접속하는 포트입니다.

   ```bash
   unset ${!OS_*}
   export OS_CLIENT_CONFIG_FILE=~/dba-clouds.yaml OS_CLOUD=fsl-range
   openstack network create dba
   openstack subnet create --network dba --subnet-range 10.20.0.0/24 --dns-nameserver 8.8.8.8 dba
   openstack router create --external-gateway $EXTERNAL dba
   openstack router add subnet dba dba
   openstack security group create dba
   for PORT in 22 8000 2222; do openstack security group rule create --proto tcp --dst-port $PORT dba; done
   ssh-keygen -q -t ed25519 -N '' -f ~/.ssh/dba
   openstack keypair create --public-key ~/.ssh/dba.pub dba
   openstack server create --image ubuntu-24.04 --flavor dba.platform --network dba \
     --security-group dba --key-name dba --wait dba
   ADDRESS=$(openstack floating ip create $EXTERNAL -f value -c floating_ip_address)
   openstack server add floating ip dba $ADDRESS
   until ssh -n -i ~/.ssh/dba -o StrictHostKeyChecking=accept-new ubuntu@$ADDRESS true; do sleep 5; done
   ssh -n -i ~/.ssh/dba ubuntu@$ADDRESS mkdir -p .config/openstack
   scp -p -i ~/.ssh/dba ~/dba-clouds.yaml ubuntu@$ADDRESS:.config/openstack/clouds.yaml
   ssh -i ~/.ssh/dba ubuntu@$ADDRESS
   ```

3. 5번과 6번은 오래 걸리므로 `tmux`를 실행합니다. 접속이 끊기면 컨트롤러 노드에서 `ssh -i ~/.ssh/dba ubuntu@<주소>`로 다시 접속해
   `tmux attach`를 실행합니다. `<주소>`는 플랫폼 VM의 floating IP이고, 컨트롤러 노드에서 `OS_CLIENT_CONFIG_FILE=~/dba-clouds.yaml openstack --os-cloud fsl-range floating ip list`로 확인합니다.
   `tmux` 안에서 Python 패키지 관리자 uv를 설치하고 저장소를 클론합니다.

   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   source ~/.local/bin/env
   sudo install -d -o ubuntu -g ubuntu /opt/cr
   git clone https://github.com/Nekonic/fsl-project-mvp.git /opt/cr
   cd /opt/cr
   ```

4. 설정 파일을 만듭니다. `SITE_DOMAIN`은 연습용 사이트의 주소에 쓸 도메인입니다. `range.example.com`으로 정하면 w1의 주소는
   `w1.range.example.com`이 됩니다. range 안에서만 쓰므로 가지고 있는 도메인이 아니어도 됩니다.

   ```bash
   SITE_DOMAIN=range.example.com
   sed "s/site_domain: \"\"/site_domain: $SITE_DOMAIN/" deploy/openstack/cloud.example.yaml > deploy/openstack/cloud.yaml
   ```

5. range에 쓸 이미지를 만듭니다. 모두 1시간 40분쯤 걸립니다.

   ```bash
   uv run bin/bake deploy/roles/kali
   uv run bin/bake deploy/roles/waf
   uv run bin/bake deploy/roles/infra
   uv run bin/bake wargames/w1/image
   ```

   w2의 이미지에는 저장소에 없는 `site.tar.gz`가 필요합니다. 저장소 관리자에게 받은 파일이 있으면 컨트롤러 노드에서
   `scp -i ~/.ssh/dba site.tar.gz ubuntu@<주소>:`로 복사하고, 플랫폼 VM에서 `uv run bin/bake wargames/w2/image ~/site.tar.gz`를
   실행합니다. 파일이 없으면 6번으로 넘어갑니다.

6. DBA를 띄웁니다. 1시간쯤 걸립니다.

   ```bash
   uv run bin/cloud up
   ```

   끝나면 `the range is ready; the platform is at http://<주소>:8000/`이 나옵니다. 오류로 멈추면 [트러블슈팅](#트러블슈팅)을 보고
   원인을 해결한 뒤 같은 명령을 다시 실행합니다.

7. 브라우저에서 6번에 나온 주소를 열고 `admin` / `123456`으로 로그인한 뒤, 상단 메뉴에서 비밀번호를 바꿉니다. AI Agent를 쓰려면
   [Agent 토큰](#agent-토큰)을 넣습니다.

## 사용법

1. 관리자가 문제를 만들어 공개합니다. 관리자 메뉴의 워게임 화면에서 w1을 열고
   [워게임 만들기 가이드의 4장](docs/WARGAME-GUIDE.md#4-문제-만들기와-직접-해보기)을 따라 합니다.
2. 부원이 `/signup`에서 가입하면 관리자가 관리자 메뉴의 계정 화면에서 승인합니다. 관리자가 직접 계정을 추가할 수도 있습니다.
3. 메인 화면에서 문제마다 나오는 **1:1**, **Agent**, **Sandbox** 카드 중 하나의 **range 열기**를 누릅니다.
4. 1:1과 Agent는 역할(공격, 방어)을 고르고, Sandbox는 바로 시작합니다. 1:1은 상대가 메인 화면에서 참여해야 시작할 수 있습니다.
5. 방어하는 사람은 왼쪽 메뉴에서 **Kibana**, **WAF**, **IDS**를 엽니다. WAF와 IDS는 터미널입니다. 파일을 고친 뒤 문법을 검사하고 적용합니다.

   | 설정 | 파일 | 문법 검사 | 적용 |
   |---|---|---|---|
   | WAF | `/etc/nginx/modsecurity/crs/crs-setup.conf` | `sudo nginx -t` | `sudo nginx -s reload` |
   | IDS | `/var/lib/suricata/rules/local.rules` | `sudo suricata -T` | `sudo suricatasc -c reload-rules` |

6. 공격하는 사람은 왼쪽 메뉴의 **Kali**에서 공격합니다. sqlmap이 출력한 회원 표를 **데이터 제출**에 붙여 넣고 **제출**을 누릅니다.
7. 라운드가 끝나면 결과 화면이 열립니다. 지난 결과는 **내 기록** 메뉴에서 다시 봅니다.

## 트러블슈팅

플랫폼 VM의 `/opt/cr`에서 실행합니다.

| 증상 | 해결 |
|---|---|
| `bin/bake`나 `bin/cloud`가 오류로 멈춤 | 마지막 줄에 나온 원인을 해결하고 같은 명령을 다시 실행함 |
| `Quota exceeded`가 나옴 | 컨트롤러 노드의 새 셸에서 `source /etc/kolla/admin-openrc.sh`를 실행하고, 설치 1번의 `openstack quota set` 명령으로 quota를 늘림 |
| `No valid host was found`가 나옴 | compute 노드의 자원이 모자람. `deploy/openstack/cloud.yaml`의 `max_ranges`를 동시에 띄우던 range 수보다 작게 바꾸고 `uv run bin/cloud up`을 실행함. range 2개로 설치했으면 1로 바꿈 |
| range가 만들어지지 않음 | 관리자 메뉴의 range 화면에서 원인을 확인하고, 해결한 뒤 **다시 만들기**를 누름 |
| DBA 웹 화면이 열리지 않음 | `sudo docker logs cr-platform`에서 오류를 확인함 |
| 플랫폼 VM에 ssh 접속이 안 됨 | 컨트롤러 노드에서 `OS_CLIENT_CONFIG_FILE=~/dba-clouds.yaml openstack --os-cloud fsl-range server reboot --hard dba`를 실행함. 그래도 안 되면 [플랫폼 VM 장애 복구](#플랫폼-vm-장애-복구)를 따름 |
| 라운드의 로그가 Kibana에 나오지 않음 | `df -h /`의 사용량이 90%를 넘었으면 `sudo docker image prune -a`로 쓰지 않는 이미지를 지움 |
| 상대 Agent가 멈춰서 라운드가 끝남 | `sudo docker logs cr-bots`에 `401`이나 `OAuth token`이 있으면 [Agent 토큰](#agent-토큰)을 새로 넣음 |

그 밖의 문제는 [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)에 있습니다.

## 운영

컨트롤러 노드에서 `ssh -i ~/.ssh/dba ubuntu@<주소>`로 플랫폼 VM에 접속하고 `/opt/cr`에서 실행합니다.

| 설명 | 명령 | 서비스 중단 시간 |
|---|---|---|
| `deploy/openstack/cloud.yaml`에서 바꾼 값 적용 | `uv run bin/cloud up` | 1분 |
| 최신 버전으로 바꾸기 | `git checkout dev && git pull && uv run bin/cloud up` | 1분 |
| 새 워게임의 이미지 만들기 | `uv run bin/bake <폴더>` | 없음 |
| 데이터를 `backups/`에 백업하고 range를 모두 지운 뒤 DBA 멈추기 | `uv run bin/cloud down` | `up`을 다시 할 때까지 |

사용 중인 range가 있으면 `up`과 `down`은 그 range를 출력하고 멈춥니다. 부원이 range를 다 쓸 때까지 기다리거나 관리자
메뉴의 range 화면에서 그 range의 **반납**을 누른 뒤, 같은 명령을 다시 실행합니다. `up`은 `bin/bake`가 이미지를 만드는 데 쓰는 VM도 지우므로, `bin/bake`가 끝난 뒤에 실행합니다.

플랫폼 VM까지 지우려면 `down`이 끝난 뒤 컨트롤러 노드에서 다음 명령을 실행합니다. 첫 줄은 백업을 `~/backups`로 복사합니다.

```bash
ssh -i ~/.ssh/dba ubuntu@<주소> "sudo tar -C /opt/cr -c backups" | tar -xC ~
OS_CLIENT_CONFIG_FILE=~/dba-clouds.yaml openstack --os-cloud fsl-range server delete dba
```

### 월간 점검

1. `systemctl --failed`에 `cr-`로 시작하는 서비스가 나오면 `sudo journalctl -u <서비스 이름>`으로 원인을 확인합니다.
2. `sudo ls -lt /var/backups/cr | head`로 마지막 백업 날짜를 확인합니다. 어제보다 오래됐으면 `sudo systemctl start cr-backup.service`로
   백업하고, 실패하면 `sudo journalctl -u cr-backup.service`를 봅니다.
3. `df -h /`의 사용량이 80%를 넘으면 `sudo docker image prune -a`를 실행합니다.
4. `/var/run/reboot-required` 파일이 있으면, range를 쓰는 사람이 없을 때 `sudo reboot`을 실행합니다.

### Agent 토큰

AI Agent를 쓰려면 Claude 구독 계정의 토큰이 필요합니다. 토큰은 1년 뒤에 만료되므로 그 전에 새 토큰을 넣습니다.

1. Claude Code를 설치한 PC에서 `claude setup-token`을 실행하고 브라우저에서 로그인합니다. 터미널에 나온 토큰은 다시 볼 수 없으니 복사합니다.
2. 플랫폼 VM에서 다음 명령을 실행하고, 토큰을 붙여 넣은 뒤 Enter와 Ctrl+D를 누릅니다.

   ```bash
   sudo sh -c 'cat > /opt/cr/claude-oauth-token'
   ```

3. 새 토큰을 적용합니다. 진행 중인 Agent 라운드는 끝납니다.

   ```bash
   sudo docker compose -f /opt/cr/compose.yaml restart bots
   ```

4. Agent를 상대로 방어 라운드를 시작하고 Kibana에서 공격 요청을 확인합니다. 요청이 없으면 `sudo docker logs cr-bots`에 `401`이나
   `OAuth token`이 있는지 보고, 있으면 토큰을 다시 넣습니다.

## 백업과 복원

플랫폼 VM은 매일 04:00에 계정, 문제, 워게임, 라운드 결과를 `/var/backups/cr`에 백업하고 14일 동안 보관합니다. 백업할 때마다 `store-`,
`probes-`, `keys-`로 시작하고 같은 시각이 붙은 파일이 생깁니다. 다른 곳으로 옮길 때는 시각이 같은 파일을 모두 옮깁니다.

플랫폼 VM이 망가지면 백업도 함께 없어집니다. 컨트롤러 노드에서 `mkdir -p -m 700 ~/dba-backups`를 실행하고, `crontab -e`로 다음 2줄을
추가해 마지막 백업과 `cloud.yaml`을 매일 복사합니다.

```text
0 5 * * * ssh -i ~/.ssh/dba ubuntu@<주소> "sudo sh -c 'cd /var/backups/cr && ls -t | head -4 | tar -cT -'" | tar -xC ~/dba-backups
0 5 * * * scp -q -i ~/.ssh/dba ubuntu@<주소>:/opt/cr/deploy/openstack/cloud.yaml ~/dba-cloud.yaml
```

### 백업 복원

플랫폼 VM의 `/opt/cr`에서 실행합니다. 지금 있는 계정, 문제, 워게임, 라운드 결과가 모두 백업 시점의 데이터로 바뀌므로 먼저
`sudo systemctl start cr-backup.service`로 백업합니다. `<파일 이름>`에는 `sudo ls /var/backups/cr`에 나온 `store-` 파일의 이름을 넣습니다.

```bash
sudo docker compose stop platform
sudo bin/backup --restore /var/backups/cr/<파일 이름>
sudo docker compose start platform
```

### 플랫폼 VM 장애 복구

VM을 새로 만들고 복사해 둔 마지막 백업을 넣습니다. 마지막 백업 뒤에 생긴 데이터는 복원되지 않습니다.

1. 컨트롤러 노드의 새 셸에서 VM을 다시 만듭니다. `ADDRESS`는 쓰던 floating IP입니다.

   ```bash
   export OS_CLIENT_CONFIG_FILE=~/dba-clouds.yaml OS_CLOUD=fsl-range
   ADDRESS=192.0.2.20
   openstack server delete --wait dba
   openstack server create --image ubuntu-24.04 --flavor dba.platform --network dba \
     --security-group dba --key-name dba --wait dba
   openstack server add floating ip dba $ADDRESS
   ssh-keygen -R $ADDRESS
   until ssh -n -i ~/.ssh/dba -o StrictHostKeyChecking=accept-new ubuntu@$ADDRESS true; do sleep 5; done
   ssh -n -i ~/.ssh/dba ubuntu@$ADDRESS mkdir -p .config/openstack
   scp -p -i ~/.ssh/dba ~/dba-clouds.yaml ubuntu@$ADDRESS:.config/openstack/clouds.yaml
   ssh -i ~/.ssh/dba ubuntu@$ADDRESS
   ```

2. 플랫폼 VM에서 설치 3번을 다시 합니다.
3. 컨트롤러 노드에서 복사해 둔 백업과 `cloud.yaml`을 플랫폼 VM으로 복사합니다.

   ```bash
   ssh -i ~/.ssh/dba ubuntu@<주소> mkdir -p /opt/cr/backups
   scp -i ~/.ssh/dba ~/dba-backups/* ubuntu@<주소>:/opt/cr/backups/
   scp -i ~/.ssh/dba ~/dba-cloud.yaml ubuntu@<주소>:/opt/cr/deploy/openstack/cloud.yaml
   ```

4. 플랫폼 VM의 `/opt/cr`에서 `uv run bin/cloud up`을 실행합니다. `up`이 `/opt/cr/backups`의 백업을 복원합니다. 끝나면
   [Agent 토큰](#agent-토큰)을 다시 넣습니다.

## 문서

| 문서 | 내용 |
|---|---|
| [docs/WARGAME-GUIDE.md](docs/WARGAME-GUIDE.md) | 워게임과 문제 만들기 |
| [docs/OPENSTACK.md](docs/OPENSTACK.md) | OpenStack 설정, 이미지, 포트, HTTPS |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 설계와 코드 구조 |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | 테스트와 화면 개발 |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | 트러블슈팅 사례 |
| [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md) | 테스트가 흉내 내는 공격 |
| [docs/DECISIONS.md](docs/DECISIONS.md) | 규칙과 결정 기록 |
| [docs/STATE.md](docs/STATE.md) | 배포 기록 |
| [bots/README.md](bots/README.md) | AI Agent |
| [test/README.md](test/README.md) | range를 띄워서 하는 테스트 |

## 라이선스

DBA는 [GNU AGPL 3.0](LICENSE) 또는 그 이후 버전으로 배포합니다. Copyright (C) 2026 APS

다음 파일에는 각각의 라이선스가 적용됩니다. 글꼴은 [front/licenses](front/licenses), 구성도 아이콘은
[AWS Architecture Icons 이용 조건](front/src/panes/map-symbols/SOURCES), `bin/fetch-geoip`이 내려받는 GeoLite2 데이터베이스는
[MaxMind 이용 약관](deploy/elastic/ingest-geoip/README.md)을 따릅니다.
