# 워게임 만들기 가이드

## Docker 이미지로 만들기

1. 관리자 화면의 워게임 목록에서 추가를 누르고 이름과 Docker 이미지를 적습니다. Docker 이미지 칸에는 `docker pull` 명령이나
   Docker Hub 주소를 그대로 붙여 넣어도 됩니다.
2. 만들기를 누르고 기다립니다. 화면을 닫아도 계속 만듭니다. 만들지 못하면 버튼 아래에 이유와 할 일이 나오고, 고친 뒤
   만들기를 다시 누릅니다.
3. 다 만들면 방어 문제 하나가 공개되고 그 문제가 열립니다. 직접 해보기로 한 라운드를 해 보고 공격자가 서버의
   `/flag.txt`에 든 플래그를 빼낼 수 있는지 확인합니다. 플래그는 라운드마다 바뀝니다.

이미지는 컨테이너 하나로 실행되는 웹사이트여야 합니다. DB 컨테이너나 설정이 따로 필요한 사이트와 목표를 직접 정할
워게임은 만들기 옆의 직접 설정을 눌러 다음 순서로 만듭니다.

## 직접 설정으로 만들기

빈 OpenStack 프로젝트에서 시작해 학습자가 그 워게임으로 문제를 풀게 되기까지를 순서대로 적었습니다. 예제는
워게임 1(커뮤니티 게시판)이고, 워게임 2(동아리 웹사이트)가 다른 곳은 단계마다 따로 적었습니다. 워게임 1은 서비스를
docker compose로 띄우는 compose 방식이고, 워게임 2는 컨테이너 없이 VM에 바로 설치하는 VM 설치 방식입니다. 워게임 1의
게시판을 HTTPS 443으로 올리는 HTTPS 예제도 VM 설치 방식입니다. 파일은 `wargames/w1/image/`, `wargames/w2/image/`에
있습니다.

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
| 7 | 워게임 만들기와 보내 보기 | 관리자 화면의 워게임 |
| 8 | 점검 | 관리자 화면에서 연 워게임의 점검 탭 |
| 9 | 문제 만들기, 직접 해보기, 연습한 워게임 지우기 | 관리자 화면에서 연 워게임의 문제 탭, 플랫폼 VM |
| 10 | 막힐 때 | |

## range 안의 target VM

이미지는 학습자 range 안에서 target VM으로 뜹니다. 이미지를 만들 때 아래를 맞춥니다.

| 항목 | range 안에서 |
|---|---|
| 인터넷 | 없음. 부팅 때 인터넷에서 패키지나 컨테이너 이미지를 받아 오는 서비스는 뜨지 않음 |
| 서비스 주소 | 10.30.128.59. WAF가 이 주소와 워게임 포트로 요청을 넘김 |
| 포트 | 80, 443, 3000, 5000, 8000, 8080, 8443 중 하나. 기본 80. 443, 8443이면 WAF가 HTTPS로 붙고 인증서는 확인하지 않음. IDS는 edge와 WAF 사이의 평문 HTTP를 보므로 포트와 상관없이 알림을 냄 |
| 준비 완료 | cloud-init의 마지막 단계(`cloud-final.service`)에서 그 주소와 포트를 봄. 부팅 뒤 600초 안에 2초 연달아 TCP 연결을 받으면 준비 완료. 서비스를 띄우는 유닛을 `Before=cloud-final.service`로 두면 그 유닛이 끝난 뒤에 봄. target은 플랫폼에 알리지 않고, WAF가 같은 검사를 자기 쪽에서 돌려 통과하면 플랫폼에 준비 완료를 알림 |
| `/etc/slot.env` | cloud-init이 씀. `WARGAME`, `SITE_ADDRESS`, `SITE_PORT`, `SITE_NAME`(사이트 이름 `w<번호>.<사이트 도메인>`) |
| 관리 접속 | 플랫폼이 관리망으로 ssh 접속. 계정과 키는 cloud-init이 만듦 |
| 판정 파일 | 플랫폼이 `/opt/range/reset`, `/opt/range/check`를 root로, 입력 없이(`ssh -n`), 120초 안에 실행 |
| 디스크 | 이미지의 `min_disk`가 target flavor의 디스크보다 크면 range가 뜨지 않음 |

## 0. 준비

준비물은 다음과 같습니다.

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
| `TAG` | 없음(`dev`의 커밋) | 예제의 컨테이너 이미지 태그. `.github/workflows/images.yml`이 `dev`에 push된 커밋마다 `cr-board`를 그 커밋 이름으로 올림. 자기 서비스면 필요 없음 |
| `KEY` | `keys.key_file` | 플랫폼 VM과 작업용 VM에 ssh로 들어가는 키 |
| `W` | 없음 | 만들 워게임 번호. 예제는 `w1`, `w2`. 새 워게임은 비어 있는 가장 작은 번호를 받으므로, 예제 2개만 있는 플랫폼에서 HTTPS 예제는 `w3` |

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

워게임 1을 만들 때는 그 `TAG`로 올라간 이미지가 있는지도 봅니다. `images` 워크플로는 push된 커밋마다
이미지를 하나씩 따로 빌드해 끝난 것부터 올리고, 빌드가 실패한 이미지는 올리지 않습니다.

```bash
for name in cr-board; do
  token=$(curl -s "https://ghcr.io/token?scope=repository:nekonic/$name:pull" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
  curl -s -o /dev/null -I -w "$name %{http_code}\n" -H "Authorization: Bearer $token" \
    -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' \
    "https://ghcr.io/v2/nekonic/$name/manifests/$TAG"
done
```

`200`이면 됩니다. `404`면 GitHub Actions에서 그 커밋의 `images` 실행이 끝났는지 보고, 끝난
뒤 다시 봅니다. 실행이 실패했으면 이미지가 있는 앞 커밋을 `TAG`로 씁니다(`git log origin/dev`).

### 0.2 작업용 네트워크

작업용 VM은 인터넷에서 패키지와 컨테이너 이미지를 받아야 합니다. 프로젝트에 외부 네트워크로 나가는 라우터가
붙은 네트워크가 있으면 그것을 쓰고 0.2를 건너뜁니다. 플랫폼 stack의 네트워크 `cr-platform`과 range의
네트워크(`cr-slot-*`)는 쓰지 않습니다. 플랫폼을 다시 만들 때 그 네트워크가 지워집니다.

```bash
openstack router list --long -c Name -c "External gateway info" -f value
openstack port list --router <라우터 이름> --device-owner network:router_interface -c "Fixed IP Addresses" -f value
openstack subnet show <subnet_id> -c network_id -f value
openstack network show <network_id> -c name -f value
```

첫 명령에서 `network_id`가 찍힌 라우터가 외부로 나가는 라우터입니다. 둘째 명령은 그 라우터에 붙은 서브넷의
`subnet_id`를, 셋째는 그 서브넷이 속한 네트워크의 id를, 넷째는 그 네트워크의 이름을 찍습니다. 그 네트워크를 쓰면
`NET=<넷째 명령이 찍은 이름>`을 적고 1단계로 갑니다. 인터넷으로 나가는지는 1단계 확인의 `curl`이 봅니다.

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

예제 파일을 작업용 VM에 올립니다. 워게임 1과 2는 그 워게임의 이미지 파일을 올립니다.

```bash
scp -i "$KEY" -r wargames/$W/image ubuntu@$ADDR:/tmp/$W
ssh -i "$KEY" ubuntu@$ADDR "ls -R /tmp/$W"
```

HTTPS 예제는 게시판 소스를 올립니다.

```bash
scp -i "$KEY" -r apps/board ubuntu@$ADDR:/tmp/board
ssh -i "$KEY" ubuntu@$ADDR "ls /tmp/board"
```

어느 방식이든 5단계에서 넣을 부팅 설정 파일을 올립니다. range의 WAF와 infra 역할 이미지가 쓰는 cloud-init 설정과
유닛 파일입니다.

```bash
ssh -i "$KEY" ubuntu@$ADDR 'mkdir -p /tmp/boot-time'
scp -i "$KEY" deploy/roles/waf/cloud-init.cfg deploy/roles/waf/cloud-*.service ubuntu@$ADDR:/tmp/boot-time/
ssh -i "$KEY" ubuntu@$ADDR 'ls /tmp/boot-time'
```

`cloud-init.cfg`와 `cloud-`로 시작하는 `.service` 파일 5개가 나오면 됩니다.

## 2. 서비스 올리기

서비스는 부팅만으로, 인터넷 없이 떠야 합니다. 띄우는 방식은 다음과 같습니다.

- compose 방식. 워게임 1이 이 방식입니다. 서비스에 `restart:`를 두지 않고, 부팅 때 systemd 유닛 하나가
  `docker compose up -d --wait`로 컨테이너를 띄우고 모두 healthy가 될 때까지 기다립니다. 웹 서비스와 DB는 함께 띄웁니다(2.3). Docker의 재시작 정책으로 띄우면
  Docker가 `depends_on`을 보지 않고 모든 컨테이너를 한꺼번에 띄워, 시작할 때 DB가 있어야 하는 웹 서비스는 DB를 못
  찾고 죽었다가 다시 뜨기를 되풀이합니다(게시판이 시작할 때마다 `migrate`를 돌리던 워게임 1에서 30~55초).
  `pull_policy: never`로 부팅 때 이미지를 받으러 나가지 않습니다.
- VM 설치 방식. apt나 설치 스크립트로 깔고 `sudo systemctl enable <서비스>`로 부팅 때 뜨게 합니다. 2.2,
  2.3을 건너뛰고, HTTPS 예제는 2.4, 워게임 2는 2.5로 갑니다.

어느 쪽이든 서비스는 포트 하나로 받습니다. 80, 443, 3000, 5000, 8000, 8080, 8443 중 하나여야 하고, 보통 웹이면
80이나 443입니다. 이 아래 명령은 작업용 VM에서 실행합니다.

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
25분에 받았습니다. 2026-12-09에는 작업용 VM 2대 중 1대가 기본 미러(`nova.clouds.archive.ubuntu.com`)에서
`apt-get update`에만 8분 넘게 걸리고 설치도 멈췄는데, 다른 1대는 같은 명령이 70초에 끝났습니다. 멈춘 듯 느리면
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
sudo install -m 0644 /tmp/$W/compose.yaml /tmp/$W/compose.init.yaml /opt/board/
echo "CR_IMAGE_TAG=$TAG" | sudo tee /opt/board/.env
cd /opt/board
sudo docker compose config --images | xargs -r -n1 sudo docker pull
sudo docker compose -f compose.yaml -f compose.init.yaml up -d --wait --wait-timeout 600 board-db
sudo docker compose run --rm board sh -c 'python manage.py migrate --noinput && python manage.py seed'
sudo docker compose up -d --wait --wait-timeout 600
sudo install -m 0644 /tmp/$W/boot/board-up.service /etc/systemd/system/board-up.service
sudo systemctl daemon-reload
sudo systemctl enable board-up.service
```

게시판 이미지의 `entrypoint.sh`는 컨테이너가 뜰 때마다 `migrate`와 `seed`를 돌립니다. 워게임 1의 `compose.yaml`은
`board`의 `command`를 gunicorn으로 바꿔 이 둘을 건너뜁니다. `migrate`와 `seed`는 위의 `docker compose run`으로
여기서 한 번만 돌리고, 그 결과는 `board-db` 볼륨에 남아 이미지에 들어갑니다. range의 부팅에서는 컨테이너를 시작만
합니다.

`board-db`도 MySQL 이미지의 entrypoint(`docker-entrypoint.sh`)를 건너뛰고 `mysqld`를 `mysql` 계정으로 바로
띄웁니다. entrypoint는 볼륨이 비어 있을 때 DB와 `board` 계정을 만들고, 볼륨에 DB가 있어도 시작할 때마다 설정을
확인하느라 `mysqld`를 띄우기 전에 2.7~5.2초를 씁니다(2026-12-21 작업용 VM의 재부팅 8번). 그래서 빈 볼륨에 DB를
만드는 첫 시작만 `compose.init.yaml`을 겹쳐 entrypoint로 띄웁니다. 그 뒤의 `docker compose up`이 `board-db`를
`compose.yaml`대로 다시 만들고, 볼륨의 DB는 그대로 씁니다. `--skip-log-bin`은 워게임 1이 쓰지 않는 binary log를
끕니다.

`board-up.service`는 부팅 때 `/opt/board`에서 `docker compose up -d --wait`를 한 번 돌립니다. `board-db`와
`board`를 함께 띄우고, 둘 다 healthy가 되면 끝납니다. 게시판은 요청을 받을 때 DB에 붙으므로 DB보다 먼저 떠도
죽지 않고, DB가 받기 전까지 health check만 실패합니다. `board`의 health check는 `curl`로 `/`가 200을 주는지
봅니다. python으로 보면 확인할 때마다 인터프리터를 띄워, 부팅하는 동안 DB와 CPU를 나눠 씁니다.
`Before=cloud-final.service`라 range는 이 유닛이 끝난 뒤에 준비 완료가 됩니다.

`pull_policy: never`인 서비스는 `docker compose pull`이 건너뛰므로(`Skipped`) 이미지를 하나씩 `docker pull`로
받습니다. 자기 서비스도 같은 방법으로 받습니다.

확인:

```bash
sudo docker compose ps --format '{{.Name}} {{.Status}}'
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/
systemctl is-enabled board-up.service
```

서비스마다 `Up ... (healthy)`이고 `200`, `enabled`가 나오면 됩니다.

### 2.4 VM 설치 방식으로 게시판을 HTTPS 443에 올리기

워게임 1과 같은 게시판(`apps/board`)을 컨테이너 없이 설치합니다. MySQL과 nginx는 apt로 깔고, 게시판은 Python 가상
환경에 넣어 systemd 유닛으로 띄웁니다. nginx가 자체 서명 인증서로 443에서 HTTPS를 받아 게시판(127.0.0.1:8000)에
넘깁니다. range의 WAF는 이 443에 HTTPS로 붙고 인증서를 확인하지 않으므로 자체 서명 인증서로 충분합니다.

먼저 사이트 이름을 적습니다. 인증서 이름에 씁니다.

```bash
SITE=w3.<사이트 도메인>
```

MySQL, nginx, 게시판을 빌드할 패키지를 깔고 게시판의 DB와 계정을 만듭니다. mysql-server는 설치하면서 서비스를 켜고
부팅 때 뜨도록 등록합니다. root는 비밀번호 없이 소켓으로 들어갑니다.

```bash
sudo apt-get update
sudo apt-get install -y python3-venv python3-dev build-essential pkg-config libmysqlclient-dev mysql-server nginx
sudo mysql -e "CREATE DATABASE board CHARACTER SET utf8mb4; CREATE USER 'board'@'localhost' IDENTIFIED BY 'board'; GRANT ALL ON board.* TO 'board'@'localhost';"
```

`apt-get update`나 설치가 멈춘 듯 느리면 2.2 끝의 미러 바꾸기를 하고 다시 합니다.

게시판을 `/opt/board`에 넣고 처음 데이터까지 넣습니다.

```bash
sudo install -d -m 0755 /opt/board
sudo cp -r /tmp/board/. /opt/board/
cd /opt/board
sudo python3 -m venv venv
sudo venv/bin/pip install -r requirements.txt Django==3.2.4 setuptools
sudo install -d posts/static/vendor
sudo curl -fsSL -o posts/static/vendor/bootstrap.min.css https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css
sudo env BOARD_DB_HOST=localhost venv/bin/python manage.py collectstatic --noinput
sudo env BOARD_DB_HOST=localhost venv/bin/python manage.py migrate --noinput
sudo env BOARD_DB_HOST=localhost venv/bin/python manage.py seed
```

Django는 워게임 1의 `apps/board/Dockerfile`과 같은 3.2.4입니다. 이 판의 `QuerySet.order_by`에는 SQL 인젝션
취약점 CVE-2021-35042가 있고, 워게임 1의 sqlmap 공격 요청이 이것을 씁니다. Django 3.2는 Python 3.12(Ubuntu 24.04)에서
빠진 `distutils`를 쓰므로 그것을 대신 주는 setuptools를 같이 깝니다. `BOARD_DB_HOST=localhost`면 게시판이 MySQL
소켓으로 붙습니다.

게시판을 띄우는 유닛을 만들고 켭니다. gunicorn은 root가 아닌 `board` 계정으로 돕니다.

```bash
sudo useradd --system --no-create-home --shell /usr/sbin/nologin board
sudo tee /etc/systemd/system/board.service >/dev/null <<'EOF'
[Unit]
Description=board (gunicorn)
Requires=mysql.service
After=mysql.service

[Service]
User=board
Group=board
WorkingDirectory=/opt/board
Environment=BOARD_DB_HOST=localhost
ExecStart=/opt/board/venv/bin/gunicorn board.wsgi:application --bind 127.0.0.1:8000 --workers 3
Restart=on-failure

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now board.service
```

인증서를 만들고 nginx가 443에서 받게 합니다. 기본 사이트를 지워 80에서는 받지 않습니다.

```bash
sudo openssl req -x509 -newkey rsa:2048 -noenc -days 3650 -subj "/CN=$SITE" \
  -keyout /etc/ssl/private/board.key -out /etc/ssl/certs/board.crt
sudo tee /etc/nginx/sites-available/board >/dev/null <<'EOF'
server {
    listen 443 ssl default_server;
    server_name _;
    ssl_certificate /etc/ssl/certs/board.crt;
    ssl_certificate_key /etc/ssl/private/board.key;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }
}
EOF
sudo rm -f /etc/nginx/sites-enabled/default
sudo ln -sf /etc/nginx/sites-available/board /etc/nginx/sites-enabled/board
sudo nginx -t
sudo systemctl enable nginx
sudo systemctl reload nginx
```

인증서는 10년짜리입니다. 이미지로 굳힌 뒤에는 range마다 같은 인증서를 씁니다.

확인:

```bash
systemctl is-enabled mysql board nginx
curl -sk -o /dev/null -w '%{http_code}\n' https://127.0.0.1/
echo | openssl s_client -connect 127.0.0.1:443 2>/dev/null | openssl x509 -noout -subject
ss -ltn | grep -E ':(80|443|8000|3306) '
```

`enabled` 3줄, `200`, `subject=CN = <사이트 이름>`이 나오고, 443은 `0.0.0.0`, 8000과 3306은 `127.0.0.1`에서만
받고 80은 없으면 됩니다. 2026-12-10 dba.small 작업용 VM에서 이 절의 명령을 그대로 돌려 이 결과를 봤습니다.
`apt-get update`는 23초, 패키지 설치는 3분 31초, 게시판의 pip 설치부터 seed까지는 64초 걸렸습니다.

### 2.5 워게임 2: 설치 스크립트로 옛 버전 설치

워게임 2는 2024년 7월의 동아리 웹사이트입니다. 소프트웨어는 모두 그달의 버전입니다. Ubuntu 22.04, nginx 1.18.0, PHP
8.1.2, MariaDB 10.6.18, WordPress 6.4.5, KBoard 6.3, MangBoard 2.1.1입니다. 작업용 VM도 Ubuntu의 2024년 7월 26일
cloud image로 띄웁니다(이 클라우드에서는 `ubuntu-22.04-20240726`). 패키지는 `https://snapshot.ubuntu.com`의 2024년 7월
29일 저장소에서 받습니다.

사이트 파일과 DB는 `site.tar.gz` 하나에 들어 있습니다. 회원, 글, 사진은 새로 만든 것이고 실제 회원 정보는 없습니다. 이
파일은 공개 저장소에 올리지 않습니다.

```bash
scp -i "$KEY" site.tar.gz ubuntu@$ADDR:/tmp/$W/
ssh -i "$KEY" ubuntu@$ADDR "echo SITE_NAME=$SITE | sudo tee /etc/slot.env; sudo bash /tmp/$W/install.sh /tmp/$W/site.tar.gz"
```

`install.sh`는 3분 28초 걸렸습니다(2026-12-23). 판정 파일(4단계)과 부팅 설정(5단계)도 이 스크립트가 넣습니다.
range에서는 플랫폼이 `/etc/slot.env`에 사이트 이름을 적고, WordPress가 그 이름으로 자기 주소를 만듭니다.

확인:

```bash
dpkg-query -W -f '${Package} ${Version}\n' nginx-core php8.1-fpm mariadb-server-10.6
curl -s -o /dev/null -w '%{http_code}\n' -H "Host: $SITE" http://127.0.0.1/
systemctl is-enabled site-ready.service
```

`1.18.0-6ubuntu14.4`, `8.1.2-1ubuntu2.18`, `1:10.6.18-0ubuntu0.22.04.1`, `200`, `enabled`가 나오면 됩니다.

## 3. 처음 데이터 확인

학습자가 라운드를 시작할 때 보게 될 상태입니다. 회원, 글, 상품처럼 공격자가 노릴 데이터가 있어야 목표가
생깁니다. 예제는 2단계에서 데이터를 넣었습니다. 워게임 1은 2.3의 `docker compose run`이 돌린 `manage.py seed`가
회원(admin, jiwoo, minseo)과 글, 댓글을 넣고, 워게임 2는 `site.tar.gz`의 DB에 모두 들어 있습니다. 자기 서비스는 관리자 화면이나 SQL로 넣습니다.

확인, 워게임 1:

```bash
sudo docker exec -e MYSQL_PWD=board board-db mysql -N -uboard board -e 'SELECT username FROM auth_user; SELECT COUNT(*) FROM posts_post'
```

`admin`, `jiwoo`, `minseo`와 글 수가 나오면 됩니다.

확인, 워게임 2:

```bash
sudo mariadb -N wpdb -e "SELECT COUNT(*) FROM mb_users; SELECT COUNT(*) FROM wp_kboard_board_content; SELECT user_id, user_level FROM mb_users WHERE user_id IN ('webadmin','hyunwoo')"
```

`25`, `57`, `hyunwoo 1`, `webadmin 10`이 나오면 됩니다. 회원 25명의 비밀번호 해시가 목표이고, 등급 10이 게시판
관리자입니다.

확인, HTTPS 예제:

```bash
sudo mysql -N board -e 'SELECT username FROM auth_user; SELECT COUNT(*) FROM posts_post'
```

워게임 1과 같이 `admin`, `jiwoo`, `minseo`와 글 수가 나오면 됩니다.

브라우저로 사이트를 열어 고객이 쓰는 흐름을 직접 눌러 봅니다. 워게임 1과 HTTPS 예제는 글 읽기, 검색, 로그인이고,
워게임 2는 보안뉴스, 갤러리, 로그인입니다. 내 PC에서 터널을 엽니다.

```bash
ssh -i "$KEY" -L 8080:127.0.0.1:80 ubuntu@$ADDR
```

내 PC 브라우저에서 `http://127.0.0.1:8080`을 엽니다. HTTPS 예제는 `-L 8443:127.0.0.1:443`으로 열고
`https://127.0.0.1:8443`을 엽니다. 자체 서명 인증서라 브라우저가 경고를 띄우면 그대로 들어갑니다. 여기서 눌러 본
흐름이 7단계의 정상 요청이 됩니다.

## 4. 판정 파일 넣기

플랫폼은 라운드 동안 이 두 파일을 실행해서 목표를 잃었는지 압니다. 학습자 쪽에서는 이 파일에 닿지 않습니다.

| 파일 | 언제 | 하는 일 | 출력 |
|---|---|---|---|
| `/opt/range/reset` | 라운드 시작 때 한 번 | 지킬 값을 새로 정함(예: 회원 비밀번호를 바꿈) | `{"values": {"<id>": "<값>"}}`. 공격자가 가져간 값과 이 값을 맞춰 봄 |
| `/opt/range/check` | 라운드 시작 때, 라운드 동안에는 공격 요청이 edge를 지나거나(1초 모아서) 도구 실행이 끝날 때마다, 라운드가 끝난 뒤 한 번 | 서비스 데이터에서 잃은 목표를 찾음(예: 새 관리자 계정, 바뀐 설정) | `{"lost": [{"objective": "<이름>", "at": "<시각>", "evidence": "<근거>"}]}`. 없으면 `{"lost": []}` |

둘 다 지킬 규칙이 같습니다.

| 규칙 | 지키지 않으면 |
|---|---|
| root 소유, 권한 700(`chmod 700`) | 워게임 점검이 통과하지 않음. root 소유가 아니거나 root 말고도 쓸 수 있으면 라운드에서도 실행하지 않음 |
| 입력을 읽지 않음. 플랫폼은 `ssh -n`으로 실행함 | 입력이 비어 있어 멈추거나 틀린 값이 나옴 |
| 120초 안에 끝남 | 판정 못 함 |
| 0으로 끝나고 표준 출력에 JSON 하나만 찍음. 진행 글은 표준 오류로 | 판정 못 함 |
| `values`의 값은 비지 않은 글자 | 판정 못 함 |
| `at`은 시간대가 붙은 ISO 8601 시각(`2026-12-08T14:03:11.489622+00:00`) | 판정 못 함 |
| `objective`는 워게임 목표에 적은 check 이름 | 판정 못 함 |

판정 못 한 라운드는 정답 데이터를 읽지 못한 것으로 남고, 어떤 목표도 잃지 않습니다.

가져간 값으로만 판정하는 워게임은 reset만, 변조로만 판정하는 워게임은 check만 둡니다. 워게임 1은 reset만,
워게임 2는 둘 다 씁니다. reset이 있는 워게임은 목표를 잃은 뒤에도 같은 range에서 다시 라운드를 할 수 있으므로, reset은
공격자가 바꾼 데이터도 처음으로 되돌려야 합니다.

### 4.1 워게임 1: reset

`range/reset`은 회원 비밀번호를 라운드마다 바꾸고 모든 회원의 비밀번호 해시를 찍습니다. seed가 만든 일반 회원
jiwoo, minseo는 정상 고객이 로그인에 쓰므로 처음 비밀번호를 바꾸지 않고, 나머지 계정은 무작위 비밀번호로 바꿉니다. 해시는 salt가 새로 붙으므로
비밀번호가 같아도 라운드마다 다릅니다. 앞 라운드에서 가져간 해시로는 목표를 잃지 않습니다.

비밀번호를 바꾸기 전에 가장 최근 글이 어제 날짜가 되도록 글과 댓글의 날짜를 모두 같은 날수만큼 미룹니다. range의
부팅은 `seed`를 돌리지 않으므로(2.3), 이미지를 만든 지 오래돼도 글 날짜는 라운드 날에 맞춰집니다.

```bash
sudo install -d -m 0755 /opt/range
sudo install -o root -g root -m 0700 /tmp/$W/range/reset /opt/range/reset
```

확인:

```bash
sudo stat -c '%U %a' /opt/range/reset
sudo /opt/range/reset < /dev/null | python3 -c 'import json,sys; v=json.load(sys.stdin)["values"]; print(len(v), sorted(v))'
sudo /opt/range/reset < /dev/null | sha256sum; sudo /opt/range/reset < /dev/null | sha256sum
sudo docker exec -e MYSQL_PWD=board board-db mysql -N -uboard board -e 'SELECT DATE(MAX(created_at) + INTERVAL 9 HOUR) FROM posts_post'
```

`root 700`, `3 ['admin', 'jiwoo', 'minseo']`, 서로 다른 해시 2줄, 어제 날짜가 나오면 됩니다.

### 4.2 워게임 2: reset과 check

`range/reset`은 DB를 처음 상태로 되돌리고 사진 파일을 다시 채운 뒤, 회원 25명의 비밀번호 해시를 새로 만들어
찍습니다. 정상 고객과 공격 문제가 쓰는 jiwoo, minseo, hyunwoo의 비밀번호는 그대로이고 나머지는 무작위입니다. 1초 안팎
걸립니다.

`range/check`는 DB의 trigger가 적어 둔 기록을 읽습니다. `judge.sql`이 만드는 trigger는 회원 등급이 10으로 오를 때와
보안뉴스 사진이 지워질 때 그 시각을 마이크로초까지 적습니다. 사이트가 쓰는 DB 계정은 이 기록과 trigger를 고칠 수
없습니다.

확인:

```bash
sudo stat -c '%U %a' /opt/range/reset /opt/range/check
sudo /opt/range/reset < /dev/null | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["values"]))'
sudo /opt/range/check < /dev/null
sudo mariadb wpdb -e "UPDATE mb_users SET user_level=10 WHERE user_id='hyunwoo'"
sudo /opt/range/check < /dev/null
sudo /opt/range/reset < /dev/null > /dev/null; sudo /opt/range/check < /dev/null
```

`root 700` 2줄, `25`, `{"lost": []}`, `board_admin`이 든 줄, 다시 `{"lost": []}`가 나오면 됩니다.

### 4.3 HTTPS 예제: reset

워게임 1의 `range/reset`과 하는 일이 같습니다. docker 대신 가상 환경의 `manage.py`로 비밀번호를 바꾸고, root의
`mysql`로 해시를 읽습니다.

```bash
sudo install -d -m 0755 /opt/range
sudo tee /opt/range/reset >/dev/null <<'EOF'
#!/usr/bin/python3
import json
import subprocess
import sys

CUSTOMERS = {"jiwoo": "jiwoo1234", "minseo": "minseo1234"}
ACCOUNTS = "SELECT username, password FROM auth_user ORDER BY username"
NEWEST_POST_TO_YESTERDAY_IN_SEOUL = (
    "SET @behind = (SELECT DATEDIFF(DATE(UTC_TIMESTAMP() + INTERVAL 9 HOUR), DATE(MAX(created_at) + INTERVAL 9 HOUR)) - 1"
    " FROM posts_post);"
    " UPDATE posts_post SET created_at = created_at + INTERVAL @behind DAY WHERE @behind > 0;"
    " UPDATE posts_comment SET created_at = created_at + INTERVAL @behind DAY WHERE @behind > 0;")


def ran(argv, given=None):
    done = subprocess.run(argv, input=given, capture_output=True, text=True, timeout=50, cwd="/opt/board",
                          env={"PATH": "/usr/bin:/bin", "BOARD_DB_HOST": "localhost"})
    if done.returncode != 0:
        sys.stderr.write(f"{argv[0]} exited {done.returncode}: {done.stderr[-300:]}\n")
        sys.exit(1)
    return done.stdout


ran(["mysql", "-N", "-B", "board", "-e", NEWEST_POST_TO_YESTERDAY_IN_SEOUL])
ran(["/opt/board/venv/bin/python", "manage.py", "set_passwords"], json.dumps(CUSTOMERS))
rows = [line.split("\t") for line in ran(["mysql", "-N", "-B", "board", "-e", ACCOUNTS]).splitlines()]
values = {row[0]: row[1] for row in rows if len(row) == 2 and row[0] and row[1]}
if not values:
    sys.stderr.write("auth_user holds no account\n")
    sys.exit(1)
print(json.dumps({"values": values}))
EOF
sudo chown root:root /opt/range/reset
sudo chmod 700 /opt/range/reset
```

확인은 4.1과 같고 날짜는 `sudo mysql -N board -e 'SELECT DATE(MAX(created_at) + INTERVAL 9 HOUR) FROM posts_post'`로
봅니다. `root 700`, `3 ['admin', 'jiwoo', 'minseo']`, 서로 다른 해시 2줄, 어제 날짜가 나오면 됩니다.

## 5. 재부팅 확인과 정리

range에서는 아무도 서비스를 켜 주지 않습니다. 재부팅만으로 뜨는지 봅니다.

재부팅하기 전에 range의 WAF와 infra 역할 이미지(`deploy/roles/waf/install.sh`)와 같은 부팅 설정을 넣습니다. 아래
재부팅으로 이 설정까지 확인합니다.

```bash
printf 'GRUB_CMDLINE_LINUX_DEFAULT="console=ttyS0 quiet fsck.mode=skip"\nGRUB_FORCE_PARTUUID=%s\n' \
  "$(sudo blkid -s PARTUUID -o value "$(findmnt -no SOURCE /)")" | sudo tee /etc/default/grub.d/60-boot-time.cfg
sudo update-grub
sudo install -m 0644 /tmp/boot-time/cloud-init.cfg /etc/cloud/cloud.cfg.d/91-boot-time.cfg
sudo install -m 0644 /tmp/boot-time/cloud-*.service /etc/systemd/system/
sudo install -d -m 0755 /etc/systemd/system/cloud-init.target.wants
sudo ln -sfn /etc/systemd/system/cloud-init-main.service /etc/systemd/system/cloud-init.target.wants/cloud-init-main.service
sudo systemctl daemon-reload
```

| 파일 | 하는 일 |
|---|---|
| `/etc/default/grub.d/60-boot-time.cfg` | 커널을 initramfs 없이 root 파티션(`PARTUUID`)에서 바로 올림. 콘솔은 직렬 하나만 쓰고, 부팅 메시지를 찍지 않고(`quiet`), 부팅 때 fsck를 건너뜀. initramfs 없이 뜨지 못하면 Ubuntu의 GRUB이 다음 부팅을 initramfs로 함 |
| `/etc/cloud/cloud.cfg.d/91-boot-time.cfg` | cloud-init이 config drive를 먼저 보고, slot의 user data가 쓰는 모듈만 돌리고, 호스트 키는 ed25519만 만듦. 이름이 Ubuntu의 `90_dpkg.cfg`보다 뒤에 와야 그 파일의 `datasource_list`를 덮음 |
| `/etc/systemd/system/cloud-*.service` | cloud-init의 4단계를 프로세스 하나(`cloud-init --all-stages`)로 돌림 |

이 cloud-init 설정은 디스크를 늘리는 모듈(`growpart`)을 돌리지 않습니다. 작업용 VM을 0.1의 `FLAVOR`로 띄웠으면
디스크가 이미 range의 target과 같은 크기입니다.

워게임 1은 부팅 디스크의 read-ahead도 커널 기본값 128 KiB에서 4 MiB로 늘립니다. 128 KiB로는 range의 target이
containerd, dockerd, docker compose 프로그램을 조금씩 나눠 읽어, 셋이 시작한 뒤 첫 로그를 찍기까지 12.7, 9.7,
11.8초가 걸렸습니다. 늘린 뒤에는 1.1~1.6, 1.4~1.6, 2.2~2.7초였고, target의 부팅부터 ready 파일까지가 79~80초에서
60~62초로 줄었습니다(2026-12-21).

```bash
sudo install -m 0644 /tmp/$W/boot/60-vda-read-ahead.rules /etc/udev/rules.d/60-vda-read-ahead.rules
```

```bash
sudo reboot
```

다시 들어가서 부팅이 끝나기를 기다립니다.

```bash
ssh -i "$KEY" ubuntu@$ADDR
sudo cloud-init status --wait
```

ssh는 부팅이 끝나기 전에도 들어가집니다. `cloud-init status --wait`가 `status: done`을 찍을 때까지 기다린 뒤에
아래를 봅니다. 워게임 2의 부팅 유닛은 cloud-init의 마지막 단계보다 먼저 끝나므로 `done`이면 유닛도 끝났습니다. 그
전에 보면 유닛이 `activating`이고 check는 DB에 닿지 못해 실패합니다.

compose 방식(워게임 1):

```bash
systemctl is-active board-up.service
sudo docker ps --format '{{.Names}} {{.Status}}'
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/
```

`active`, 컨테이너가 모두 `Up ... (healthy)`, `200`이 나오면 됩니다.

VM 설치 방식(HTTPS 예제):

```bash
systemctl is-active mysql board nginx
curl -sk -o /dev/null -w '%{http_code}\n' https://127.0.0.1/
```

`active` 3줄과 `200`이 나오면 됩니다. 워게임 2는 다음을 봅니다.

```bash
systemctl is-active mariadb php8.1-fpm nginx site-ready
sudo /opt/range/check < /dev/null
```

`active` 4줄과 `{"lost": []}`가 나오면 됩니다.

어느 방식이든 부팅 설정을 봅니다.

```bash
cat /proc/cmdline
sudo dmesg | grep -ci initramfs
systemctl show cloud-init-main.service -p Result --value
```

`root=PARTUUID=... quiet fsck.mode=skip panic=-1`, `0`, `success`가 나오면 됩니다. 둘째 줄이 `0`이 아니면 커널이
initramfs 없이 뜨지 못한 것입니다. 그때는 `sudo rm /etc/default/grub.d/60-boot-time.cfg`와 `sudo update-grub`을
돌리고 다시 재부팅합니다.

워게임 1은 read-ahead도 봅니다.

```bash
cat /sys/block/vda/queue/read_ahead_kb
```

`4096`이 나오면 됩니다.

cloud-init의 마지막 단계가 무엇을 기다렸는지도 봅니다.

```bash
systemd-analyze critical-chain cloud-final.service | head -6
```

앞의 2줄은 출력 읽는 법이고, 그 아래 `cloud-final.service` 줄 바로 밑에 `multi-user.target`, 그 밑에 서비스를
띄우는 유닛이 나오면 됩니다. 워게임 1은 `board-up.service`, 워게임 2는 `site-ready.service`입니다(작업용
VM에서 `systemd-analyze`의 부팅 시간이 2026-12-09 워게임 1은 72초, 2026-12-23 워게임 2는 12.7초). HTTPS 예제는 2.4에서 켠
`board.service`, `mysql.service`, `nginx.service` 가운데 하나가 나오면 됩니다(2026-12-10 `board.service`,
userspace 23.2초). `snapd.seeded.service`나 `apt-daily-upgrade.service`가 보이면 2.1을 다시 봅니다.

이제 첫 부팅에 할 일을 미리 끝내고 작업용 VM의 흔적을 지웁니다. `ldconfig`부터 `systemd-update-done`까지는
패키지를 깐 뒤 첫 부팅에서 systemd가 하는 갱신(`ConditionNeedsUpdate`)입니다. 빠뜨리면 range VM마다 첫 부팅에서
이 일을 합니다. kali 역할 이미지는 이것이 빠져 range마다 `ldconfig.service`에 44~48초를 썼습니다(2026-12-20).
재부팅 때 cloud-init이 `/etc/hosts`에 작업용 VM의 이름을 127.0.1.1로 적었으므로 그 줄도 지웁니다. range에서는
cloud-init이 그 VM의 이름으로 다시 적습니다.
`cloud-init clean`을 빼면 range에서 cloud-init이 다시 돌지 않아 플랫폼이 이
VM에 ssh로 들어가지 못하고 판정도 하지 못합니다. `/etc/machine-id`를 비우면 range VM마다 새 machine id를 받습니다.
`authorized_keys`를 지우면 이미지에 내 키가 남지 않습니다. 지금 열린 ssh 연결은 끊기지 않습니다.

워게임 1은 3단계에서 로그인한 세션(`django_session`)을 먼저 지웁니다. 세션이 이미지에 남으면 range마다 같은 세션
쿠키로 로그인됩니다. HTTPS 예제는 `sudo mysql board -e 'DELETE FROM django_session'`로 지웁니다.

```bash
sudo docker exec -e MYSQL_PWD=board board-db mysql -uboard board -e 'DELETE FROM django_session'
```

워게임 2는 아래 명령 대신 내 PC에서 `seal.sh` 하나를 돌립니다. 같은 일을 하고 VM을 끕니다.

```bash
ssh -i "$KEY" ubuntu@$ADDR 'sudo bash -s' < wargames/w2/image/seal.sh
```

나머지는 다음을 돌립니다.

```bash
sudo sed -i '/^127\.0\.1\.1[[:space:]]/d' /etc/hosts
sudo ldconfig
sudo systemd-sysusers
sudo journalctl --update-catalog
sudo /usr/lib/systemd/systemd-update-done
sudo cloud-init clean --logs
sudo truncate -s 0 /etc/machine-id
sudo rm -f /root/.bash_history
rm -f ~/.bash_history ~/.ssh/authorized_keys
```

확인:

```bash
systemd-analyze condition 'ConditionNeedsUpdate=/etc' | tail -1
grep -c '^127\.0\.1\.1' /etc/hosts
sudo cloud-init status
wc -c < /etc/machine-id
ls ~/.ssh
```

`Conditions failed.`, `0`, `status: not started` 또는 `status: not run`, `0`이 나오고 `authorized_keys`가 없으면 됩니다. 확인이 끝나면 끕니다.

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

첫 줄은 아무것도 나오지 않고, 둘째 줄에 이미지 id가 나오면 됩니다. 이 이미지를 7단계에서 워게임의 이미지로
고릅니다.

## 7. 워게임 만들기

여기부터는 브라우저에서 관리자 계정으로 합니다. 상단 메뉴의 관리자(`/staff`)를 누르면 왼쪽에 워게임, 계정, range
메뉴가 있고, 워게임 화면의 왼쪽 목록에 워게임과 그 워게임의 문제가 나옵니다. 목록 위의 추가를 누르고 직접 설정을
누르면 새 워게임이 열립니다. 맨 위에 이름과 설명 칸이 있고, 나머지는 직접 설정 아래에 다음 탭으로 나뉩니다. 저장한
워게임을 다시 열면 직접 설정이 접혀 있으므로 눌러서 펼칩니다.

| 탭 | 쓰는 내용 | 이 가이드 |
|---|---|---|
| 사이트 | 사용 기술, 이미지, 포트 | 7.1 |
| 목표 | 목표와 판정 | 7.2 |
| 요청 | 정상 요청, 공격 요청, 보내 보기 | 7.3, 7.4, 7.5 |
| IDS 룰 | 시작 IDS 룰 | 7.1 |
| 미션 | sandbox 단계 | 7.6 |
| 점검 | 점검과 그 결과 | 8 |
| 문제 | 이 워게임의 문제. 워게임을 저장한 뒤에 나옴 | 9 |

이름과 설명, 사이트 탭부터 미션 탭까지는 한 문서라서 저장을 한 번 누르면 모두 저장됩니다. 저장하지 않고 탭을 옮겨도 쓴 내용은
남아 있고, 다른 워게임이나 다른 화면으로 가려고 하면 "저장하지 않은 변경 사항이 사라집니다."가 나옵니다. 저장이
거절되면 오류가 있는 탭에 `오류 1개`처럼 개수가 붙습니다.

처음 저장하면 번호를 받고 버전 1이 점검 전 상태로 저장됩니다. 점검을 통과한 버전이 생기기 전에는 학습자의 문제
목록에 나오지 않습니다.

예제 w1, w2는 이미 플랫폼에 있으니 목록에서 열어 칸마다 무엇이 들어 있는지 볼 수 있습니다. 같은 내용이
`wargames/w1/wargame.json`, `wargames/w2/wargame.json`에 있습니다. 다른 플랫폼으로 옮길 때는 직접 설정을 펼치면 나오는 내보내기로 받은
파일을 그쪽 목록의 가져오기로 넣습니다.

### 7.1 칸

| 칸 | 설명 | 워게임 1 | 워게임 2 | HTTPS 예제 |
|---|---|---|---|---|
| 이름 | 학습자가 문제 목록에서 보는 이름. 꼭 씀 | 커뮤니티 게시판 | 동아리 웹사이트 | 커뮤니티 게시판 HTTPS |
| 사용 기술 | 이름과 같이 보이는 한 줄. 비워도 됨 | Django, MySQL | WordPress, PHP, MariaDB | Django, MySQL, nginx |
| 설명 | 학습자가 읽는 사이트 소개. 비워도 됨 | 동네 커뮤니티 게시판 소개 2문장 | 동아리 웹사이트와 플러그인 소개 | 비움 |
| 이미지 | 6단계에서 만든 이미지. 클라우드의 `active` 이미지 목록에서 고름. Docker 이미지로 만든 워게임에는 이 칸 대신 이름 아래에 Docker 이미지 칸이 있음 | `w1-board-v9` | `w2-club-v3` | `w3-board-v1` |
| 포트 | WAF가 요청을 넘길 target의 포트. 2단계에서 서비스가 받는 포트 | 80 | 80 | 443 |
| 사이트 주소 | 입력칸 없음. 번호로 정해짐. 저장 전에는 받을 번호로 보임 | `w1.range.fsl.aps.or.kr` | `w2.range.fsl.aps.or.kr` | `w3.range.fsl.aps.or.kr` |
| 시작 IDS 룰 | 라운드가 시작할 때 IDS 센서가 가진 Suricata 룰. 한 줄에 룰 하나. 새 워게임은 비어 있음 | SQL 인젝션, XSS, 경로 트래버설 룰 4개 | MangBoard와 KBoard 공격 룰 5개 | 비움 |

포트가 443이나 8443이면 WAF가 target에 HTTPS로 붙습니다. 학습자와 고객은 어느 워게임이든 `https://<사이트 주소>`로
들어오고, range의 edge가 TLS를 풀어 WAF에 평문 HTTP로 넘깁니다. IDS 센서는 이 edge와 WAF 사이를 보므로 target의
포트와 상관없이 HTTP 내용을 보는 IDS 룰이 울리고, WAF가 막은 요청에도 알림을 냅니다.

시작 IDS 룰은 저장할 때 룰마다 형식을 검사합니다. `alert` 같은 동작, 헤더, 괄호로 묶은 옵션, 옵션마다 끝의 세미콜론,
1 이상의 `sid`가 있어야 합니다. 형식이 틀린 룰이 있으면 "저장하지 못했습니다" 아래에 그 룰이 시작하는 줄 번호가
나옵니다. 없는 키워드 같은 오류는 점검이 range를 띄운 뒤 바로 Suricata로 읽어 보고 그 줄 번호와 Suricata가 찍은 글을
보여 줍니다.

### 7.2 목표

목표 하나가 결과 화면의 한 줄이 되고, 학습자는 목표마다 탈취 O/X를 봅니다. 목표 아래 추가를 누르고 목표 이름,
판정, 판정 옆 칸 하나를 씁니다. 목표마다 아래 줄에 무엇이 어디에 있으면 탈취로 보는지 나옵니다.

| 판정 | 털렸다고 보는 때 | 옆 칸 | 읽는 판정 파일 |
|---|---|---|---|
| 가져간 값 일부 | 공격자가 가져간 데이터에 reset이 찍은 값이 옆 칸의 수 이상 들어 있음 | 맞아야 할 값 수 | reset |
| 가져간 계정 값 | 옆 칸 계정의 값이 들어 있음 | 계정(reset 출력의 이름) | reset |
| 가져간 값 전체 | reset이 찍은 값 가운데 옆 칸 비율 이상이 들어 있음 | 맞아야 할 비율(%. 100이면 전부) | reset |
| check 출력 | check가 옆 칸 이름으로 잃었다고 찍음 | check가 출력하는 이름 | check |

라운드에서는 공격자가 낸 탈취 데이터를, 보내 보기와 점검에서는 공격 요청의 응답(도구면 그 출력)을 reset 값과
맞춰 봅니다. 이미지에 넣을 판정 파일은 목표의 판정으로 정해지므로 고르는 칸이 없습니다.

| 워게임 | 목표 이름 | 판정 | 옆 칸 |
|---|---|---|---|
| 1, HTTPS 예제 | 게시판 계정 일부 탈취 | 가져간 값 일부 | 1 |
| 1, HTTPS 예제 | 게시판 관리자 계정 탈취 | 가져간 계정 값 | `admin` |
| 1, HTTPS 예제 | 게시판 전체 계정 탈취 | 가져간 값 전체 | 100 |
| 2 | 회원 DB 유출 | 가져간 값 일부 | 1 |
| 2 | 일반 계정을 게시판 관리자로 변경 | check 출력 | `board_admin` |
| 2 | 보안뉴스 사진 삭제 | check 출력 | `news_photo` |

### 7.3 정상 요청

정상 요청은 진짜 고객이 보내는 요청입니다. 라운드 동안 고객 프로그램이 이 요청을 되풀이해 보냅니다. 앞 페이지를 적은
요청은 앞 페이지를 먼저 GET하고, 답이 리다이렉트면 `Location`의 경로도 GET합니다. 모두 같은 고객 주소에서 나갑니다. 사람
방어자가 reload한 WAF 버전이 이 요청을 하나라도 막거나 그 `deny`가 고객 주소를 덮으면 실수 하나로 세고, 플랫폼이 직전
버전으로 되돌립니다. 3단계에서 브라우저로 눌러 본 흐름을 하나씩 적습니다. 정상 요청이 없어도
저장은 되지만, 그 워게임에는 고객이 오지 않고 실수도 세지 않아 모든 요청을 막는 WAF로 목표를 다 지킬 수 있습니다.

정상 요청과 공격 요청 아래 추가를 누르면 그 목록에 한 줄이 생깁니다.

| 칸 | 설명 |
|---|---|
| 제목 | 점검 줄과 보내 보기에서 이 요청을 부르는 이름 |
| 요청 | 프록시의 repeater처럼 적은 HTTP 요청. 첫 줄 `메서드 경로?쿼리`, 그 아래 헤더를 한 줄에 하나, 빈 줄, 본문(`이름=값&이름=값` 또는 JSON) |
| 앞 페이지 | 이 요청 전에 먼저 GET할 경로. CSRF 토큰처럼 매번 바뀌는 값을 가져올 때만 씀 |
| 앞 페이지에서 값을 가져올 정규식 | 앞 페이지 응답(헤더 포함)에서 찾을 정규식. `(?P<이름>…)`으로 묶은 값이 요청의 `{이름}` 자리에 들어감. 첫 번째 괄호는 `{nonce}`로도 씀 |
| 와야 할 응답 코드 | 이 코드여야 통과. 비우면 400 미만이면 통과 |
| 응답에 꼭 있어야 할 글자 | 응답 본문에 이 글자가 있어야 통과. 비워도 됨 |

요청에 `Host` 헤더는 적지 않습니다. 플랫폼이 사이트 이름으로 넣습니다. 다른 헤더에서 사이트 이름이 필요하면
`{site}`로 씁니다. 값 안의 `%`, `&`, `=`와 줄바꿈은 `%25`, `%26`, `%3D`, `%0A`로 씁니다. 브라우저 개발자 도구에서
복사한 `GET /login/ HTTP/1.1`처럼 끝에 붙은 HTTP 판은 저장할 때 빠집니다.

워게임 1의 정상 요청 3개를 예로 듭니다. HTTPS 예제도 이 3개를 씁니다.

게시글 목록 조회:

```http
GET /
```

일반 검색:

```http
GET /search/?q=모니터 암
```

jiwoo 계정 로그인. 앞 페이지는 `/accounts/login/`, 값을 가져올 정규식은
`csrftoken=(?P<cookie>[A-Za-z0-9]+)[\s\S]*name="csrfmiddlewaretoken" value="(?P<token>[A-Za-z0-9]+)"`입니다. 로그인
화면이 준 쿠키와 폼 토큰을 `{cookie}`, `{token}`에 넣습니다.

```http
POST /accounts/login/
Cookie: csrftoken={cookie}
Origin: https://{site}
Referer: https://{site}/accounts/login/

csrfmiddlewaretoken={token}&username=jiwoo&password=jiwoo1234
```

Django는 비밀번호가 틀려도 로그인 화면을 200으로 다시 보여 주므로, 로그인이 되는지까지 보려면 와야 할 응답 코드에
302를 적습니다. 비밀번호는 reset이 바꾸지 않는 고객 계정의 것이라야 합니다(4.1).

워게임 2의 댓글 요청은 앞 페이지에서 MangBoard의 nonce 3개를 한꺼번에 가져옵니다. 정규식의 첫 번째 괄호가 3개를
모두 묶고, 본문에는 `{nonce}` 하나를 적습니다.

### 7.4 공격 요청

공격 요청은 목표를 실제로 털 수 있는 요청입니다. 종류에서 HTTP 요청과 도구 중 하나를 고릅니다.

- HTTP 요청은 정상 요청과 같은 형식으로 적습니다.
- 도구는 kali에서 돌릴 명령 한 줄입니다. 프로그램은 `curl`과 `sqlmap`만 씁니다. 플랫폼은 명령 끝에 마커 헤더
  `X-Request-ID`를 붙여(`curl`은 `-H`, `sqlmap`은 `--headers=`) 그 실행이 보낸 요청을 알림, 털린 목표와 잇는데,
  이 헤더를 붙이는 방법을 확인한 프로그램이 이 둘뿐입니다. 다른 프로그램을 적으면 저장할 때
  "고를 수 없는 값입니다. 쓸 수 있는 값은 curl, sqlmap입니다."로 거절됩니다. `{target}`은 사이트 주소
  (`https://w1.range.fsl.aps.or.kr`), `{target_host}`는 사이트 이름이 됩니다.

그 밖의 칸은 다음과 같습니다.

| 칸 | 설명 |
|---|---|
| signature에 있어야 할 글자 | 이 공격에 IDS나 WAF가 낸 알림의 signature 일부. 7.5의 고르기로 넣고 공격을 가리키는 부분만 남김. 점검은 공격 요청마다 signature에 이 글자가 있는 알림이 나와야 통과 |
| 노리는 목표 | 이 요청이 실제로 털 수 있는 목표. 점검은 목표마다 노린 요청으로 털리는지 봄 |

워게임 1의 sqlmap 덤프 요청은 종류가 도구, 명령은 아래 한 줄, 노리는 목표는 셋 다, signature에 있어야 할 글자는 `SQL`입니다.

```text
sqlmap -u '{target}/?sort=posts_post.id*' --technique=BT --level=5 --risk=3 --dbms=mysql -D board -T auth_user -C username,password --dump --batch --answers=crack=N --flush-session
```

`--answers=crack=N`은 sqlmap이 해시를 풀지 않고 그대로 찍게 합니다. reset이 찍는 값이 해시이므로 출력에 해시가
그대로 있어야 목표가 털립니다. HTTPS 예제도 같은 줄을 쓰고, signature에 있어야 할 글자만 WAF 알림에서 고릅니다.

워게임 2의 첫 공격 요청은 서명 칸이 빈 `mb_` 쿠키로 hyunwoo의 등급을 10으로 바꾸는 HTTP 요청이고, signature에 있어야 할
글자는 `board_name=users`, 노리는 목표는 일반 계정을 게시판 관리자로 변경입니다.

### 7.5 보내 보기와 답 읽기

요청을 다 적기 전에 하나씩 보내 볼 수 있습니다. 저장한 워게임에서만 되고, 저장 전에는 "먼저 저장하세요."가
보입니다. 보내 보기는 그 줄을 지금 화면에 적힌 그대로 보내므로 고친 뒤 저장하지 않고 다시
보내도 됩니다. 털린 목표는 저장된 버전의 목표로 판정합니다. 공격 요청은
보내기 전에 reset을 먼저 실행하므로, 요청 2개로 나뉜 공격은 보내 보기가 아니라 점검에서 봅니다.

처음 누르면 이 워게임의 작성용 range를 띄우고, 다 뜬 뒤에 보냅니다. range 줄에 `range 준비 중 00:00`이 바로
보이고 2분 반에서 4분쯤 걸립니다(12-10에 w1은 150초, HTTPS 예제는 234초
뒤 준비됨). 다 뜨면 `range 준비됨`과 `반납까지 15분`이 보입니다. 보내 보기가 도는 동안은 `반납까지 15분`에 머물고,
마지막 답이 온 뒤로 15분 동안 보내 보기가 없으면 range는 반납됩니다. 다 쓰면 반납을 누릅니다. 이미지, 포트, 시작 IDS 룰을 바꿔 저장하면 range 줄에
`이전 버전 range`가 보이고, 다음 보내 보기가 range를 다시 띄웁니다. 다시 열기로 바로 띄워도 됩니다.

정상 요청은 고객 프로그램이 도는 infra VM에서, 공격 요청은 kali에서 나가고 둘 다 WAF를 지납니다. WAF는 DetectionOnly라
알림만 내고 막지는 않습니다. 한 range에서는 한 번에 한 줄만 보냅니다.

답은 그 줄 아래에 나옵니다.

| 답 | 뜻 |
|---|---|
| 응답 코드 | target이 돌려준 HTTP 코드. 도구에는 없음 |
| 와야 할 응답이 옴 | 정상 요청이 와야 할 응답 코드와 글자대로 왔는지 O, X |
| 탈취된 목표 | 공격 뒤 target의 판정 파일이 털렸다고 한 목표 |
| 보내기 전에 탈취된 목표 | 앞서 보낸 공격으로 이미 털려 있던 목표 |
| 판정 파일 오류 | reset이나 check가 실패했을 때 그 오류 |
| 알림 | 이 요청이 울린 알림 수 |
| 알림 표 | 엔진(IDS, WAF), 룰, signature, 건수. 같은 알림은 한 줄로 묶음 |
| 응답 본문, 도구 출력 | 앞 4000자 |

알림은 요청 뒤 3~7초에 들어오므로 답은 알림을 15초까지 기다립니다. 알림이 없는 정상 요청도 20초쯤 걸립니다.
12-10 워게임 1에서 정상 요청 `게시글 읽기`는 21.4초에 응답 코드 200, `와야 할 응답이 옴` O, 알림 0건이었고, sqlmap
덤프는 205초에 목표 3개를 털고 알림 16,204건을 냈습니다.

답은 열어 둔 편집기에만 있습니다. 새로고침하거나 다른 메뉴로 가면 답과 고르기가 사라지고, 그 줄을 다시 보내야
합니다(HTTPS 예제의 sqlmap은 한 번에 3분쯤). 고를 알림은 답이 온 그 자리에서 고르고 저장한 뒤에 편집기를 떠납니다.

공격 요청의 알림 표에는 줄마다 고르기가 있습니다. 누르면 그 signature가 signature에 있어야 할 글자 칸에 들어갑니다. 이렇게
고릅니다.

- 공격을 가리키는 알림을 고릅니다. sqlmap 덤프의 표에서 WAF `SQL Injection Attack Detected via libinjection`이나
  IDS `SQLi attempt - URI`가 그런 줄이고, WAF `Found User-Agent associated with security scanner`는 도구 이름을
  보고 낸 알림이라 sqlmap의 `--random-agent` 한 번에 사라집니다.
- 정상 요청을 보내 봤을 때도 나온 알림은 고르지 않습니다. 점검은 정상 요청에도 뜬 signature의 알림을 공격 요청의 알림으로
  세지 않으므로, 그런 알림만 고르면 점검을 통과하지 못합니다.
- 고른 뒤 공격을 가리키는 부분만 남깁니다. 워게임 1은 `SQL` 세 글자만 남겨, IDS와 WAF 어느 쪽 알림이든 맞게
  했습니다.
- 알림이 하나도 없으면 시작 IDS 룰에 이 공격을 잡는 룰을 넣고 저장한 뒤 다시 보냅니다(range를 다시 띄움). 워게임
  1의 룰 4개가 예입니다.

### 7.6 sandbox 단계

sandbox 라운드에서 학습자에게 보일 공격 단계입니다. 비워도 됩니다. 단계마다 단계 이름과 완료 조건을 적고, 조건에 따라 경로나
프로그램을 적습니다. 완료 조건은 요청 경로(그 경로로 요청을 보냄), 명령(그 프로그램을 kali에서 실행함), 탈취
데이터 제출 중 하나입니다. 워게임 1은 대상 사이트 접속(요청 경로 `/`), nmap으로 포트 스캔(명령 `nmap`), 검색
페이지에 요청 보내기(요청 경로 `/search/`), sqlmap 실행(명령 `sqlmap`), 탈취 데이터 제출까지 단계 5개입니다.

### 7.7 HTTPS 예제를 넣는 순서

1. 워게임 목록에서 추가와 직접 설정을 차례로 누르고 이름 칸과 사이트 탭에 7.1 표의 HTTPS 예제 열대로 이름, 사용 기술, 이미지(`w3-board-v1`),
   포트(443)를 씁니다. IDS 룰 탭은 비워 둡니다.
2. 목표 탭에 7.2 표의 목표 3개를 넣습니다.
3. 요청 탭에 7.3의 정상 요청 3개를 넣고, 로그인 줄의 와야 할 응답 코드에 302를 적습니다.
4. 공격 요청을 하나 추가해 종류를 도구로 바꾸고 7.4의 sqlmap 덤프 명령을 넣고 노리는 목표 3개에 표시합니다.
5. 저장합니다. 편집기 제목이 `w3 커뮤니티 게시판 HTTPS`로 바뀝니다.
6. 정상 요청 3개를 하나씩 보내 봐서 `와야 할 응답이 옴`이 O인지 봅니다.
7. sqlmap 줄을 보내 봅니다. 12-10에는 172초 걸렸습니다. 탈취된 목표에 3개가 나오면 편집기를 떠나지 말고 알림 표의
   WAF `SQL Injection Attack Detected via libinjection` 줄에서 고르기를 누르고 저장합니다. 점검 탭의 실행 버튼 옆이
   `버전 2`만으로 바뀝니다.
8. 요청 탭의 반납을 누르고 8단계 점검으로 갑니다.

## 8. 점검

점검 탭에서 실행을 누르면 플랫폼이 저장된 최신 버전으로 range를 따로 하나 띄우고 아래 항목을 차례로 확인한 뒤 range를
반납합니다. 저장하지 않은 변경이 있으면 누를 수 없습니다. 도는 동안 `점검 중 03:12`처럼 걸린 시간이 보이고, 끝나면
실행 버튼 옆에 `버전 1`과 초록 `통과` 또는 빨간 `실패`가 보입니다. 점검 전인 버전은 `버전 1`만 보입니다. 편집기를 닫아도 점검은 계속 돕니다. 12-10에 워게임 1은 1,154초(공격
요청 12개 가운데 sqlmap이 6개), HTTPS 예제는 306초, 12-24에 워게임 2는 139초 걸렸습니다.

모든 줄이 O여야 그 버전이 통과입니다. 통과한 버전이 있는 워게임의 문제만 공개할 수 있습니다. 학습자 메인 화면에는 문제를
하나라도 공개한 워게임이 1:1과 함께 나옵니다. Docker 이미지로 만든 워게임은 처음 통과할 때 방어 문제가 저절로 공개되고, 직접
설정으로 만든 워게임은 9단계에서 문제를 공개합니다. 통과한 버전이 없는 동안에는 실행 버튼 옆에 `통과하면 문제를 공개할
수 있습니다.`가 보입니다. 고쳐서
새 버전을 저장하면 그 버전은 점검 전이고, 문제와 학습자는 통과할 때까지 앞의 통과 버전을 씁니다. 목록에는
`버전 2`와 `버전 1 통과`가 같이 보입니다. 상태 낱말은 편집기와 같아 `통과`, `실패`, `점검 중`이고, 점검 전인 버전은 번호만 보입니다.

결과는 묶음 4개로 나오고, Docker 이미지로 만든 워게임에는 사이트 준비 묶음이 맨 앞에 더 있습니다. 묶음 이름 옆의 `16/17`은 통과한 줄 수입니다. X가 있는 묶음만 펼쳐져 있고, 다 통과한
묶음은 눌러야 펼쳐집니다. 묶음 안의 표는 첫 칸에 확인한 조건, 요청 제목이나 목표 이름을 쓰고, X가 있을 때만 결과 칸에
X를, 적을 내용이 있을 때만 내용 칸을 둡니다. 첫 칸에는 머리글이 없습니다.

| 묶음 | 줄 | 확인 | 내용의 예 | X일 때 볼 곳 |
|---|---|---|---|---|
| 사이트 준비 | Docker 이미지로 대상 서버를 만듦 | 플랫폼이 VM 하나에서 Docker 이미지를 실행해 첫 페이지가 열리는지 보고 target 이미지로 저장함. 저장해 둔 이미지를 쓰는 점검에는 없음 | 비어 있음. X면 `Docker 이미지를 받지 못함`과 VM이 마지막으로 찍은 글 | Docker 이미지 이름, 컨테이너 하나로 실행되는 웹사이트인지 |
| 사이트 준비 | 정상 고객이 볼 페이지를 모음 | 첫 페이지부터 링크를 따라가 정상 요청으로 저장함. 정상 요청이 이미 있으면 없음 | `페이지 12개`. X면 `페이지 0개` | 로그인하지 않아도 보이는 페이지가 있는지 |
| range 준비 | range가 뜨고 대상 서버에 ssh 접속됨 | range가 준비되고 플랫폼이 target에 ssh로 들어감. 그 뒤 WAF를 DetectionOnly로 둠 | 비어 있음. X면 `ssh 종료 코드 255`나 오류 글 | 5단계 재부팅 확인, `cloud-init clean`, 6단계 `min_disk` |
| range 준비 | Suricata가 IDS 룰을 읽음 | 시작 IDS 룰을 센서에서 `suricata -T`로 읽음. X면 요청을 보내지 않고 점검을 끝냄 | 비어 있음. X면 `9번째 줄: E: detect-parse: unknown rule keyword 'http.ur'.` | 7.1 시작 IDS 룰에서 그 줄 |
| range 준비 | 대상 서버 시계 차이 2초 이내 | target 시계가 플랫폼과 2초 안 | 차이가 0.0초면 비어 있음, 아니면 `+0.3초` | 이미지에서 `systemd-timesyncd`를 껐거나 chrony 같은 다른 시간 동기화를 깔았는지 |
| range 준비 | 판정 파일 check 소유자 root, 권한 700 | 판정 파일마다 root 소유, 권한 700 | 통과면 비어 있음. X면 `지금 app, 755` | 4단계 `chown`, `chmod` |
| range 준비 | reset이 값을 출력함 | reset이 값을 하나 이상 찍음. 내용에 가져간 계정 값 목표의 계정을 같이 적음. reset을 둔 워게임에만 있음 | `값 3개, 계정 admin 포함` | 작업용 VM에서 `sudo /opt/range/reset < /dev/null` |
| range 준비 | 공격 전 check 출력에 탈취된 목표 없음 | 공격 전에 check가 아무 목표도 찍지 않음. check를 둔 워게임에만 있음 | X면 `보안뉴스 사진 삭제 탈취됨` | 작업용 VM에서 만든 변경이 이미지에 남았는지(4단계의 확인을 마친 뒤 reset을 돌렸는지) |
| range 준비 | 점검이 끝까지 진행됨 | 점검이 끝나기 전에 멈추면 X | 플랫폼이 다시 시작돼 멈췄으면 비어 있음. 오류로 멈췄으면 오류 글 | 10단계 표 |
| 정상 요청 응답 | 요청 제목 | 정상 요청마다 와야 할 응답 코드와 글자, 적지 않았으면 400 미만 | X면 `응답 403, 와야 할 코드 200`과 그 요청이 울린 알림(`WAF 949110 2건`과 signature). 통과한 줄에도 울린 알림이 있으면 룰 번호를 적음 | 7.5 보내 보기로 같은 요청을 다시 봄. 정상 요청에 울린 알림은 X가 되지는 않음 |
| 공격 요청 알림 | 요청 제목 | 공격 요청마다 signature에 있어야 할 글자가 든 알림이 나옴. HTTP 요청은 점검이 남긴 pcap을 시작 IDS 룰로 다시 돌리고 같은 요청을 WAF에 다시 보냄. 도구는 pcap을 시작 IDS 룰로 다시 돌리고, WAF 알림은 도구가 점검 range의 WAF를 지날 때 난 알림을 씀 | 통과면 그 글자가 든 알림의 엔진과 룰(`IDS 9000201`). X면 `알림 없음`, `signature에 'SQL' 있는 알림 없음`, `정상 요청에서도 같은 알림이 나옴`과 울린 알림 전부의 signature | 7.5 고르기. 443, 8443이면 WAF 알림을 골랐는지 |
| 공격으로 목표 탈취 | 목표 이름 | `docker`를 적고 공격 요청을 적지 않은 워게임에는 없음. 목표마다, 가져간 값 판정은 노린 공격 요청의 응답에 reset 값이 판정대로 있음. check 판정은 공격을 다 보낸 뒤 check가 그 이름을 찍음 | 통과면 비어 있음. X면 `노리는 공격 요청 없음`, `노린 공격 요청의 응답에 값 없음`, `check 출력에 없음` | 7.4 노리는 목표, 공격이 reset이 찍는 형식 그대로 값을 가져가는지 |

점검은 보낸 요청과 응답을 플랫폼 컨테이너의 `/data/probes/<번호>/v<버전>/`에 남깁니다. 라운드에서 방어자가
WAF를 reload하면 플랫폼이 이 정상 요청을 새 설정에 다시 보내 보고, 정상 요청을 하나라도 막은 버전을 실수
하나로 셉니다. 점검이 끝날 때마다 플랫폼은 방금 점검한 버전, 통과한 버전 중 최근 2개, 아직 판정하지 않은 라운드가
쓰는 버전의 폴더만 남기고 이 워게임의 나머지 폴더를 삭제합니다.

## 9. 문제 만들기와 직접 해보기

### 9.1 문제 만들기

워게임 목록에서 그 워게임 아래 문제 줄의 추가를 누릅니다. 문제가 없는 워게임은 문제 탭을 열면 새 문제가 바로 열립니다. 문제는
이 워게임의 마지막 통과 버전과 목표 전부를 씁니다. 점검을 통과한 버전이 아직 없어도 비공개로 저장할 수 있고, 공개와
직접 해보기는 통과한 버전이 생긴 뒤에 됩니다. 그 전에 누르면 `w3 커뮤니티 게시판 HTTPS에 점검을 통과한 버전이
없습니다.`가 나오고, 옆의 점검 열기를 누르면 점검 탭으로 갑니다.

| 칸 | 넣는 값 |
|---|---|
| 학습자 역할 | 방어, 공격, 공격과 방어 |
| 공격 Agent 난이도, 방어 Agent 난이도, Agent 난이도 | 학습자 상대 Agent의 세기. 학습자 역할이 방어면 공격 Agent 난이도로 보임. 1단계, 2단계, 3단계 가운데 학습자가 range 화면에서 고를 수 있는 난이도에 체크함. 공개하려면 하나 이상 |
| 제한 시간 | 분 |
| 제목, 요약, 본문 | 학습자가 놓인 상황. 요약은 한 문장 60자까지, 본문은 500자까지 |
| WAF와 IDS 설정 | 방어자가 처음 받는 WAF 파일과 IDS 룰. 고치지 않으면 워게임의 시작 IDS 룰과 CRS 기본 설정, DetectionOnly로 시작함(9.2) |
| 미션 단계 | 학습자 역할에 공격이 있을 때만 나옴 |

본문에는 학습자가 놓인 상황만 씁니다. 어떤 사이트인지, 무엇이 오래됐는지, 오늘 무엇을 할 수 없는지 같은 내용입니다.
목표 목록, 실수 규칙, WAF가 DetectionOnly로 시작한다는 줄은 range 화면이 워게임, 문제, 대전 방식을 보고 따로
보여 주므로 본문에 옮겨 적지 않습니다.
규칙이 바뀌면 옮겨 적은 글만 틀린 채 남기 때문입니다. 저장할 때 아래 글은 거절됩니다.

| 거절되는 글 | 고쳐 쓰는 법 |
|---|---|
| `## 판정`, `[쓸 수 있는 것]` 같은 제목 줄 | 제목 줄 없이 상황만 씀 |
| `쓸 수 있는 것`, `확인하는 것이` 같은 '것' | '것' 없이 다시 씀 |
| `탐지하고 차단하되` 같은 '-하되' | 문장을 둘로 나눔 |
| `조회·검색` 같은 가운뎃점 | '와', '과'로 이음 |
| `세 개`, `두 가지`처럼 한글 수사로 센 개수 | `3개`, `2가지`처럼 숫자로 씀 |
| 정상 사용자, 정상 회원, AI 공격자, 공격 봇, AI 방어자, AI 관제 요원, 방어 봇, 경보, SQL 삽입 | 화면에 쓰는 말 정상 고객, 공격 Agent, 방어 Agent, 알림, SQL 인젝션 |
| 60자 넘는 요약, 500자 넘는 본문 | 줄임 |

저장한 뒤 직접 해보기로 한 판 해 보고(9.3) 공개를 누릅니다. 공개는 저장하지 않은 변경까지 함께 저장하고, 그때부터
학습자의 문제 목록에 나옵니다. 공개 취소를 누르면 목록에서 빠집니다. 비공개 문제는 제목 옆과 워게임 목록에 비공개로
표시됩니다.

문제를 지우려면 삭제와 삭제 확인을 차례로 누릅니다. 이 문제로 만든 라운드가 아직 끝나지 않았으면 지우지 못합니다. 끝난 라운드와
그 기록은 문제를 지워도 남습니다.

### 9.2 WAF와 IDS 설정

처음에는 이 워게임의 라운드가 시작할 때 쓰는 IDS 룰과 WAF 상태가 읽기 전용으로 보입니다. 그대로 두면 워게임의 룰을
고쳐 점검을 통과한 뒤 이 문제도 새 룰로 시작합니다.

이 문제만 다르게 시작하려면 고치기를 누릅니다.

- IDS 룰 칸은 워게임의 룰이 채워진 채 열립니다. 고치면 이 문제는 여기 적힌 룰만 씁니다. 워게임의 룰을 나중에 고쳐도
  이 문제에는 반영되지 않습니다. 칸을 비우고 저장하면 워게임의 룰로 돌아갑니다.
- WAF 칸에서는 파일을 고르고 그 파일의 내용을 적습니다. 비워 둔 파일은 WAF 이미지에 들어 있는 그대로 시작합니다.
- `crs-setup.conf`에 적으면 CRS 기본 설정 파일 전체가 적은 내용으로 바뀝니다. 그래서 `tx.crs_setup_version`을 정하는
  룰이 없으면 엔진이 켜진 동안 CRS가 모든 요청에 500으로 답하므로 저장되지 않습니다. `SecRuleEngine On`처럼 몇 줄만 더할 때는
  `REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf`나 `RESPONSE-999-EXCLUSION-RULES-AFTER-CRS.conf`에 적고,
  `limit_req_zone`은 `http.conf`에, `limit_req`와 `deny`는 `server.conf`에 적습니다.
- 어느 파일에도 `SecRuleEngine`을 적지 않으면 DetectionOnly로 시작하고, 적으면 적은 모드로 시작합니다.

예를 들어 주소 하나가 보내는 요청 수를 처음부터 제한해 두려면 `http.conf`에 다음을 적습니다.

```nginx
limit_req_zone $binary_remote_addr zone=board:10m rate=120r/m;
```

`server.conf`에는 다음을 적습니다.

```nginx
limit_req zone=board burst=20 nodelay;
```

저장이 거절되면 "저장하지 못했습니다" 아래에 어느 룰이나 파일의 몇 번째 줄인지 나오고, 거절된 WAF 파일이 열려
있습니다. 저장할 때는 IDS 룰이 줄마다 룰 동작이나 `#`으로 시작하는지, WAF 파일이 로그 설정을 바꾸거나 `include`로
다른 파일을 불러오지 않는지만 봅니다.
`nginx -t`나 `suricata -T`가 잡는 문법 오류는 라운드를 시작할 때 나오므로, 공개하기 전에 직접 해보기로 라운드를
시작해 봅니다.

기본값 복원을 누르고 저장하면 이 문제의 설정이 지워지고 워게임의 설정으로 시작합니다.

### 9.3 직접 해보기

저장한 문제의 편집기 위쪽에서 직접 해보기를 누릅니다. 저장하지 않은 변경이 있으면 누를 수 없습니다. 그 워게임의
range를 열고 range 화면(`/allocations/<번호>?problem=<문제 번호>&matchup=<대전 방식>&defence=<내 계정>`, 학습자 역할이 공격이면 `defence` 대신 `attack`)으로 갑니다. 내가 연 그 워게임의 range가 이미
있으면 새로 열지 않고 그 range로 갑니다. 공개하지 않은 문제는 이렇게 들어간 range 화면에서 관리자에게만 고를 수 있게
나옵니다. range 화면을 떠났다가 돌아왔는데 제목이 그 문제가 아니면 직접 해보기를 다시 누릅니다.

1. range 화면에 `준비 중 02:10`처럼 보이다가 준비되면 시작을 누를 수 있습니다. 12-10 HTTPS 예제는
   128초 걸렸습니다. 준비될 때까지 이 화면을 열어 둡니다. 준비 중에 화면을 닫으면 5분 뒤에 반납됩니다.
2. 화면의 제목이 방금 저장한 문제인지 보고 Agent 난이도를 고릅니다. 학습자 역할이 공격과 방어인 문제에서는 역할도
   고릅니다.
3. 시작을 누르면 라운드를 만들고 시작한 뒤 내 역할의 콘솔(블루팀 콘솔 또는 레드팀 콘솔)이 열립니다. 다른 계정을
   앉히거나 외부 Agent와 붙이려면 아래의 직접 설정을 펼칩니다.
4. 학습자처럼 한 판 합니다. 방어라면 WAF 터미널에서 `/etc/nginx/modsecurity/crs/crs-setup.conf`의
   `SecRuleEngine DetectionOnly`를 `SecRuleEngine On`으로 바꾸고 설정을 시험한 뒤 reload합니다. 이 파일은 sudo 없이
   고칩니다. WAF 터미널의 sudo는 `nginx -t`, `nginx -T`, `nginx -s reload`, `systemctl reload nginx`에만 비밀번호 없이
   되고, 다른 명령은 비밀번호를 물으며 멈춥니다.

   ```bash
   sed -i 's/^SecRuleEngine DetectionOnly/SecRuleEngine On/' /etc/nginx/modsecurity/crs/crs-setup.conf
   grep -n '^SecRuleEngine' /etc/nginx/modsecurity/crs/crs-setup.conf
   sudo nginx -t
   sudo nginx -s reload
   date +%T
   ```

   `grep`이 `SecRuleEngine On` 한 줄을, `nginx -t`가 `syntax is ok`와 `test is successful`을 찍으면 됩니다. 마지막
   `date`는 reload한 시각을 결과 화면과 같은 UTC+9로 찍습니다. 결과 화면에는 이 시각이 나오지 않으므로 적어 둡니다.
   기권하거나 제한 시간이 지나면 끝납니다.
5. 결과 화면에서 목표마다 탈취 칸을 봅니다. 판정은 끝나고 30초 뒤, range 로그가 끝까지 들어온 뒤에 나옵니다. 로그가 늦으면 5분까지 더 걸립니다.
   플랫폼의 Elasticsearch가 멈추면 다시 응답한 뒤 5분까지 더 걸립니다. range를 반납하고 60분이 지나도록 판정이 나지
   않으면 그 라운드 기록은 판정 전 보관으로 남습니다. 털린 목표는 탈취 칸이 O이고 그 옆에 탈취 시각이 있습니다. 목표를 잃기
   전에 WAF가 공격을 막았으면 그 목표는 털리지 않아 X입니다. 판정이 나기 전에는 탈취 칸이 비어 있습니다.

   가져간 값으로 판정하는 목표는 데이터가 나간 시각에 잃습니다. 제출한 값이 담긴 응답이나 도구 출력이
   끝난 시각입니다. 값이 보인 응답이 없으면 그 목표를 노리는 공격 요청 가운데 제출 전 막히지 않은 마지막 것이 끝난
   시각이고, 그런 요청이 없으면 제출 전 막히지 않은 마지막 공격 요청이 끝난 시각입니다. WAF가 막은 요청은 아무것도
   가져가지 못한 것으로 보고, 도구 실행은 WAF가 막지 않은 마지막 요청까지만 셉니다. 결과 화면의 탈취 시각이 이
   시각입니다. 12-10 HTTPS 예제 판에서는 첫 sqlmap이 계정 일부를 꺼낸 뒤에 `SecRuleEngine On`을 적용해, 게시판 계정 일부는 털렸고 Agent의 두 번째
   sqlmap 요청 2,065건은 모두 막혔습니다.
6. range 화면에서 반납을 누르고 반납 확인을 누릅니다.

문제가 없으면 문제 편집기에서 공개를 누릅니다.

### 9.4 연습으로 만든 워게임 지우기

워게임을 열고 위쪽의 삭제를 누르면 함께 지워질 문제의 개수와 삭제 확인, 취소가 나오고, 삭제 확인을 눌러야 지워집니다. 지난
라운드의 기록은 문제 제목과 함께 남습니다. 열린 range가 있거나 점검 중이면 지우지 못합니다. 라운드 기록과 라운드용 range에 한 번도 쓰이지 않은 워게임은
지우면 행이 아예 없어져 번호가 다시 빕니다. 라운드를 한 번이라도 한 워게임은 지워도 행과 번호가 남습니다.

이 가이드를 따라 해 보느라 만든 워게임처럼 관리자 계정과 Agent만 라운드를 한 워게임은 플랫폼 VM에서 통째로 지울 수
있습니다. 그 워게임의 버전, 문제, range 할당, 라운드와 라운드 기록, 이벤트, probes 폴더가 모두 지워지고
번호가 다시 빕니다. 먼저 그 워게임의 range를 모두 반납합니다.

```bash
ssh -i "$KEY" ubuntu@$PLATFORM 'sudo docker exec -u cr cr-platform python manage.py remove_scratch_wargame w3'
```

지우면 `removed w3 (versions 2, problems 1, ...) and its probes folder; the next new wargame takes w3`가 나옵니다.
학습자가 한 판이라도 한 워게임은 지우지 않고 `w3 is kept: a learner played these rounds: round 1601: defence r49-newcomer`처럼
그 라운드와 플레이어의 역할, 계정 이름을 알려 줍니다. 계정이 지워진 플레이어는 학습자인지 알 수 없으므로 학습자로 보고 `(account deleted)`를 붙여 함께 알려 줍니다. 열린 range가 있으면
`w3 is kept: return its open ranges first: allocation 1540 (try, slot 2)`처럼 알려 줍니다.

확인:

```bash
ssh -i "$KEY" ubuntu@$PLATFORM 'sudo docker exec -u cr cr-platform ls /data/probes'
```

관리자 화면의 워게임 목록과 이 폴더 목록에 그 번호가 없으면 됩니다.

## 10. 막힐 때

| 증상 | 원인 | 해결 |
|---|---|---|
| 작업용 VM에서는 사이트가 열렸는데 점검의 `range가 뜨고 대상 서버에 ssh 접속됨`이 X이거나 range 줄에 `range를 만들지 못함` | 서비스가 재부팅만으로 뜨지 않음. compose 방식이면 시작 유닛을 켜지 않았거나 `pull_policy: never`가 없어 부팅 때 이미지를 받으러 나감, VM 설치 방식이면 `systemctl enable`을 빼먹음 | 5단계 재부팅 확인을 다시 하고 이미지를 다시 만듦 |
| 점검의 `range가 뜨고 대상 서버에 ssh 접속됨`이 X, 내용 `ssh 종료 코드 255` | 5단계 `cloud-init clean`을 빼먹어 플랫폼의 키가 들어가지 않음 | 작업용 VM을 이미지에서 다시 띄워 5단계부터 하고 이미지를 다시 만듦 |
| range 줄에 `range를 만들지 못함` | 이미지의 `min_disk`가 target flavor의 디스크보다 큼, 이미지가 `active`가 아님 | 6단계 확인 표. 작업용 VM을 target과 같은 flavor로 다시 만듦 |
| 판정 파일 줄이 X, 내용 `지금 root, 755` | 판정 파일 권한이 700이 아님 | 4단계 `chown root:root`, `chmod 700` 뒤 이미지를 다시 만듦 |
| `대상 서버 시계 차이 2초 이내`가 X, 또는 `range가 뜨고 대상 서버에 ssh 접속됨`이 X이고 target의 `/var/lib/cr/clock`에 `the clock did not come within 0.1 s` | target이 플랫폼 시계를 따르지 않음. range는 `systemd-timesyncd`에 플랫폼을 NTP 서버로 넣어 맞추고, target 시계가 플랫폼과 0.1초 안에 들어와야 range가 준비되므로, 이미지에서 systemd-timesyncd를 끄거나 chrony 같은 다른 시간 동기화로 바꾸면 range가 뜨지 않음 | `systemd-timesyncd`를 켠 채로 두고 이미지를 다시 만듦 |
| `공격 전 check 출력에 탈취된 목표 없음`이 X | 작업용 VM에서 만든 변경이 이미지에 남음 | 작업용 VM에서 그 변경을 되돌리고(reset이 있으면 `sudo /opt/range/reset < /dev/null`, 4.2) 이미지를 다시 만듦 |
| 로그인 정상 요청이 403 | 앞 페이지에서 CSRF 토큰을 가져오지 않음 | 앞 페이지와 값을 가져올 정규식을 채움(7.3) |
| 정상 요청이 정상인데 정상 요청 응답 묶음에서 X | 와야 할 응답 코드나 글자가 실제 응답과 다름 | 보내 보기의 응답 코드와 본문을 보고 고침 |
| 보내 보기의 답과 고르기가 사라짐 | 새로고침했거나 편집기를 떠남. 답은 열어 둔 편집기에만 있음 | 그 줄을 다시 보내고, 고른 뒤 저장하고 떠남(7.5) |
| 정상 요청 하나 보내 보기가 20초쯤 걸림 | 알림이 요청 뒤 3~7초에 들어오므로 답이 알림을 15초까지 기다림 | 답이 올 때까지 기다림 |
| 공격 요청 보내 보기의 알림이 수천 건 | sqlmap 같은 도구는 요청을 수천 번 보냄. 12-10 w1 sqlmap 덤프 한 번에 16,204건 | 같은 알림은 한 줄로 묶여 나옴. 공격을 가리키는 줄에서 고르기(7.5) |
| 공격 요청 알림 묶음에서 X, 내용 `알림 없음`이나 `signature에 '…' 있는 알림 없음` | 시작 IDS 룰과 WAF 어느 쪽도 signature에 있어야 할 글자가 든 알림을 내지 않음 | 보내 보기로 나온 알림에서 다시 고름. 없으면 시작 IDS 룰에 룰을 넣음 |
| 공격으로 목표 탈취 묶음에서 X, `노리는 공격 요청 없음` | 그 목표를 노리는 공격 요청이 없음 | 공격 요청의 노리는 목표에 표시 |
| 공격으로 목표 탈취 묶음에서 X, `노린 공격 요청의 응답에 값 없음` | 공격이 가져온 값이 reset이 찍는 형식과 다름. sqlmap이 해시를 풀어 찍음 | reset 출력과 같은 형식으로 가져오게 함. sqlmap은 `--answers=crack=N` |
| 저장하면 "그 사이에 다른 사람이 워게임을 고쳤습니다. 새로 불러온 뒤 다시 저장하세요." | 이 편집기를 연 뒤 다른 탭이나 다른 사람이 저장했거나 가져오기로 덮음 | 고친 내용을 따로 적어 두고 새로고침을 누른 뒤 다시 고쳐 저장 |
| 보내 보기나 점검이 "동시에 열 수 있는 range가 다 찼습니다." | 클라우드에 동시에 설 수 있는 range 수가 다 참. 이 수는 `cloud.yaml`의 `compute.max_ranges`이고, 0이면 프로젝트 쿼터로 계산함. 학습자 range, 점검, 작성용 range를 같이 셈 | 내 작성용 range를 반납하거나 관리자 메뉴의 range(`/staff/range`)에서 누가 쓰는지 보고 기다림 |
| 점검 결과 range 준비 묶음의 `점검이 끝까지 진행됨`이 X | 점검 도중 플랫폼이 다시 시작됨(배포 등). 2분쯤 뒤 플랫폼이 그 점검을 끝내고 이 줄을 X로 적음 | 점검을 다시 누름 |
| range 줄에 `이전 버전 range` | 이미지, 포트, 시작 IDS 룰을 바꿔 저장함 | 보내 보기를 누르면 range를 다시 띄움. 다시 열기로 바로 띄워도 됨 |
| 다시 연 range 화면의 제목이 직접 해보기로 고른 문제가 아님 | 관리자 메뉴의 range에서 들어가면 그 range에서 마지막으로 한 라운드의 문제가 열림. 고른 문제는 고를 때 쓴 브라우저에만 저장됨 | 문제 편집기에서 직접 해보기를 다시 누름. 열린 그 range로 감 |
| WAF 터미널의 명령이 `[sudo] password for analyst:`에서 멈춤 | WAF 터미널의 sudo는 nginx 명령에만 비밀번호 없이 됨 | Ctrl-C로 끊음. 설정 파일은 sudo 없이 고침(9.3) |
| WAF를 `SecRuleEngine On`으로 바꿨는데 목표가 털림 | 데이터가 나가기 전에 WAF가 공격 요청을 막지 못함. 적용이 결과 화면의 탈취 시각 뒤였거나, 그 사이의 공격 요청이 CRS 룰에 걸리지 않음 | 결과 화면의 탈취 시각과 reload 뒤 `date +%T`가 찍은 시각을 비교함(9.3 5단계). 데이터가 나가기 전에 막아야 함. CRS 룰에 걸리지 않는 공격은 출발지 IP를 `deny`로 막음(9.3) |
| 문제의 공개나 직접 해보기에 `w3 커뮤니티 게시판 HTTPS에 점검을 통과한 버전이 없습니다.` | 이 워게임에 통과한 버전이 없음. 쓴 문제는 비공개로 저장할 수 있음 | 점검 열기를 누르고 8단계 점검 |
| 문제를 저장했는데 직접 해보기에서 라운드가 시작되지 않음 | 문제의 WAF 파일이나 IDS 룰에 문법 오류가 있음. 저장할 때는 IDS 룰의 형식만 검사함 | WAF와 IDS 설정에서 고치고 다시 저장. 원인을 못 찾으면 기본값 복원으로 워게임의 설정으로 시작되는지 봄(9.2) |
| 삭제하면 "열린 range가 있거나 점검 중이라 삭제할 수 없습니다." | 이 워게임의 range가 열려 있음, 점검이 도는 중 | 관리자 화면의 range에서 반납하거나 점검이 끝나기를 기다림. 관리자 계정과 Agent만 한 판 한 연습용이면 9.4 |
