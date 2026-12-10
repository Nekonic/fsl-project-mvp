# 워게임 만들기 가이드

빈 OpenStack 프로젝트에서 시작해 워게임의 target 이미지를 Glance에 올리기까지를 순서대로 적었습니다. 예제는
워게임 1(커뮤니티 게시판)이고, 워게임 2(기업 사이트)가 다른 곳은 단계마다 따로 적었습니다. 두 예제의 파일은
`wargames/w1/image/`, `wargames/w2/image/`에 있습니다.

명령은 단계 0에서 정한 셸 변수를 씁니다. 같은 셸에서 차례로 붙여 넣으면 됩니다. 단계마다 끝에 확인 명령이
있습니다. 확인 결과가 적힌 것과 다르면 다음 단계로 넘어가지 말고 그 단계를 다시 봅니다.

| 단계 | 하는 일 | 어디서 |
|---|---|---|
| 0 | 준비: 값 확인, 작업용 네트워크 | 내 PC |
| 1 | 작업용 VM 띄우기 | 내 PC |
| 2 | 서비스 올리기 | 작업용 VM |
| 3 | 처음 데이터 확인 | 작업용 VM |
| 4 | 판정 파일 넣기 | 작업용 VM |
| 5 | 재부팅 확인과 정리 | 작업용 VM |
| 6 | 이미지로 저장 | 내 PC |

## range에서 target VM이 받는 것

이미지는 학습자 range 안에서 target VM으로 뜹니다. 이미지를 만들 때 아래를 맞춥니다.

| 항목 | range 안에서 |
|---|---|
| 인터넷 | 없음. 부팅 때 받아 오는 것이 있으면 서비스가 뜨지 않음 |
| 서비스 주소 | 10.30.128.59. WAF가 이 주소와 워게임 포트로 요청을 넘김 |
| 포트 | 80, 443, 3000, 5000, 8000, 8080, 8443 중 하나. 기본 80. 443, 8443이면 WAF가 HTTPS로 붙고 인증서는 확인하지 않음. 이때 IDS는 WAF와 target 사이의 TLS만 보므로 IDS 알림이 나지 않음. IDS로 탐지하는 워게임은 HTTP 포트로 만듦 |
| 준비 완료 | cloud-init의 마지막 단계(`cloud-final.service`)에서 플랫폼이 그 주소와 포트를 봄. 부팅 뒤 600초 안에 2초 연달아 TCP 연결을 받으면 준비 완료. 서비스를 띄우는 유닛을 `Before=cloud-final.service`로 두면 그 유닛이 끝난 뒤에 봄 |
| `/etc/slot.env` | cloud-init이 씀. `WARGAME`, `SITE_ADDRESS`, `SITE_PORT`, `SITE_NAME`(사이트 이름 `w<번호>.<사이트 도메인>`) |
| 관리 접속 | 플랫폼이 관리망으로 ssh 접속. 계정과 키는 cloud-init이 만듦 |
| 판정 파일 | 플랫폼이 `/opt/range/reset`, `/opt/range/check`를 root로, 입력 없이(`ssh -n`), 120초 안에 실행 |
| 디스크 | 이미지의 `min_disk`가 target flavor의 디스크보다 크면 range가 뜨지 않음 |

## 0. 준비

필요한 것은 다음과 같습니다.

- 플랫폼이 설치된 OpenStack 프로젝트의 계정. 플랫폼 설치 때 쓴 `~/.config/openstack/clouds.yaml` 항목을
  그대로 씁니다.
- 이 저장소를 받아 둔 PC와 `openstack` 명령(python-openstackclient), `cloud.yaml`의 `keys.key_file`에 적힌 ssh 키
- 올릴 서비스. 컨테이너 이미지가 있으면 가장 쉽습니다.

이미지는 플랫폼과 같은 프로젝트에서 만듭니다. 그러면 이미지가 처음부터 그 프로젝트의 것이라 다른 프로젝트에
공유하는 단계가 없습니다.

### 0.1 값 확인

`deploy/openstack/cloud.yaml`에서 쓸 값을 봅니다.

```bash
cd fsl-project-mvp
grep -nE '^cloud:|^  external:|^  dns:|^  base_image:|^    target:|^  key_file:' deploy/openstack/cloud.yaml
```

`target:` 줄은 `flavors` 아래의 flavor입니다. 예전 `cloud.yaml`이면 `images` 아래에도 하나 나오는데, 지금은 읽지
않는 값이라 쓰지 않습니다.

나온 값으로 변수를 정합니다. 오른쪽은 예시이고, 자기 `cloud.yaml`의 값으로 바꿉니다. `TAG`는 GitHub의 `dev` 커밋에서 읽습니다.

```bash
export OS_CLOUD=fsl-range
EXTERNAL=provider
DNS=8.8.8.8
BASE=ubuntu-24.04
FLAVOR=dba.small
git fetch -q origin dev && TAG=$(git rev-parse origin/dev)
KEY=~/.ssh/fsl_claude
W=w1
```

| 변수 | `cloud.yaml`의 키 | 쓰는 곳 |
|---|---|---|
| `OS_CLOUD` | `cloud` | `openstack` 명령의 로그인 |
| `EXTERNAL` | `network.external` | floating IP, 작업용 라우터 |
| `DNS` | `network.dns`의 첫 값 | 작업용 VM이 인터넷 이름을 풂 |
| `BASE` | `compute.base_image` | 작업용 VM의 처음 이미지 |
| `FLAVOR` | `compute.flavors.target`, 없으면 `dba.small` | 작업용 VM 크기. range의 target과 같아야 디스크가 맞음 |
| `TAG` | 없음(`dev`의 커밋) | 예제의 컨테이너 이미지 태그. `.github/workflows/images.yml`이 `dev`에 push된 커밋마다 `cr-board`, `cr-corp`, `cr-corp-db`를 그 커밋 이름으로 올림. 자기 서비스면 필요 없음 |
| `KEY` | `keys.key_file` | 플랫폼 VM과 작업용 VM에 ssh로 들어가는 키 |
| `W` | 없음 | 만들 워게임 번호. 예제는 `w1`, `w2` |

사이트 이름은 `w<번호>.<사이트 도메인>`입니다. 워게임 2처럼 서비스가 자기 이름을 알아야 하면 2단계에서 씁니다.

```bash
PLATFORM=$(openstack server show cr-platform -f json -c addresses | python3 -c 'import json,sys; print(json.load(sys.stdin)["addresses"]["cr-platform"][-1])')
DOMAIN=$(ssh -i "$KEY" ubuntu@$PLATFORM 'sudo grep -h "^CR_SITE_DOMAIN=" /opt/cr/openstack.env' | cut -d= -f2)
DOMAIN=${DOMAIN:-$(grep -oP '^SITE_DOMAIN = "\K[^"]+' platform/cr/config.py)}
SITE=$W.$DOMAIN
```

`cr-platform`은 플랫폼 VM의 이름과 그 네트워크입니다. 플랫폼은 `/opt/cr/openstack.env`에서 `CR_SITE_DOMAIN`을 읽고, 거기 없으면 `platform/cr/config.py`의 기본값을 씁니다.

확인:

```bash
openstack token issue -c project_id -f value
openstack image show "$BASE" -c status -f value
openstack flavor show "$FLAVOR" -c disk -f value
echo "$SITE"
```

project id 한 줄, `active`, 디스크 크기(GB), 사이트 이름이 나오면 됩니다.

예제 w1, w2를 만들 때는 그 `TAG`로 올라간 이미지가 있는지도 봅니다. `images` 워크플로는 push된 커밋마다
이미지를 하나씩 따로 빌드해 끝난 것부터 올리고, 빌드가 실패한 이미지는 올리지 않습니다.

```bash
for name in cr-board cr-corp cr-corp-db; do
  token=$(curl -s "https://ghcr.io/token?scope=repository:nekonic/$name:pull" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
  curl -s -o /dev/null -I -w "$name %{http_code}\n" -H "Authorization: Bearer $token" \
    -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' \
    "https://ghcr.io/v2/nekonic/$name/manifests/$TAG"
done
```

세 줄 모두 `200`이면 됩니다. `404`가 있으면 GitHub Actions에서 그 커밋의 `images` 실행이 끝났는지 보고, 끝난
뒤 다시 봅니다. 실행이 실패했으면 세 이미지가 모두 있는 앞 커밋을 `TAG`로 씁니다(`git log origin/dev`).

### 0.2 작업용 네트워크

작업용 VM은 인터넷에서 패키지와 컨테이너 이미지를 받아야 합니다. 프로젝트에 외부 네트워크로 나가는 라우터가
붙은 네트워크가 있으면 그것을 쓰고 0.2를 건너뜁니다. 플랫폼 stack의 네트워크 `cr-platform`과 range의
네트워크(`cr-slot-*`)는 쓰지 않습니다. 플랫폼을 다시 만들 때 그 네트워크가 지워집니다.

```bash
openstack router list --long -c Name -c "External gateway info" -f value
openstack port list --router <라우터 이름> --device-owner network:router_interface -c "Fixed IP Addresses" -f value
openstack subnet show <subnet_id> -c name -c network_id -f value
```

첫 명령에서 `network_id`가 찍힌 라우터가 외부로 나가는 라우터이고, 둘째와 셋째 명령이 그 라우터에 붙은
네트워크를 알려 줍니다. 그 네트워크를 쓰면 `NET=<네트워크 이름>`을 적고 1단계로 갑니다. 인터넷으로 나가는지는 1단계 확인의
`curl`이 봅니다.

없으면 아래처럼 만듭니다.

```bash
NET=build-net
openstack network create build-net
openstack subnet create --network build-net --subnet-range 10.99.0.0/24 --dns-nameserver "$DNS" build-subnet
openstack router create build-router
openstack router set --external-gateway "$EXTERNAL" build-router
openstack router add subnet build-router build-subnet
```

`10.99.0.0/24`가 프로젝트의 다른 서브넷과 겹치면 다른 범위로 바꿉니다.

확인:

```bash
openstack router show build-router -c external_gateway_info -f value
openstack subnet show build-subnet -c cidr -c dns_nameservers -f value
```

## 1. 작업용 VM 띄우기

서비스를 설치할 빈 Ubuntu VM입니다. 다 만든 뒤 이미지로 저장하고 지웁니다. ssh는 내 PC 주소에서만 받습니다.

```bash
MYIP=$(curl -s https://checkip.amazonaws.com)
openstack keypair create --public-key "$KEY.pub" build-key
openstack security group create build-ssh
openstack security group rule create --proto tcp --dst-port 22 --remote-ip "$MYIP/32" build-ssh
openstack server create --image "$BASE" --flavor "$FLAVOR" --network "$NET" --key-name build-key \
  --security-group build-ssh --wait "$W-build"
ADDR=$(openstack floating ip create -f value -c floating_ip_address "$EXTERNAL")
openstack server add floating ip "$W-build" "$ADDR"
```

`MYIP`는 작업용 VM이 보는 내 ssh 주소여야 합니다. `checkip`은 인터넷에서 보이는 주소라, floating IP가 사설 대역
(예: 192.168.2.0/24)이라 인터넷을 거치지 않고 닿을 때는 맞지 않습니다. 내 PC가 그 대역에 바로 붙어 있으면
`ip -4 route get <그 대역의 주소>`가 찍는 `src` 주소를, 같은 클라우드 안의 VM에서 작업하면 그 VM의 floating IP를
적습니다.
keypair나 보안 그룹이 이미 있으면 만드는 줄은 건너뜁니다.

확인:

```bash
openstack server show "$W-build" -c status -f value
ssh -i "$KEY" -o StrictHostKeyChecking=accept-new ubuntu@$ADDR 'lsb_release -ds; curl -sI https://ghcr.io | head -1'
```

`ACTIVE`, `Ubuntu 24.04...`, `HTTP/2 ...`가 나오면 인터넷까지 됩니다. ssh가 바로 안 되면 1분쯤 뒤 다시 합니다.

예제 파일을 작업용 VM에 올립니다.

```bash
scp -i "$KEY" -r wargames/$W/image ubuntu@$ADDR:/tmp/$W
ssh -i "$KEY" ubuntu@$ADDR "ls -R /tmp/$W"
```

## 2. 서비스 올리기

서비스는 부팅만으로, 인터넷 없이 떠야 합니다. 방식은 둘 중 하나입니다.

- 가) docker compose. 예제 두 개가 이 방식입니다. 서비스에 `restart:`를 두지 않고, 부팅 때 systemd 유닛 하나가
  `docker compose up -d --wait`로 DB가 healthy가 된 뒤에 웹 서비스를 띄웁니다. Docker의 재시작 정책으로 띄우면
  Docker가 `depends_on`을 보지 않고 모든 컨테이너를 한꺼번에 띄워, 웹 서비스가 DB를 못 찾고 죽었다가 다시 뜨기를
  되풀이합니다(워게임 1에서 30~55초). `pull_policy: never`로 부팅 때 이미지를 받으러 나가지 않습니다.
- 나) VM에 바로 설치. apt나 설치 스크립트로 깔고 `sudo systemctl enable <서비스>`로 부팅 때 뜨게 합니다.

어느 쪽이든 서비스는 포트 하나로 받습니다. 이 아래 명령은 작업용 VM에서 실행합니다.

```bash
ssh -i "$KEY" ubuntu@$ADDR
W=w1
TAG=<0.1에서 찍힌 TAG 값>
```

`W`와 `TAG`는 0.1에서 정한 값과 같게 적습니다.

### 2.1 부팅을 늦추는 패키지와 유닛 빼기

Ubuntu 클라우드 이미지는 부팅 때 snapd, ModemManager, lxd-installer를 띄웁니다. range에서는 쓰지 않는데,
cloud-init의 마지막 단계가 이들이 끝나기를 기다려 target이 75~81초 늦게 준비됩니다(2026-12-09 측정). range의 역할
이미지와 같은 방법(`deploy/roles/*/install.sh`)으로 지우고 다시 깔리지 않게 막습니다. 주기 작업 타이머와
`unattended-upgrades`도 끕니다. 인터넷이 없는 range에서 할 일이 없고, 부팅 직후 디스크와 CPU를 씁니다.

```bash
sudo apt-get -y purge snapd modemmanager lxd-installer
sudo apt-get -y autoremove --purge
printf 'Package: snapd modemmanager lxd-installer\nPin: release *\nPin-Priority: -1\n' | sudo tee /etc/apt/preferences.d/no-snapd-modemmanager
sudo systemctl mask e2scrub_reap.service apt-daily.timer apt-daily.service apt-daily-upgrade.timer \
  apt-daily-upgrade.service motd-news.timer fwupd-refresh.timer man-db.timer unattended-upgrades.service
```

확인:

```bash
dpkg -l snapd modemmanager lxd-installer 2>/dev/null | grep '^ii'
systemctl is-enabled e2scrub_reap.service apt-daily.timer apt-daily-upgrade.timer motd-news.timer fwupd-refresh.timer man-db.timer unattended-upgrades.service
```

첫 명령은 아무것도 찍지 않고, 둘째 명령은 줄마다 `masked`를 찍으면 됩니다.

### 2.2 Docker 설치

```bash
sudo apt-get update
sudo apt-get install -y docker.io docker-compose-v2
MTU=$(cat /sys/class/net/$(ip route show default | awk '{ print $5; exit }')/mtu)
printf '{"mtu": %s, "default-network-opts": {"bridge": {"com.docker.network.driver.mtu": "%s"}}, "log-driver": "local", "log-opts": {"max-size": "10m", "max-file": "2"}}\n' "$MTU" "$MTU" | sudo tee /etc/docker/daemon.json
sudo systemctl enable docker
sudo systemctl restart docker
```

OpenStack 네트워크의 MTU는 보통 1500보다 작습니다(VXLAN이면 1450). Docker 네트워크를 같은 MTU로 맞추지 않으면
큰 응답이 range에서 끊깁니다. 로그는 컨테이너마다 20 MB까지만 남겨 1년을 돌아도 디스크가 차지 않게 합니다.

패키지 받는 속도는 미러 상태에 따라 크게 다릅니다. 같은 날 같은 미러에서 한 VM은 88 MB를 13초에, 다른 VM은
25분에 받았습니다. 2026-12-09에는 작업용 VM 둘 중 하나가 기본 미러(`nova.clouds.archive.ubuntu.com`)에서
`apt-get update`에만 8분 넘게 걸리고 설치도 멈췄는데, 다른 하나는 같은 명령이 70초에 끝났습니다. 멈춘 듯 느리면
Ctrl-C로 끊고 가까운 미러로 바꾼 뒤 위 명령을 처음부터 다시 합니다(그날 바꾼 뒤 74초). 설치 도중에 끊었으면 다시
하기 전에 `sudo dpkg --configure -a`를 한 번 돌립니다. 역할 이미지를 굽는 `deploy/roles/*/install.sh`도
이렇게 바꿉니다.

```bash
sudo sed -i 's#^URIs:.*#URIs: http://mirror.kakao.com/ubuntu/#' /etc/apt/sources.list.d/ubuntu.sources
```

확인:

```bash
sudo docker info --format '{{.LoggingDriver}}'
sudo docker run --rm busybox:1.36.1 cat /sys/class/net/eth0/mtu
cat /sys/class/net/$(ip route show default | awk '{ print $5; exit }')/mtu
```

`local`이 나오고 두 MTU가 같으면 됩니다. 확인에 쓴 busybox 이미지는 `sudo docker image rm busybox:1.36.1`로
지웁니다.

### 2.3 compose 파일, 컨테이너 이미지, 시작 유닛

워게임 1:

```bash
sudo install -d -m 0755 /opt/board
sudo install -m 0644 /tmp/$W/compose.yaml /opt/board/compose.yaml
echo "CR_IMAGE_TAG=$TAG" | sudo tee /opt/board/.env
cd /opt/board
sudo docker compose config --images | xargs -r -n1 sudo docker pull
sudo docker compose up -d --wait --wait-timeout 600
sudo install -m 0644 /tmp/$W/boot/board-up.service /etc/systemd/system/board-up.service
sudo systemctl daemon-reload
sudo systemctl enable board-up.service
```

`board-up.service`는 부팅 때 `/opt/board`에서 `docker compose up -d --wait`를 한 번 돌립니다. `board-db`가
healthy가 된 뒤에 `board`를 띄우고, `board`까지 healthy가 되면 끝납니다. `Before=cloud-final.service`라 range는
이 유닛이 끝난 뒤에 준비 완료가 됩니다.

`pull_policy: never`인 서비스는 `docker compose pull`이 건너뛰므로(`Skipped`) 이미지를 하나씩 `docker pull`로
받습니다. 자기 서비스도 같은 방법으로 받습니다.

워게임 2는 디렉터리가 `/opt/corp`이고, WordPress가 자기 사이트 이름을 알아야 하므로 `.env`에 `SITE_NAME`을
더 적습니다. `SITE`는 0.1에서 만든 사이트 이름입니다.

```bash
SITE=w2.<사이트 도메인>
sudo install -d -m 0755 /opt/corp
sudo install -m 0644 /tmp/$W/compose.yaml /opt/corp/compose.yaml
printf 'CR_IMAGE_TAG=%s\nSITE_NAME=%s\n' "$TAG" "$SITE" | sudo tee /opt/corp/.env
cd /opt/corp
sudo docker compose config --images | xargs -r -n1 sudo docker pull
sudo docker compose up -d --wait --wait-timeout 600
sudo install -m 0644 /tmp/$W/boot/corp-up.service /etc/systemd/system/corp-up.service
sudo systemctl daemon-reload
sudo systemctl enable corp-up.service
```

확인:

```bash
sudo docker compose ps --format '{{.Name}} {{.Status}}'
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/
systemctl is-enabled board-up.service
```

서비스마다 `Up ... (healthy)`이고 `200`, `enabled`가 나오면 됩니다. 워게임 2는 `corp-up.service`를 봅니다.

## 3. 처음 데이터 확인

학습자가 라운드를 시작할 때 보게 될 상태입니다. 회원, 글, 상품처럼 공격자가 노릴 데이터가 있어야 목표가
생깁니다. 예제는 컨테이너가 처음 뜰 때 데이터를 넣습니다. 워게임 1은 `apps/board/entrypoint.sh`의
`manage.py seed`가 회원(admin, jiwoo, minseo)과 글, 댓글을 넣고, 워게임 2는 `apps/corp/entrypoint.sh`가
WordPress 설치와 플러그인, 회원가입 폼을 만듭니다. 자기 서비스는 관리자 화면이나 SQL로 넣습니다.

확인, 워게임 1:

```bash
sudo docker exec -e MYSQL_PWD=board board-db mysql -N -uboard board -e 'SELECT username FROM auth_user; SELECT COUNT(*) FROM posts_post'
```

`admin`, `jiwoo`, `minseo`와 글 수가 나오면 됩니다.

확인, 워게임 2:

```bash
sudo docker exec corp-wp wp user list --allow-root --fields=user_login,roles
sudo docker exec corp-wp wp option get users_can_register --allow-root
```

`admin administrator`와 `0`이 나오면 됩니다.

브라우저로 사이트를 열어 글 읽기, 검색, 로그인, 회원가입이 되는지 직접 눌러 봅니다. 내 PC에서 터널을 엽니다.

```bash
ssh -i "$KEY" -L 8080:127.0.0.1:80 ubuntu@$ADDR
```

내 PC 브라우저에서 `http://127.0.0.1:8080`을 엽니다. 여기서 눌러 본 흐름이 워게임의 정상 요청이 됩니다.

## 4. 판정 파일 넣기

플랫폼은 라운드 동안 이 두 파일을 실행해서 목표를 잃었는지 압니다. 학습자 쪽에서는 이 파일에 닿지 않습니다.

| 파일 | 언제 | 하는 일 | 출력 |
|---|---|---|---|
| `/opt/range/reset` | 라운드 시작 때 한 번 | 지킬 값을 새로 정함(예: 회원 비밀번호를 바꿈) | `{"values": {"<id>": "<값>"}}`. 공격자가 가져간 값과 이 값을 맞춰 봄 |
| `/opt/range/check` | 라운드 시작 때, 라운드 동안 읽을 때마다 | 서비스 데이터에서 잃은 목표를 찾음(예: 새 관리자 계정, 바뀐 설정) | `{"lost": [{"objective": "<이름>", "at": "<시각>", "evidence": "<근거>"}]}`. 없으면 `{"lost": []}` |

둘 다 지킬 규칙이 같습니다.

| 규칙 | 지키지 않으면 |
|---|---|
| root 소유, root 말고는 쓸 수 없음(`chmod 700`) | 플랫폼이 실행하지 않음 |
| 입력을 읽지 않음. 플랫폼은 `ssh -n`으로 실행함 | 입력이 비어 있어 멈추거나 틀린 값이 나옴 |
| 120초 안에 끝남 | 판정 못 함 |
| 0으로 끝나고 표준 출력에 JSON 하나만 찍음. 진행 글은 표준 오류로 | 판정 못 함 |
| `values`의 값은 비지 않은 글자 | 판정 못 함 |
| `at`은 시간대가 붙은 ISO 8601 시각(`2026-12-08T14:03:11.489622+00:00`) | 판정 못 함 |
| `objective`는 워게임 목표에 적은 check 이름 | 판정 못 함 |

판정 못 한 라운드는 정답 데이터를 읽지 못한 것으로 남고, 어떤 목표도 잃지 않습니다.

가져간 값으로만 판정하는 워게임은 reset만, 변조로만 판정하는 워게임은 check만 둡니다. 워게임 1은 reset만,
워게임 2는 check만 씁니다.

### 4.1 워게임 1: reset

`range/reset`은 회원 비밀번호를 라운드마다 바꾸고 모든 회원의 비밀번호 해시를 찍습니다. seed가 만든 일반 회원
두 계정(jiwoo, minseo)은 처음 비밀번호를 그대로 두고 나머지는 무작위로 바꿉니다. 해시는 salt가 새로 붙으므로
비밀번호가 같아도 라운드마다 다릅니다. 앞 라운드에서 가져간 해시로는 목표를 잃지 않습니다.

```bash
sudo install -d -m 0755 /opt/range
sudo install -o root -g root -m 0700 /tmp/$W/range/reset /opt/range/reset
```

확인:

```bash
sudo stat -c '%U %a' /opt/range/reset
sudo /opt/range/reset < /dev/null | python3 -c 'import json,sys; v=json.load(sys.stdin)["values"]; print(len(v), sorted(v))'
sudo /opt/range/reset < /dev/null | sha256sum; sudo /opt/range/reset < /dev/null | sha256sum
```

`root 700`, `3 ['admin', 'jiwoo', 'minseo']`, 서로 다른 해시 두 줄이 나오면 됩니다.

### 4.2 워게임 2: check와 부팅 유닛

`range/check`는 WordPress DB의 binary log에서 새 관리자, 회원가입 설정 변경, 글 작성과 변조를 찾습니다.
처음 실행할 때 지금 상태(관리자, 설정, 글)와 시각을 `/var/lib/range/corp-baseline.json`에 남기고, 그 뒤로는 그
시각 이후의 변경만 봅니다. 목표마다 처음 바뀐 시각을 마이크로초까지 찍습니다.

`boot/corp-warm-up.service`는 부팅 때 회원가입을 한 번 보내 WordPress를 데우고(처음 몇 번은 10초 넘게 걸림),
5초 안에 답하면 check를 한 번 돌려 기준 상태를 새로 남깁니다. cloud-init의 마지막 단계보다 먼저 끝나므로 range는
이 일이 끝난 뒤에 준비 완료가 됩니다.

```bash
sudo install -d -m 0755 /opt/range
sudo install -o root -g root -m 0700 /tmp/$W/range/check /opt/range/check
sudo install -m 0755 /tmp/$W/boot/corp-warm-up /usr/local/sbin/corp-warm-up
sudo install -m 0644 /tmp/$W/boot/corp-warm-up.service /etc/systemd/system/corp-warm-up.service
sudo systemctl daemon-reload
sudo systemctl enable corp-warm-up.service
```

확인:

```bash
sudo stat -c '%U %a' /opt/range/check
sudo /opt/range/check < /dev/null
sudo docker exec corp-wp wp option update users_can_register 1 --allow-root
sudo /opt/range/check < /dev/null
sudo docker exec corp-wp wp option update users_can_register 0 --allow-root
```

`root 700`, `{"lost": []}`, 그리고 `option_flip`이 든 줄이 나오면 됩니다. 설정을 되돌려도 check는 그 변경을 계속
찍습니다. 5단계 재부팅 때 기준 상태를 새로 남기므로 그대로 둡니다. 이 확인을 처음부터 다시 하려면 먼저
`sudo rm -f /var/lib/range/corp-baseline.json`으로 기준 상태를 지웁니다. 지우지 않으면 첫 check부터 앞의 변경이
찍힙니다.

## 5. 재부팅 확인과 정리

range에서는 아무도 서비스를 켜 주지 않습니다. 재부팅만으로 뜨는지 봅니다.

```bash
sudo reboot
```

다시 들어가서 확인:

```bash
ssh -i "$KEY" ubuntu@$ADDR
sudo cloud-init status --wait
systemctl is-active board-up.service
sudo docker ps --format '{{.Names}} {{.Status}}'
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/
systemd-analyze critical-chain cloud-final.service | head -4
```

ssh는 부팅이 끝나기 전에도 들어가집니다. `cloud-init status --wait`가 `status: done`을 찍을 때까지 기다린 뒤에
봅니다. 워게임 2의 부팅 유닛은 cloud-init의 마지막 단계보다 먼저 끝나므로 `done`이면 유닛도 끝났습니다. 그 전에
보면 유닛이 `activating`이고 check는 DB에 닿지 못해 실패합니다. `active`(워게임 2는 `corp-up.service`를 봄), 컨테이너가 모두
`Up ... (healthy)`, `200`이 나오면 됩니다. 마지막 명령은 cloud-init의 마지막 단계가 무엇을 기다렸는지 보여 줍니다.
`multi-user.target` 바로 아래에 서비스를 띄우는 유닛이 나오면 됩니다. 워게임 1은 `board-up.service`, 워게임 2는
`corp-warm-up.service`입니다(2026-12-09 작업용 VM에서 `systemd-analyze`의 userspace가 워게임 1은 72초, 워게임 2는
63초). `snapd.seeded.service`나 `apt-daily-upgrade.service`가 보이면 2.1을 다시 봅니다. 워게임 2는 부팅 유닛도 봅니다.

```bash
systemctl is-active corp-warm-up.service
sudo journalctl -b -u corp-warm-up.service --no-pager | tail -3
sudo /opt/range/check < /dev/null
```

`active`, `answered a registration with ...`, `{"lost": []}`가 나오면 됩니다.

이제 작업용 VM의 흔적을 지웁니다. `cloud-init clean`을 빼면 range에서 cloud-init이 다시 돌지 않아 플랫폼이 이
VM에 ssh로 들어가지 못하고 판정도 하지 못합니다. `/etc/machine-id`를 비우면 range VM마다 새 machine id를 받습니다.
`authorized_keys`를 지우면 이미지에 내 키가 남지 않습니다. 지금 열린 ssh 연결은 끊기지 않습니다.

```bash
sudo rm -f /var/lib/range/corp-baseline.json
sudo cloud-init clean --logs
sudo truncate -s 0 /etc/machine-id
sudo rm -f /root/.bash_history
rm -f ~/.bash_history ~/.ssh/authorized_keys
```

확인:

```bash
sudo cloud-init status
wc -c < /etc/machine-id
ls ~/.ssh
```

`status: not started` 또는 `status: not run`, `0`이 나오고 `authorized_keys`가 없으면 됩니다. 확인이 끝나면 끕니다.

```bash
sudo poweroff
```

`authorized_keys`를 지운 뒤에는 새로 ssh로 들어갈 수 없습니다. 그 전에 연결이 끊겼으면 내 PC에서
`openstack server stop "$W-build"`로 끕니다.

## 6. 이미지로 저장

여기부터는 내 PC에서 합니다. 이미지 이름은 `<번호>-<서비스>-v<판>`으로 짓고, 서비스를 고쳐 다시 만들 때 판을
올립니다(`w1-board-v2`). 같은 이름이 둘이면 아래 확인 명령이 "More than one Image exists"로 실패하기 때문에, 먼저 있는 이름을 보고 겹치지 않게 정합니다.

```bash
openstack image list -f value -c Name | grep "^$W-"
NAME=<위 목록에 없는 이름, 예: w1-board-v3>
openstack server show "$W-build" -c status -f value
```

`SHUTOFF`가 나오면 저장합니다.

```bash
openstack server image create --name "$NAME" --wait "$W-build"
```

확인:

```bash
openstack image show "$NAME" -c id -c status -c min_disk -c size -c visibility -c owner -f yaml
openstack flavor show "$FLAVOR" -c disk -f value
openstack token issue -c project_id -f value
```

| 키 | 맞는 값 |
|---|---|
| status | `active` |
| min_disk | `FLAVOR`의 disk 이하 |
| owner | 내 project id. 플랫폼과 같은 프로젝트라 공유하지 않아도 됨 |

`server image create --wait`가 끝났는데 이미지가 `active`가 아니거나 없으면 작업용 VM을 지우지 말고 다시
만듭니다. Glance 저장소의 남은 공간이 이미지 크기보다 작으면 저장이 실패합니다(`docs/OPENSTACK.md` 3.6).

이미지가 `active`이면 작업용 VM과 floating IP를 지웁니다. 다른 워게임을 만들 때 다시 쓸 네트워크, 라우터, 보안
그룹, keypair는 남겨도 됩니다.

```bash
openstack server delete --wait "$W-build"
openstack floating ip delete "$ADDR"
```

확인:

```bash
openstack server list --name "$W-build" -f value
openstack image show "$NAME" -c id -f value
```

첫 줄은 아무것도 나오지 않고, 둘째 줄에 이미지 id가 나오면 됩니다. 이 id가 워게임의 target 이미지입니다.
지금은 워게임 문서의 `image`에 적고, 같은 문서에 `port`(서비스 포트), `judge_files`(`reset`, `check` 중 넣은 것),
`ids_rules`(센서 시작 룰, 비우면 룰 없이 시작), `benign_requests`(정상 요청)를 적습니다. 고객은 라운드 동안 이 정상
요청을 되풀이해 보냅니다. 적지 않으면 고객이 오지 않고 방어자의 실수도 세지 않습니다. 그러면 WAF가 막으면 안 되는
요청도 없어서, 모든 요청을 막는 WAF도 대응으로 셉니다. 목표마다 판정은 문서의 `objectives`에 적는 `judge`로 정합니다.
문서 형식과 넣는 법(스태프 API `staff_wargame_import`), 넣은 뒤 하는 점검(`staff_wargame_check`)은
`docs/ARCHITECTURE.md` 「워게임 추가」에 있고, 예는
`wargames/w1/wargame.json`입니다.
