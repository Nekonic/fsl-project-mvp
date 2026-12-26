# 워게임 만들기 가이드

사이트 하나를 OpenStack 이미지로 만들고, 그 이미지로 DBA에 문제를 공개하는 순서입니다. DBA(Defend & Breach Arena)는 이 저장소의
훈련장입니다. 학습자가 문제를 열면 DBA가 VM 4대(kali, waf, infra, target)를 띄우는데, 이 4대를 range라고 부릅니다. 만든 이미지는
공격받는 사이트인 target이 됩니다.

먼저 [시작하기 전에](#시작하기-전에)의 조건을
확인하고, [연습](#연습-쇼핑몰-문제-만들기)을 순서대로 따라 합니다. 연습에 필요한 파일은 전부 이 문서에 있습니다. 그다음
[내 사이트로 바꾸기](#내-사이트로-바꾸기)에서 연습 파일을 자기 사이트에 맞게 고칩니다.

## 시작하기 전에

### OpenStack

Kolla-Ansible로 설치한 OpenStack 2025.1 이상에 다음 서비스가 있어야 합니다.

| 서비스 | 용도 |
|---|---|
| Keystone | 로그인 |
| Glance | 베이스 이미지와 만든 이미지를 보관함 |
| Nova, Placement | 이미지를 만드는 VM과 range의 VM을 띄움 |
| Neutron | VM의 네트워크, 보안 그룹, floating IP |
| Heat | range 하나를 VM 4대와 네트워크로 한 번에 만들고 지움 |

프로젝트에는 다음이 있어야 합니다.

| 항목 | 조건 |
|---|---|
| 베이스 이미지 | Glance에 `ubuntu-24.04`가 `active` |
| flavor | `dba.small`(1 vCPU, RAM 2 GB, 디스크 30 GB) |
| 네트워크 | 인터넷으로 나가는 네트워크. 이미지를 만드는 VM이 여기서 패키지를 받음 |
| 보안 그룹 | `cr-bake`. 개발 VM이 있는 서브넷에서 22번 포트로 들어오는 접속을 허용함 |
| 남은 quota | 이미지를 만들 때 VM 1대, 점검할 때 VM 4대(모두 `dba.small`이면 4 vCPU, RAM 8 GB) |

### DBA와 개발 VM

- DBA가 설치되어 있고 관리자 계정으로 로그인됩니다. 설치 순서는 [README](../README.md#설치)에 있습니다.
- 개발 VM이 있습니다. 개발 VM은 DBA와 같은 OpenStack 프로젝트에 띄운 Ubuntu VM이고, 이미지를 만드는 명령을 여기서 실행합니다. DBA를
  설치할 때 README의 설치 5번에서 만든 VM을 그대로 씁니다. 지웠으면 5번을 다시 합니다.
- 개발 VM의 홈 폴더에 이 저장소(`~/fsl-project-mvp`)와 `uv`가 있습니다.
- 개발 VM에 파일 3개가 있습니다. `~/fsl-project-mvp/deploy/openstack/cloud.yaml`, `~/.config/openstack/clouds.yaml`,
  `~/.ssh/fsl_claude`입니다. README의 설치 5번이 이 파일들을 복사합니다.

### 확인

개발 VM에서 실행합니다.

```bash
cd ~/fsl-project-mvp
export OS_CLOUD=fsl-range
ls deploy/openstack/cloud.yaml ~/.config/openstack/clouds.yaml ~/.ssh/fsl_claude
uv run openstack catalog list -f value -c Name
uv run openstack image show ubuntu-24.04 -f value -c status
uv run openstack flavor show dba.small -f value -c name
uv run openstack security group show cr-bake -f value -c name
uv run openstack limits show --absolute -f value | grep -i -E 'instances|cores|ram'
```

| 명령 | 나와야 하는 결과 |
|---|---|
| `ls` | 파일 3개의 이름. `No such file`이 나오면 README의 설치 5번을 다시 함 |
| `catalog list` | `keystone`, `glance`, `nova`, `placement`, `neutron`, `heat`가 모두 있음 |
| `image show` | `active` |
| `flavor show` | `dba.small` |
| `security group show` | `cr-bake`. `No SecurityGroup found`가 나오면 [1.4](#14-binbake)의 명령으로 만듦 |
| `limits show` | `instances`에서 `instances_used`를 뺀 값이 4 이상, `total_cores`에서 `total_cores_used`를 뺀 값이 4 이상, `total_ram`에서 `total_ram_used`를 뺀 값이 8192 이상 |

서비스, 베이스 이미지, flavor가 없으면 OpenStack 관리자에게 README의 [요구 사항](../README.md#요구-사항)과 설치 1번대로 준비해 달라고
합니다.

## 연습: 쇼핑몰 문제 만들기

상품 목록만 있는 작은 쇼핑몰로 문제를 만듭니다. 주소의 `sort` 값이 SQL에 그대로 들어가므로, 공격자는 SQL 인젝션으로 회원의
비밀번호 해시를 빼낼 수 있습니다. 순서를 익히려고 만든 사이트이므로 공개한 채로 두지 말고 연습이 끝나면 지웁니다.

1번부터 5번까지는 개발 VM에서, 6번부터는 브라우저에서 합니다. 다 만들면 폴더는 다음과 같습니다.

```text
~/my-shop/
├── site/
│   └── index.php    쇼핑몰 화면
├── site.sql         쇼핑몰의 DB
├── install.sh       위의 2개를 서버에 설치하는 명령
└── image.yaml       어떤 데이터를 빼내면 탈취인지 알려 주는 설정
```

1. 폴더를 만들고 쇼핑몰 화면인 `~/my-shop/site/index.php`를 씁니다.

   ```bash
   mkdir -p ~/my-shop/site
   nano ~/my-shop/site/index.php
   ```

   열린 편집기에 다음 내용을 붙여 넣고 Ctrl+O, Enter, Ctrl+X로 저장합니다. 2번부터 4번까지의 파일도 같은 방법으로 씁니다.

   ```php
   <?php
   $db = new mysqli("localhost", "shop", "shop", "shop");
   $rows = $db->query("SELECT id, name, price FROM items ORDER BY " . ($_GET["sort"] ?? "id"));
   echo "<h1>Shop</h1><a href='/?sort=price'>price</a> <a href='/?sort=name'>name</a><ul>";
   foreach ($rows as $row) echo "<li>" . htmlspecialchars($row["name"]) . " " . $row["price"] . "</li>";
   echo "</ul>";
   ```

2. DB를 만드는 `~/my-shop/site.sql`을 씁니다. DB 이름은 `shop`이고, 상품은 `items` 테이블에, 회원은 `users` 테이블에 있습니다. `password`
   열의 값이 비밀번호 해시입니다.

   ```sql
   CREATE DATABASE shop;
   USE shop;
   CREATE USER shop@localhost IDENTIFIED BY 'shop';
   GRANT SELECT ON shop.* TO shop@localhost;
   CREATE TABLE items (id INT PRIMARY KEY, name VARCHAR(50), price INT);
   INSERT INTO items VALUES (1,'keyboard',30000),(2,'mouse',15000),(3,'monitor',210000);
   CREATE TABLE users (id INT PRIMARY KEY, username VARCHAR(50), password VARCHAR(100));
   INSERT INTO users VALUES (1,'admin','1d0d03fdc61ecd5ba23472ce93a386e321f074788cb00fb9c7e3ed0f6048a4e3');
   INSERT INTO users VALUES (2,'user1','307074c83f487a7155039c08f00717e613546f8f0b49a4b1fb03e08dafc0db7f');
   INSERT INTO users VALUES (3,'user2','800befb1d39b090270e00dc150fd08e7f02d4f6c84cd844493bdee60190c4bf3');
   ```

3. 설치 명령인 `~/my-shop/install.sh`를 씁니다. 개발 VM에서 직접 실행하지 않습니다. 5번의 명령이 이미지를 만들 VM을 따로 띄우고, `my-shop`
   폴더를 올린 뒤 폴더 안에서 `install.sh`를 root로 한 번 실행합니다.

   ```bash
   #!/bin/sh
   set -eu
   apt-get install -y apache2 php php-mysql mariadb-server
   rm /var/www/html/index.html
   cp -r site/. /var/www/html/
   mariadb < site.sql
   ```

   웹 서버와 DB를 설치하고, Apache의 기본 화면을 지우고, 1번의 화면을 웹 폴더에 복사하고, 2번의 SQL로 DB를 만듭니다.

4. 탈취로 볼 데이터를 정하는 `~/my-shop/image.yaml`을 씁니다. 이 문제에서 공격자가 노리는 데이터는 회원의 비밀번호 해시입니다.

   ```yaml
   values: mariadb -N shop -e "SELECT username, password FROM users"
   ```

   `values:` 뒤는 쇼핑몰이 설치된 VM에서 실행할 명령입니다. DBA는 라운드를 시작할 때마다 이 명령을 root로 실행합니다. 명령은 다음 3줄을
   출력합니다.

   ```text
   admin   1d0d03fdc61ecd5ba23472ce93a386e321f074788cb00fb9c7e3ed0f6048a4e3
   user1   307074c83f487a7155039c08f00717e613546f8f0b49a4b1fb03e08dafc0db7f
   user2   800befb1d39b090270e00dc150fd08e7f02d4f6c84cd844493bdee60190c4bf3
   ```

   DBA는 이 출력을 정답으로 씁니다. 공격자가 빼낸 데이터에 이름과 해시가 1쌍이라도 있으면 결과에 탈취 O가 나옵니다. 명령에 나오는 이름은 앞에서 만든
   이름입니다.

   | 명령의 부분 | 뜻 |
   |---|---|
   | `mariadb` | 3번에서 설치한 DB의 접속 명령 |
   | `-N` | 출력에서 열 이름 줄을 뺌 |
   | `shop` | 2번에서 만든 DB 이름 |
   | `users` | 2번에서 만든 회원 테이블 |
   | `username, password` | 첫 열은 값의 이름, 둘째 열은 정답 값 |

5. 이미지를 만듭니다. 저장소 폴더에서 실행하고, 끝에는 1번에서 만든 폴더를 적습니다. 9분 걸렸습니다(2026-12-26).

   ```bash
   cd ~/fsl-project-mvp
   uv run bin/bake ~/my-shop
   ```

   끝날 때 나오는 글에서 다음 줄을 확인합니다. `3 values`는 4번 명령이 출력한 줄 수이고, `my-shop-20261226-191959`가 이미지 이름입니다.

   ```text
   reset prints 3 values in 1 s
   all 9 checks passed
   image my-shop-20261226-191959, id f8295600-…: pick it as the wargame's image on the staff screen
   ```

   중간에 멈추면 마지막 줄에 이유가 나옵니다. 해결 방법은 [막힐 때](#5-막힐-때)에 있습니다.

6. 브라우저에서 DBA를 열고 관리자로 로그인합니다. 상단 메뉴의 관리자를 누르고, 워게임 목록 위의 추가를 누릅니다. 이름에 `쇼핑몰`을 적고,
   이미지에서 5번에 나온 이름을 고르고, 만들기를 누릅니다.
7. DBA가 이 이미지로 range를 띄워 점검합니다. 통과하면 문제가 공개되고 그 문제가 열립니다. 통과하지 못하면 만들기 아래에 이유가 나오고, 해결
   방법은 [막힐 때](#5-막힐-때)에 있습니다.
8. 문제 화면에서 직접 해보기를 누릅니다. range가 준비되면 Agent와 공격을 고르고 시작을 누릅니다.
9. 왼쪽 메뉴의 Kali에서 다음 명령을 실행합니다. `<사이트 주소>`에는 왼쪽 메뉴의 사이트를 눌렀을 때 주소창에 나오는 이름을 적습니다.

   ```bash
   sqlmap -u 'https://<사이트 주소>/?sort=id' -p sort --batch --answers=crack=N -D shop -T users --dump
   ```

10. sqlmap이 출력한 `users` 표를 머리글까지 복사합니다. 왼쪽 메뉴의 탈취 데이터에 붙여 넣고 제출을 누릅니다.
11. 기권을 눌러 라운드를 끝냅니다. 30초쯤 뒤 결과에 탈취 O가 나오면 다 된 것입니다. 방어 Agent가 먼저 막아서 해시를 빼내지 못했으면 다시하기를
    눌러 한 번 더 합니다.
12. 연습이 끝나면 range 화면에서 반납을 누릅니다. 그다음 관리자의 워게임 목록에서 쇼핑몰을 열고 삭제를 누릅니다.

## 내 사이트로 바꾸기

연습 폴더를 복사해서 다음 파일을 고칩니다. 이미지를 만들고 문제를 공개하는 순서는 연습과 같습니다.

| 파일 | 고칠 내용 |
|---|---|
| `site/`, `site.sql` | 자기 사이트의 파일과 DB 덤프로 바꿈 |
| `install.sh` | 자기 사이트의 설치 명령으로 바꿈 |
| `image.yaml` | 자기 사이트의 DB, 테이블, 열 이름으로 바꿈 |

`image.yaml`에 적을 수 있는 설정을 모두 쓰면 다음과 같습니다. `values`만 꼭 적습니다. 나머지는 여기 적힌 값과 같으면 지워도 됩니다.

```yaml
base: ubuntu-24.04
user: ubuntu
port: 80
flavor: dba.small
values: mariadb -N shop -e "SELECT username, password FROM users"
```

포트가 80이 아니면 연습 6번에서 만들기 대신 직접 설정을 누르고 사이트 탭에 포트를 적습니다.

도커로 도는 사이트도 됩니다. `install.sh` 대신 `compose.yaml`을 두고, `values` 명령 앞에 `docker compose exec -T <서비스>`를 붙입니다. 다음은 DB
서비스 이름이 `db`인 게시판의 `image.yaml`입니다.

```yaml
values: docker compose exec -T db mysql -N -uboard -pboard board -e "SELECT username, password FROM auth_user"
```

`bin/bake`를 쓰지 않고 만든 이미지 파일은 `openstack image create`로 Glance에 올리고 연습의 6번부터 합니다. 이미지 안에 정답을 출력하는
`/opt/range/reset`이 있어야 합니다. 나머지 조건은 [range 안의 target VM](#range-안의-target-vm)에 있습니다.

## 자세한 설명

여기부터는 단계마다 더 정할 수 있는 내용과 막힐 때 볼 내용입니다. 예제는 워게임 1(커뮤니티 게시판)과 워게임 2(동아리
웹사이트)이고, 폴더는 `wargames/w1/image/`와 `wargames/w2/image/`입니다.

| 단계 | 작업 | 화면이나 VM |
|---|---|---|
| 1 | 이미지 만들기 | 프로젝트 안의 VM(개발 VM) |
| 2 | 워게임 만들기와 보내 보기 | 관리자 화면의 워게임 |
| 3 | 점검 | 관리자 화면에서 연 워게임의 점검 탭 |
| 4 | 문제 만들기, 직접 해보기, 연습한 워게임 지우기 | 관리자 화면에서 연 워게임의 문제 탭, 플랫폼 VM |
| 5 | 막힐 때 | |

## range 안의 target VM

학습자가 문제를 열면 플랫폼이 VM 4대(kali, waf, infra, target)로 된 range를 줍니다. 만든 이미지는 그 안의 target VM으로 뜹니다.
이미지를 만들 때 아래를 맞춥니다.

| 항목 | range 안에서 |
|---|---|
| 인터넷 | 없음. 부팅 때 인터넷에서 패키지나 컨테이너 이미지를 받아 오는 서비스는 뜨지 않음 |
| 서비스 주소 | 10.30.128.59. WAF가 이 주소와 워게임 포트로 요청을 넘김 |
| 포트 | 80, 443, 3000, 5000, 8000, 8080, 8443 중 하나. 기본 80. 443, 8443이면 WAF가 HTTPS로 붙고 인증서는 확인하지 않음 |
| 준비 완료 | 부팅 뒤 600초 안에 그 주소와 포트가 2초 연달아 TCP 연결을 받으면 준비 완료. 검사는 cloud-init의 마지막 단계(`cloud-final.service`)에서 함. 서비스를 띄우는 유닛을 `Before=cloud-final.service`로 두면 그 유닛이 끝난 뒤에 검사함 |
| `/etc/slot.env` | cloud-init이 씀. `WARGAME`, `SITE_ADDRESS`, `SITE_PORT`, `SITE_NAME`(사이트 이름 `w<번호>.<사이트 도메인>`) |
| 관리 접속 | 플랫폼이 관리망으로 ssh 접속. 계정과 키는 cloud-init이 만듦 |
| 판정 파일 | 플랫폼이 `/opt/range/reset`, `/opt/range/check`를 root로, 입력 없이(`ssh -n`), 120초 안에 실행 |
| 디스크 | 이미지의 `min_disk`가 target flavor의 디스크보다 크면 range가 뜨지 않음. `bin/bake`는 target flavor로 이미지를 만듦 |

## 1. 이미지 만들기

### 1.1 폴더

폴더는 저장소 밖에 두어도 됩니다. 폴더 이름이 이미지 이름의 앞부분이 됩니다. 이름이 `image`인 폴더는 바로 위 폴더의
이름을 씁니다(`wargames/w1/image`는 `w1`).

| 파일 | 내용 |
|---|---|
| `install.sh` | VM에 바로 설치하는 사이트의 설치 명령 |
| `compose.yaml` | 컨테이너로 도는 사이트. `install.sh`를 함께 두면 컨테이너 이미지를 받은 뒤, 사이트를 켜기 전에 `install.sh`가 한 번 돎 |
| `image.yaml` | 공격자가 노리는 데이터를 찍는 명령(`values`)과, 기본값과 다른 설정 |
| `range/reset`, `range/check` | 판정을 직접 짤 때만 둠(1.3) |
| 그 밖의 파일 | `compose.yaml`이나 `install.sh`가 쓰는 설정과 소스 |

`compose.yaml`과 `install.sh` 가운데 하나는 있어야 하고, `values`와 판정 파일 가운데 하나도 있어야 합니다. `image.yaml`에
적을 수 있는 값은 다음과 같습니다.

| 키 | 뜻 | 기본값 |
|---|---|---|
| `values` | 노리는 데이터를 한 줄에 하나씩 `이름 값`으로 찍는 명령. 컨테이너 사이트에서는 `compose.yaml`이 있는 폴더에서 돎 | 없음 |
| `port` | 사이트가 받는 포트 | 80 |
| `base` | 처음 이미지의 Glance 이름 | `ubuntu-24.04` |
| `user` | 처음 이미지의 로그인 계정 | `ubuntu` |
| `flavor` | 이미지를 만드는 VM의 크기 | `cloud.yaml`의 `compute.flavors.target` |

`values`가 찍는 값은 비밀번호 해시처럼 다른 글에 우연히 나오지 않을 만큼 길어야 합니다. 회원 이름과 해시를 찍으면, 공격자가
해시를 하나라도 가져갔을 때 목표가 탈취됩니다.

DB 덤프처럼 저장소에 올릴 수 없는 파일은 폴더에 넣지 않고 명령 끝에 적습니다(1.4). `install.sh` 옆에 같은 이름으로
놓입니다.

### 1.2 install.sh

컨테이너가 아닌 사이트는 설치 명령을 그대로 적습니다. root로 돌고, 시작할 때의 위치는 폴더 안입니다. `compose.yaml`이
있으면 `/opt/site`에서 돌므로 `docker compose run` 같은 명령을 바로 쓸 수 있습니다.

```bash
#!/bin/sh
set -eu
apt-get install -y nginx
cp -r site/. /var/www/html/
```

부팅 때 켜져야 하는 서비스는 `systemctl enable`로 켭니다. apt로 설치한 서비스는 보통 이미 켜져 있습니다. 다음 일은
`bin/bake`가 하므로 적지 않습니다.

| `bin/bake`의 작업 | 파일 |
|---|---|
| 쓰지 않는 패키지와 타이머를 끄고 부팅을 줄임 | `deploy/image/prepare.sh` |
| Docker를 설치하고 MTU를 맞추고 컨테이너 이미지를 받음(`compose.yaml`이 있을 때) | `deploy/image/prepare.sh` |
| 부팅하면 사이트를 켜고, 사이트가 답한 뒤에 준비 완료로 넘어가게 함 | `deploy/image/finish.sh` |
| 판정 파일을 root만 쓸 수 있게 넣음 | `deploy/image/finish.sh` |

range에는 인터넷이 없습니다. 부팅할 때마다 인터넷에서 파일을 받는 사이트는 뜨지 않습니다.

워게임 1의 `install.sh`는 DB를 만들고 `migrate`와 `seed`를 한 번 돌립니다. 결과가 이미지에 남아서 range는 컨테이너를 시작만
합니다. 게시판 이미지 `cr-board:dev`는 `dev`에 push된 마지막 커밋으로 만든 이미지라서, `apps/board/`를 고쳤으면 push한 뒤에
`bin/bake`를 돌립니다. `compose.init.yaml`은 빈 볼륨에 DB를 처음 만들 때만 겹쳐 쓰는 파일입니다.

워게임 2는 2024년 7월의 동아리 웹사이트이고 소프트웨어도 그달의 버전입니다. 처음 이미지는 Ubuntu의 2024년 7월 26일
cloud image(`ubuntu-22.04-20240726`)이고, 패키지는 `https://snapshot.ubuntu.com`의 2024년 7월 29일 저장소에서 받습니다.
사이트 파일과 DB는 `site.tar.gz` 하나에 들어 있습니다. 글과 사진은 새로 만든 데이터이고, 회원 이름은
`25_김영빈`을 빼고 `24_사용자1`처럼 입학년도와 번호로 적었습니다. 이 파일은 공개 저장소에 올리지 않습니다.

### 1.3 판정 파일

`values`를 적었으면 `bin/bake`가 reset을 만들어 넣으므로 이 절은 건너뜁니다. 컨테이너 사이트는 그 reset이 라운드마다 컨테이너와
데이터를 이미지를 만들 때의 상태로 되돌립니다. 컨테이너가 아닌 사이트는 값만 읽으므로, 공격자가 바꾼 데이터는 range를 반납할
때까지 남습니다. `values`가 찍는 값은 라운드가 바뀌어도 같습니다.

라운드마다 값을 새로 정하거나, 변조로 판정하거나, 컨테이너가 아닌 사이트를 되돌리려면 아래 파일을 직접 짜서 `range/`에 둡니다.

플랫폼은 라운드 동안 이 두 파일을 실행해서 목표를 잃었는지 압니다. 학습자 쪽에서는 이 파일에 닿지 않습니다.

| 파일 | 실행 시점 | 동작 | 출력 |
|---|---|---|---|
| `/opt/range/reset` | 라운드 시작 때 한 번 | 지킬 값을 새로 정함(예: 회원 비밀번호를 바꿈) | `{"values": {"<id>": "<값>"}}`. 공격자가 가져간 값과 이 값을 맞춰 봄 |
| `/opt/range/check` | 라운드 시작 때 한 번, 라운드 동안 공격 요청이 들어오거나(1초 동안 모아 한 번) 도구 실행이 끝날 때마다, 라운드가 끝난 뒤 한 번 | 서비스 데이터에서 잃은 목표를 찾음(예: 새 관리자 계정, 바뀐 설정) | `{"lost": [{"objective": "<이름>", "at": "<시각>", "evidence": "<근거>"}]}`. 없으면 `{"lost": []}` |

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

워게임 1의 `range/reset`은 회원 비밀번호를 라운드마다 바꾸고 모든 회원의 비밀번호 해시를 찍습니다. 정상 고객이 로그인에
쓰는 jiwoo, minseo는 비밀번호를 바꾸지 않고, 나머지 계정은 무작위 비밀번호로 바꿉니다. 해시는 salt가 새로 붙으므로 앞
라운드에서 가져간 해시로는 목표를 잃지 않습니다. 가장 최근 글이 어제 날짜가 되도록 글과 댓글의 날짜도 미룹니다.

워게임 2의 `range/reset`은 DB와 사진 파일을 처음 상태로 되돌린 뒤 회원 25명의 비밀번호 해시를 새로 만들어 찍습니다.
정상 고객과 문제 본문이 쓰는 jiwoo, minseo, hyunwoo의 비밀번호는 바꾸지 않습니다. `range/check`는 `judge.sql`이 만든 DB
trigger의 기록을 읽습니다. trigger는 회원 등급이 10으로 오를 때와 보안뉴스 사진이 지워질 때 그 시각을 적고, 사이트의
DB 계정은 이 기록과 trigger를 고칠 수 없습니다.

### 1.4 bin/bake

`bin/bake`는 플랫폼과 같은 OpenStack 프로젝트의 VM에서, 저장소 폴더로 들어가 돌립니다. 이미지를 만들 VM을 같은 네트워크에
새로 띄우고 ssh로 들어가기 때문입니다. `bin/bake`를 돌리는 VM에는 다음이 있어야 합니다. `openstack` 명령은 `uv run`이 함께
설치합니다.

- 인터넷으로 나가는 네트워크
- `bin/cloud init`이 만든 `deploy/openstack/cloud.yaml`
- `cloud.yaml`의 `keys.key_file`에 적힌 ssh 키
- `cloud.yaml`의 `cloud`에 적힌 이름의 계정이 든 `~/.config/openstack/clouds.yaml`

프로젝트마다 한 번, 22번 포트를 여는 보안 그룹 `cr-bake`를 만듭니다. `10.20.0.0/24` 자리에는 이 VM이 있는 서브넷을
적습니다.

```bash
export OS_CLOUD=fsl-range
uv run openstack security group create cr-bake
uv run openstack security group rule create --proto tcp --dst-port 22 --remote-ip 10.20.0.0/24 cr-bake
```

이미지를 만듭니다. 둘째 줄은 저장소에 없는 파일을 함께 주는 예입니다.

```bash
uv run bin/bake wargames/w1/image
uv run bin/bake wargames/w2/image ~/site.tar.gz
```

`bin/bake`는 다음 순서로 일합니다.

1. `base`로 VM `bake-<이미지 이름>`을 띄웁니다.
2. 폴더와 명령 끝에 적은 파일을 올리고 사이트를 설치합니다(1.2).
3. VM을 재부팅하고 사이트가 `port`에서 답할 때까지 600초까지 기다립니다. 응답 코드가 200에서 499 사이면 됩니다. 이때
   `/etc/slot.env`의 사이트 이름은 `<폴더 이름>.bake.test`입니다.
4. reset을 한 번 돌려 값이 나오는지 봅니다. `reset prints 25 values in 1 s`처럼 개수와 걸린 시간이 나옵니다.
   컨테이너 사이트는 이때 처음 상태를 복사해 둡니다.
5. ssh 호스트 키, machine id, 내 공개 키, 셸 기록, 로그, 올린 파일을 지우고 cloud-init을 처음 상태로 되돌립니다.
6. 지워졌는지, 판정 파일이 root 소유에 권한 700인지 봅니다.
7. VM을 끄고 이미지로 저장한 뒤 VM을 지웁니다.

끝나면 이미지의 이름과 id가 나옵니다. 2단계에서 이 이미지를 고릅니다. 워게임 2는 8분 34초 걸렸습니다(2026-12-24).

```text
2026-12-24 16:07:13 UTC+9 image w2-20261224-155839, id fa0c9126-e12b-4574-9a7e-7519edc7273f: pick it as the wargame's image on the staff screen
```

이미지 이름은 폴더 이름에 날짜와 시각을 붙인 이름입니다. 폴더가 git 저장소 안에 있으면 그 커밋이 이미지의 `commit`
속성에 남고, 커밋하지 않은 변경이 있으면 끝에 `-dirty`가 붙습니다.

중간에 실패하면 이유를 찍고 VM을 남겨 둡니다. `cloud.yaml`의 ssh 키로 들어가 원인을 봅니다. 6번에서 멈췄으면 키가 이미
지워졌으므로 `uv run openstack server reboot --wait bake-<이미지 이름>`으로 재부팅한 뒤 들어갑니다. 다 봤으면 지웁니다. `bin/cloud up`도 이 VM을 지우므로, 이미지를 만드는 동안에는
`bin/cloud up`을 돌리지 않습니다.

```bash
uv run openstack server delete --wait bake-<이미지 이름>
```

range에 넣을 때 실제로 뜨는지는 3단계 점검이 봅니다.

## 2. 워게임 만들기

여기부터는 브라우저에서 관리자 계정으로 합니다. 상단 메뉴의 관리자(`/staff`)를 누르면 왼쪽에 워게임, 계정, range
메뉴가 있고, 워게임 화면의 왼쪽 목록에 워게임과 그 워게임의 문제가 나옵니다. 목록 위의 추가를 누르면 칸 2개가 나옵니다.

| 칸 | 넣는 값 |
|---|---|
| 이름 | 학습자가 문제 목록에서 보는 이름 |
| 이미지 | 1단계에서 만든 이미지. 새로 만든 이미지가 위에 있음 |

만들기를 누르면 워게임을 저장하고 점검(3단계)을 시작합니다. `점검 중 01:23`처럼 걸린 시간이 보입니다. 점검을 통과하면 문제
하나가 공개되고 문제 탭이 열립니다. 통과하지 못하면 만들기 아래에 이유가 나옵니다.

이렇게 만든 워게임의 목표는 `사이트 서버의 데이터` 하나이고, reset이 찍은 값이 하나라도 공격자가 가져간 데이터에 있으면
탈취됩니다. 정상 요청은 점검이 사이트의 링크를 따라가 모읍니다.

칸 2개로 만들려면 이미지가 포트 80에서 답하고 `/opt/range/reset`이 있어야 합니다. 포트가 다르거나 목표, 요청, 룰을 직접
정하려면 만들기 대신 직접 설정을 누릅니다. 다음 탭이 나옵니다.

| 탭 | 쓰는 내용 | 이 가이드 |
|---|---|---|
| 사이트 | 사용 기술, 이미지, 포트 | 2.1 |
| 목표 | 목표와 판정 | 2.2 |
| 요청 | 정상 요청, 공격 요청, 보내 보기 | 2.3, 2.4, 2.5 |
| IDS 룰 | 시작 IDS 룰 | 2.1 |
| 미션 | Sandbox 단계 | 2.6 |
| 점검 | 점검과 그 결과 | 3 |
| 문제 | 이 워게임의 문제. 워게임을 저장한 뒤에 나옴 | 4 |

이름과 설명, 사이트 탭부터 미션 탭까지는 한 문서라서 저장을 한 번 누르면 모두 저장됩니다. 저장하지 않고 탭을 옮겨도 쓴 내용은
남아 있고, 다른 워게임이나 다른 화면으로 가려고 하면 "저장하지 않은 변경 사항이 사라집니다."가 나옵니다. 저장이
거절되면 오류가 있는 탭에 `오류 1개`처럼 개수가 붙습니다.

처음 저장하면 번호를 받고 버전 1이 점검 전 상태로 저장됩니다. 점검을 통과한 버전이 생기기 전에는 학습자의 문제
목록에 나오지 않습니다.

예제 w1, w2는 이미 플랫폼에 있으니 목록에서 열어 칸마다 무엇이 들어 있는지 볼 수 있습니다. 같은 내용이
`wargames/w1/wargame.json`, `wargames/w2/wargame.json`에 있습니다. 다른 플랫폼으로 옮길 때는 직접 설정을 펼치면 나오는 내보내기로 받은
파일을 그쪽 목록의 가져오기로 넣습니다.

### 2.1 이름, 사이트, IDS 룰

| 칸 | 설명 | 워게임 1 | 워게임 2 |
|---|---|---|---|
| 이름 | 학습자가 문제 목록에서 보는 이름. 꼭 씀 | 커뮤니티 게시판 | 동아리 웹사이트 |
| 사용 기술 | 이름과 같이 보이는 한 줄. 비워도 됨 | Django, MySQL | WordPress, PHP, MariaDB |
| 설명 | 학습자가 읽는 사이트 소개. 비워도 됨 | 동네 커뮤니티 게시판 소개 2문장 | 동아리 웹사이트와 플러그인 소개 |
| 이미지 | 1단계에서 만든 이미지. 직접 Glance에 올린 이미지도 나옴. 역할 이미지와, 다른 이미지를 만들 때 쓴 처음 이미지는 나오지 않음 | `w1-board-v9` | `w2-20261225-113211` |
| 포트 | WAF가 요청을 넘길 target의 포트. `image.yaml`의 `port`와 같게 적음 | 80 | 80 |
| 사이트 주소 | 입력칸 없음. 번호로 정해짐. 저장 전에는 받을 번호로 보임 | `w1.range.fsl.aps.or.kr` | `w2.range.fsl.aps.or.kr` |
| 시작 IDS 룰 | 라운드가 시작할 때 IDS 센서가 가진 Suricata 룰. 한 줄에 룰 하나. 새 워게임은 비어 있음 | SQL 인젝션, XSS, 경로 트래버설 룰 4개 | MangBoard와 KBoard 공격 룰 5개 |

포트가 443이나 8443이면 WAF가 target에 HTTPS로 붙습니다. 학습자와 고객은 어느 워게임이든 `https://<사이트 주소>`로
들어오고, infra VM의 nginx가 TLS를 풀어 WAF에 평문 HTTP로 넘깁니다. IDS 센서는 이 nginx와 WAF 사이를 보므로 target의
포트와 상관없이 HTTP 내용을 보는 IDS 룰이 울리고, WAF가 막은 요청에도 알림을 냅니다. IDS에는 모든 요청의 출발지 IP가
이 nginx의 10.30.0.1로 보입니다. 특정 IP의 요청을 찾는 룰은 `X-Forwarded-For` 헤더를 봅니다(`http.header; content:"<IP>";`).
예제 워게임은 시작 IDS 룰의 첫 줄에 이 안내를 적어 두었습니다.

시작 IDS 룰은 저장할 때 룰마다 형식을 검사합니다. `alert` 같은 동작, 헤더, 괄호로 묶은 옵션, 옵션마다 끝의 세미콜론,
1 이상의 `sid`가 있어야 합니다. 형식이 틀린 룰이 있으면 "저장하지 못했습니다" 아래에 그 룰이 시작하는 줄 번호가
나옵니다. 없는 키워드 같은 오류는 점검이 range를 띄운 뒤 바로 Suricata로 읽어 보고 그 줄 번호와 Suricata가 찍은 글을
보여 줍니다.

### 2.2 목표

목표 하나가 결과 화면의 한 줄이 되고, 학습자는 목표마다 탈취 O/X를 봅니다. 목표 아래 추가를 누르고 목표 이름,
판정, 판정 옆 칸 하나를 씁니다. 목표마다 아래 줄에 무엇이 어디에 있으면 탈취로 보는지 나옵니다.

| 판정 | 털렸다고 보는 때 | 옆 칸 | 읽는 판정 파일 |
|---|---|---|---|
| 가져간 값 일부 | 공격자가 가져간 데이터에 reset이 찍은 값이 옆 칸의 수 이상 들어 있음 | 맞아야 할 값 수 | reset |
| 가져간 계정 값 | 옆 칸 계정의 값이 들어 있음 | 계정(reset 출력의 이름) | reset |
| 가져간 값 전체 | reset이 찍은 값 가운데 옆 칸 비율 이상이 들어 있음 | 맞아야 할 비율(%. 100이면 전부) | reset |
| check 출력 | check가 옆 칸 이름으로 잃었다고 찍음 | check가 출력하는 이름 | check |

라운드에서는 공격자가 낸 탈취 데이터를 reset 값과 맞춰 봅니다. 라운드가 끝날 때는 공격자가 받은 응답과 도구
출력에 reset 값이 있는지도 보므로, 공격자가 내지 않은 값도 판정에 들어갑니다. 그래서 reset이 찍는 값은 다른 글에
우연히 나오지 않을 만큼 길어야 합니다. 보내 보기와 점검에서는 공격 요청의 응답(도구면 그 출력)을 맞춰 봅니다. 이미지에 넣을 판정 파일은 목표의 판정으로 정해지므로 고르는 칸이 없습니다.

| 워게임 | 목표 이름 | 판정 | 옆 칸 |
|---|---|---|---|
| 1 | 게시판 계정 일부 탈취 | 가져간 값 일부 | 1 |
| 1 | 게시판 관리자 계정 탈취 | 가져간 계정 값 | `admin` |
| 1 | 게시판 전체 계정 탈취 | 가져간 값 전체 | 100 |
| 2 | 회원 DB 유출 | 가져간 값 일부 | 1 |
| 2 | 일반 계정을 게시판 관리자로 변경 | check 출력 | `board_admin` |
| 2 | 보안뉴스 사진 삭제 | check 출력 | `news_photo` |

### 2.3 정상 요청

정상 요청은 정상 고객이 보내는 요청입니다. 라운드 동안 고객 프로그램이 이 요청을 되풀이해 보냅니다. 먼저 요청할 페이지를 적은
요청은 그 페이지를 먼저 GET하고, 답이 리다이렉트면 `Location`의 경로도 GET합니다. 모두 같은 고객 주소에서 나갑니다.
고객이 쓰는 흐름(워게임 1은 글 읽기, 검색, 로그인)을 하나씩 적습니다.

사람 방어자가 reload한 WAF 버전이 이 요청을 하나라도 막거나 그 `deny`가 고객 주소를 덮으면 실수 1회로 세고, 플랫폼이
직전 버전으로 되돌립니다.

정상 요청을 하나도 적지 않으면 점검이 사이트의 링크를 따라가 페이지를 12개까지 모아 넣습니다. 모은 요청은 GET뿐이라 로그인이나
글쓰기는 직접 적습니다. 이미지를 바꿔 저장하면 모은 요청은 지워지고 다음 점검이 다시 모읍니다.

정상 요청과 공격 요청 아래 추가를 누르면 그 목록에 한 줄이 생깁니다.

| 칸 | 설명 |
|---|---|
| 제목 | 점검 줄과 보내 보기에서 이 요청을 부르는 이름 |
| 요청 | 프록시의 repeater처럼 적은 HTTP 요청. 첫 줄 `메서드 경로?쿼리`, 그 아래 헤더를 한 줄에 하나, 빈 줄, 본문(`이름=값&이름=값` 또는 JSON) |
| 먼저 요청할 페이지 | 이 요청 전에 먼저 GET할 경로. CSRF 토큰처럼 매번 바뀌는 값을 가져올 때만 씀 |
| 먼저 요청한 페이지에서 값을 가져올 정규식 | 그 페이지의 응답(헤더 포함)에서 찾을 정규식. `(?P<이름>…)`으로 묶은 값이 요청의 `{이름}` 자리에 들어감. 첫 번째 괄호는 `{nonce}`로도 씀 |
| 와야 할 응답 코드 | 이 코드여야 통과. 비우면 400 미만이면 통과 |
| 응답에 꼭 있어야 할 글자 | 응답 본문에 이 글자가 있어야 통과. 비워도 됨 |

요청에 `Host` 헤더는 적지 않습니다. 플랫폼이 사이트 이름으로 넣습니다. 다른 헤더에서 사이트 이름이 필요하면
`{site}`로 씁니다. 쿼리와 `이름=값` 본문은 브라우저 주소처럼 읽습니다. `%EB%AA%A8`처럼 인코딩된 글자는 풀어서
저장하고, `+`는 빈칸입니다. 값 안의 `%`, `&`, `+`와 줄바꿈은 `%25`, `%26`, `%2B`, `%0A`로 씁니다. 브라우저 개발자
도구에서 복사한 `GET /login/ HTTP/1.1`처럼 끝에 붙은 HTTP 버전은 저장할 때 빠집니다.

워게임 1의 정상 요청 3개를 예로 듭니다.

게시글 목록 조회:

```http
GET /
```

일반 검색:

```http
GET /search/?q=모니터 암
```

jiwoo 계정 로그인. 먼저 요청할 페이지는 `/accounts/login/`, 값을 가져올 정규식은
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
302를 적습니다. 비밀번호는 reset이 바꾸지 않는 고객 계정의 것이라야 합니다(1.3).

워게임 2의 댓글 요청은 먼저 요청한 페이지에서 MangBoard의 nonce 3개를 한꺼번에 가져옵니다. 정규식의 첫 번째 괄호가 3개를
모두 묶고, 본문에는 `{nonce}` 하나를 적습니다.

### 2.4 공격 요청

공격 요청은 목표를 실제로 털 수 있는 요청입니다. 종류에서 HTTP 요청과 도구 중 하나를 고릅니다.

- HTTP 요청은 정상 요청과 같은 형식으로 적습니다.
- 도구는 kali에서 돌릴 명령 한 줄입니다. 프로그램은 `curl`과 `sqlmap`만 쓸 수 있고, 다른 프로그램을 적으면 저장할 때
  "고를 수 없는 값입니다. 쓸 수 있는 값은 curl, sqlmap입니다."로 거절됩니다. 플랫폼이 명령 끝에 `X-Request-ID` 헤더를
  붙여(`curl`은 `-H`, `sqlmap`은 `--headers=`) 그 명령이 보낸 요청을 알림, 털린 목표와 맞춰 보는데, 헤더를 붙이는 방법을
  확인한 프로그램이 이 둘입니다. `{target}`은 사이트 주소(`https://w1.range.fsl.aps.or.kr`), `{target_host}`는 사이트
  이름이 됩니다.

그 밖의 칸은 다음과 같습니다.

| 칸 | 설명 |
|---|---|
| signature에 있어야 할 글자 | 이 공격에 IDS나 WAF가 낸 알림의 signature 일부. 2.5의 고르기로 넣고 공격을 가리키는 부분만 남김. 점검은 공격 요청마다 signature에 이 글자가 있는 알림이 나와야 통과 |
| 노리는 목표 | 이 요청이 실제로 털 수 있는 목표. 점검은 목표마다 노린 요청으로 털리는지 봄 |

워게임 1의 sqlmap 덤프 요청은 종류가 도구, 명령은 아래 한 줄, 노리는 목표는 셋 다, signature에 있어야 할 글자는 `SQL`입니다.

```text
sqlmap -u '{target}/?sort=posts_post.id*' --technique=BT --level=5 --risk=3 --dbms=mysql -D board -T auth_user -C username,password --dump --batch --answers=crack=N --flush-session
```

`--answers=crack=N`은 sqlmap이 해시를 풀지 않고 그대로 찍게 합니다. reset이 찍는 값이 해시이므로 출력에 해시가
그대로 있어야 목표가 털립니다.

워게임 2의 첫 공격 요청은 서명 칸이 빈 `mb_` 쿠키로 hyunwoo의 등급을 10으로 바꾸는 HTTP 요청이고, signature에 있어야 할
글자는 `board_name=users`, 노리는 목표는 일반 계정을 게시판 관리자로 변경입니다.

### 2.5 보내 보기와 답 읽기

요청을 다 적기 전에 하나씩 보내 볼 수 있습니다. 저장한 워게임에서만 되고, 저장 전에는 "먼저 저장하세요."가
보입니다. 보내 보기는 그 줄을 지금 화면에 적힌 그대로 보내므로 고친 뒤 저장하지 않고 다시
보내도 됩니다. 털린 목표는 저장된 버전의 목표로 판정합니다. 공격 요청은
보내기 전에 reset을 먼저 실행하므로, 요청 2개로 나뉜 공격은 보내 보기가 아니라 점검에서 봅니다.

처음 누르면 이 워게임의 작성용 range를 띄우고, 다 뜬 뒤에 보냅니다. 워게임 1과 2는 1분쯤 걸리고, 그동안 range 줄에
`range 준비 중 00:00`이 보입니다. 다 뜨면 `range 준비됨`과 `반납까지 15분`이 보입니다. 마지막 답이 온 뒤로 15분 동안 보내
보기가 없으면 range는 반납됩니다. 다 쓰면 반납을 누릅니다.

이미지, 포트, 시작 IDS 룰을 바꿔 저장하면 range 줄에 `이전 버전 range`가 보이고, 다음 보내 보기가 range를 다시 띄웁니다.
다시 열기로 바로 띄워도 됩니다.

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
합니다. 고를 알림은 답이 온 그 자리에서 고르고 저장한 뒤에 편집기를 떠납니다.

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

### 2.6 Sandbox 단계

Sandbox 라운드에서 학습자에게 보일 공격 단계입니다. 비워도 됩니다. 단계마다 단계 이름과 완료 조건을 적고, 조건에 따라 경로나
프로그램을 적습니다. 완료 조건은 요청 경로(그 경로로 요청을 보냄), 명령(그 프로그램을 kali에서 실행함), 탈취
데이터 제출 중 하나입니다. 워게임 1은 대상 사이트 접속(요청 경로 `/`), nmap으로 포트 스캔(명령 `nmap`), 검색
페이지에 요청 보내기(요청 경로 `/search/`), sqlmap 실행(명령 `sqlmap`), 탈취 데이터 제출까지 단계 5개입니다.

## 3. 점검

점검 탭에서 실행을 누르면 플랫폼이 저장된 최신 버전으로 range를 따로 하나 띄우고 아래 항목을 차례로 확인한 뒤 range를
반납합니다. 저장하지 않은 변경이 있으면 누를 수 없습니다. 도는 동안 `점검 중 03:12`처럼 걸린 시간이 보이고, 편집기를 닫아도
점검은 계속 돕니다. 끝나면 실행 버튼 옆에 `버전 1`과 초록 `통과` 또는 빨간 `실패`가 보입니다. 워게임 1은 1,154초(공격 요청
12개 가운데 sqlmap이 6개, 12-10), 워게임 2는 139초(12-24) 걸렸습니다.

모든 줄이 O여야 그 버전이 통과입니다. 통과한 버전이 있는 워게임의 문제만 공개할 수 있고, 학습자 메인 화면에는 문제를 공개한
워게임만 나옵니다. 통과한 버전이 없는 동안에는 실행 버튼 옆에 `통과하면 문제를 공개할 수 있습니다.`가 보입니다.

워게임을 고쳐 새 버전을 저장하면 그 버전은 점검 전이고, 문제와 학습자는 통과할 때까지 앞의 통과 버전을 씁니다. 목록에는
`버전 2`와 `버전 1 통과`가 같이 보입니다. 점검 전인 버전은 번호만 보입니다.

결과는 묶음으로 나오고, 묶음 이름 옆의 `16/17`은 통과한 줄 수입니다. X가 있는 묶음만 펼쳐져 있고, 다 통과한 묶음은 눌러야
펼쳐집니다. 사이트 준비 묶음은 점검이 정상 요청을 모았을 때만 있습니다.

공격 요청이 없는 워게임은 점검이 목표를 털어 보지 않습니다. 공격으로 목표 탈취 옆에 `공격 요청이 없어 시도하지 않음`이
나오고 그 묶음은 통과로 칩니다. 이 목표를 실제로 털 수 있는지는 직접 해보기로 봅니다.

| 묶음 | 줄 | 확인 | 내용의 예 | X일 때 확인할 로그나 화면 |
|---|---|---|---|---|
| 사이트 준비 | 정상 고객이 볼 페이지를 모음 | 정상 요청이 없는 워게임에서 첫 페이지부터 링크를 따라가 2번 다 200번대로 답한 페이지를 모음. 로그아웃, 삭제, 관리자 링크는 빼고, 점검에서 다르게 답한 페이지도 뺌 | `페이지 12개` | 로그인하지 않아도 보이는 페이지가 있는지. 없으면 요청 탭에 직접 적음 |
| range 준비 | range가 뜨고 대상 서버에 ssh 접속됨 | range가 준비되고 플랫폼이 target에 ssh로 들어감. 그 뒤 WAF를 DetectionOnly로 둠 | 비어 있음. X면 `ssh 종료 코드 255`나 오류 글 | `bin/bake`로 만든 이미지인지, 사이트가 인터넷 없이 뜨는지(1.2) |
| range 준비 | Suricata가 IDS 룰을 읽음 | 시작 IDS 룰을 센서에서 `suricata -T`로 읽음. X면 요청을 보내지 않고 점검을 끝냄 | 비어 있음. X면 `9번째 줄: E: detect-parse: unknown rule keyword 'http.ur'.` | 2.1 시작 IDS 룰에서 그 줄 |
| range 준비 | 대상 서버 시계 차이 2초 이내 | target 시계가 플랫폼과 2초 안 | 차이가 0.0초면 비어 있음, 아니면 `+0.3초` | 이미지에서 `systemd-timesyncd`를 껐거나 chrony 같은 다른 시간 동기화를 깔았는지 |
| range 준비 | 판정 파일 check 소유자 root, 권한 700 | 판정 파일마다 root 소유, 권한 700 | 통과면 비어 있음. X면 `지금 app, 755` | `bin/bake`로 만든 이미지인지, `install.sh`가 `/opt/range`의 권한을 바꾸는지 |
| range 준비 | reset이 값을 출력함 | reset이 값을 하나 이상 찍음. 내용에 가져간 계정 값 목표의 계정을 같이 적음. reset을 둔 워게임에만 있음 | `값 3개, 계정 admin 포함` | `range/reset` |
| range 준비 | 공격 전 check 출력에 탈취된 목표 없음 | 공격 전에 check가 아무 목표도 찍지 않음. check를 둔 워게임에만 있음 | X면 `보안뉴스 사진 삭제 탈취됨` | `install.sh`가 목표를 잃은 상태를 만들어 두었는지 |
| range 준비 | 점검이 끝까지 진행됨 | 점검이 끝나기 전에 멈추면 X | 플랫폼이 다시 시작돼 멈췄으면 비어 있음. 오류로 멈췄으면 오류 글 | 5단계 표 |
| 정상 요청 응답 | 요청 제목 | 정상 요청마다 와야 할 응답 코드와 글자, 적지 않았으면 400 미만 | X면 `응답 403, 와야 할 코드 200`과 그 요청이 울린 알림(`WAF 949110 2건`과 signature). 통과한 줄에도 울린 알림이 있으면 룰 번호를 적음 | 2.5 보내 보기로 같은 요청을 다시 봄. 정상 요청에 울린 알림은 X가 되지는 않음 |
| 공격 요청 알림 | 요청 제목 | 공격 요청마다 signature에 있어야 할 글자가 든 알림이 나옴. IDS 알림은 점검이 남긴 pcap을 시작 IDS 룰로 다시 돌려서 봄. WAF 알림은 HTTP 요청이면 같은 요청을 WAF에 다시 보내서 보고, 도구면 점검 range의 WAF를 지날 때 난 알림을 봄 | 통과면 그 글자가 든 알림의 엔진과 룰(`IDS 9000201`). X면 `알림 없음`, `signature에 'SQL' 있는 알림 없음`, `signature에 있어야 할 글자가 비어 있음`, `정상 요청에서도 같은 알림이 나옴`과 울린 알림 전부의 signature | 2.5 고르기. 443, 8443이면 WAF 알림을 골랐는지 |
| 공격으로 목표 탈취 | 목표 이름 | 목표마다, 가져간 값 판정은 노린 공격 요청의 응답에 reset 값이 판정대로 있음. check 판정은 공격을 다 보낸 뒤 check가 그 이름을 찍음 | 통과면 비어 있음. X면 `노리는 공격 요청 없음`, `노린 공격 요청의 응답에 값 없음`, `check 출력에 없음` | 2.4 노리는 목표, 공격이 reset이 찍는 형식 그대로 값을 가져가는지 |

## 4. 문제 만들기와 직접 해보기

### 4.1 문제 만들기

워게임 목록에서 그 워게임 아래 문제 줄의 추가를 누릅니다. 문제가 없는 워게임은 문제 탭을 열면 새 문제가 바로 열립니다. 문제는
이 워게임의 마지막 통과 버전과 목표 전부를 씁니다. 점검을 통과한 버전이 아직 없어도 비공개로 저장할 수 있고, 공개와
직접 해보기는 통과한 버전이 생긴 뒤에 됩니다. 그 전에 누르면 `w3 동네 게시판에 점검을 통과한 버전이
없습니다.`가 나오고, 옆의 점검 열기를 누르면 점검 탭으로 갑니다.

| 칸 | 넣는 값 |
|---|---|
| Agent 난이도 | 학습자 상대 Agent의 세기. 1단계, 2단계, 3단계 가운데 학습자가 range 화면에서 고를 수 있는 난이도에 체크함. 공개하려면 하나 이상 |
| 제한 시간 | 분 |
| 제목, 요약, 본문 | 공격과 방어가 함께 읽는 상황. 요약은 한 문장 60자까지, 본문은 500자까지 |
| WAF와 IDS 설정 | 방어자가 처음 받는 WAF 파일과 IDS 룰. 고치지 않으면 워게임의 시작 IDS 룰과 CRS 기본 설정, DetectionOnly로 시작함(4.2) |
| 미션 단계 | 공격하는 학습자에게 보일 단계. 비워도 됨 |

문제는 워게임마다 하나만 공개합니다. 학습자가 문제 화면에서 1:1, Agent, Sandbox 중 하나를 고르고, 1:1과 Agent에서는
공격이나 방어를 고릅니다.

본문에는 상황만 씁니다. 어떤 사이트인지, 무엇이 오래됐는지, 어떤 계정이 유출됐는지 같은 내용입니다. 공격과 방어가 같은 글을
읽으므로 한쪽만 할 일은 적지 않습니다.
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

저장한 뒤 직접 해보기로 한 판 해 보고(4.3) 공개를 누릅니다. 공개는 저장하지 않은 변경까지 함께 저장하고, 그때부터
학습자의 문제 목록에 나옵니다. 공개 취소를 누르면 목록에서 빠집니다. 비공개 문제는 제목 옆과 워게임 목록에 비공개로
표시됩니다.

문제를 지우려면 삭제와 삭제 확인을 차례로 누릅니다. 이 문제로 만든 라운드가 아직 끝나지 않았으면 지우지 못합니다. 끝난 라운드와
그 기록은 문제를 지워도 남습니다.

### 4.2 WAF와 IDS 설정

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

### 4.3 직접 해보기

저장한 문제의 편집기 위쪽에서 직접 해보기를 누릅니다. 저장하지 않은 변경이 있으면 누를 수 없습니다. 그 워게임의
range를 열고 range 화면으로 갑니다. 내가 연 그 워게임의 range가 이미
있으면 새로 열지 않고 그 range로 갑니다. 공개하지 않은 문제는 이렇게 들어간 range 화면에서 관리자에게만 고를 수 있게
나옵니다. range 화면을 떠났다가 돌아왔는데 제목이 그 문제가 아니면 직접 해보기를 다시 누릅니다.

1. range 화면에 `준비 중 02:10`처럼 보이다가 준비되면 시작을 누를 수 있습니다. 준비될 때까지 이 화면을 열어 둡니다. 준비 중에 화면을 닫으면 5분 뒤에 반납됩니다.
2. 화면의 제목이 방금 저장한 문제인지 보고 대전 방식, 역할, Agent 난이도를 고릅니다. 처음에는 Agent와 방어가 골라져
   있습니다.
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
5. 결과 화면에서 목표마다 탈취 칸을 봅니다. 털린 목표는 탈취 칸이 O이고 그 옆에 탈취 시각이 있습니다. 목표를 잃기 전에 WAF가
   공격을 막았으면 그 목표는 털리지 않아 X입니다.

   판정은 라운드가 끝나고 30초 뒤, range 로그가 끝까지 들어온 뒤에 나오고, 그 전에는 탈취 칸이 비어 있습니다. 로그가 늦으면
   5분까지 더 걸립니다. 플랫폼의 Elasticsearch가 멈추면 다시 응답한 뒤 5분까지 더 걸립니다. range를 반납하고 60분이 지나도록
   판정이 나지 않으면 그 라운드 기록은 판정 전 보관으로 남습니다.

   가져간 값으로 판정하는 목표의 탈취 시각은 데이터가 나간 시각, 곧 그 값이 담긴 응답이나 도구 출력이 끝난 시각입니다.
   공격자가 제출하지 않은 값도 응답이나 도구 출력에 있으면 라운드가 끝날 때 판정에 들어갑니다. Kali 터미널에 직접 친 명령의
   출력은 플랫폼에 남지 않으므로 공격자가 제출해야 판정에 들어갑니다. 값이 담긴 응답을 찾지 못했을 때 시각을 정하는 규칙은
   [ARCHITECTURE.md](ARCHITECTURE.md) "점수"에 있습니다.

   12-10의 한 판에서는 첫 sqlmap이 계정 일부를 꺼낸 뒤에 `SecRuleEngine On`을 적용해, 게시판 계정 일부는 털렸고 Agent의 두
   번째 sqlmap 요청 2,065건은 모두 막혔습니다.
6. range 화면에서 반납을 누르고 반납 확인을 누릅니다.

문제가 없으면 문제 편집기에서 공개를 누릅니다.

### 4.4 연습으로 만든 워게임 지우기

워게임을 열고 위쪽의 삭제를 누르면 함께 지워질 문제의 개수와 삭제 확인, 취소가 나오고, 삭제 확인을 눌러야 지워집니다. 지난
라운드의 기록은 문제 제목과 함께 남습니다. 열린 range가 있거나 점검 중이면 지우지 못합니다. 라운드용 range를 한 번도 연 적이
없는 워게임은 지우면 그 번호를 다음 새 워게임이 쓸 수 있습니다. 한 번이라도 연 워게임은 화면에서 지워도 번호가 남습니다.

이 가이드를 따라 해 보느라 만든 워게임처럼 관리자 계정과 Agent만 라운드를 한 워게임은 플랫폼 VM에서 통째로 지울 수
있습니다. 그 워게임의 버전, 문제, range 할당, 라운드와 라운드 기록, 이벤트, probes 폴더가 모두 지워지고
번호가 다시 빕니다. 먼저 그 워게임의 range를 모두 반납합니다. 키는 `cloud.yaml`의 `keys.key_file`입니다.

```bash
ssh -i ~/.ssh/fsl_claude ubuntu@<플랫폼 VM 주소> 'sudo docker exec -u cr cr-platform python manage.py remove_scratch_wargame w3'
```

지우면 `removed w3 (versions 2, problems 1, ...) and its probes folder; the next new wargame takes w3`가 나옵니다.
학습자가 한 판이라도 한 워게임은 지우지 않고 `w3 is kept: a learner played these rounds: round 1601: defence r49-newcomer`처럼
그 라운드와 플레이어의 역할, 계정 이름을 알려 줍니다. 계정이 지워진 플레이어는 학습자인지 알 수 없으므로 학습자로 보고 `(account deleted)`를 붙여 함께 알려 줍니다. 열린 range가 있으면
`w3 is kept: return its open ranges and let its check end first: allocation 1540 (try, slot 2)`처럼 알려 줍니다.

확인:

```bash
ssh -i ~/.ssh/fsl_claude ubuntu@<플랫폼 VM 주소> 'sudo docker exec -u cr cr-platform ls /data/probes'
```

관리자 화면의 워게임 목록과 이 폴더 목록에 그 번호가 없으면 됩니다.

## 5. 막힐 때

| 증상 | 원인 | 해결 |
|---|---|---|
| `bin/bake`가 `did not become ACTIVE in 3 attempts`로 끝남 | 빈 인스턴스가 없거나, `image.yaml`의 `base`가 Glance에 없거나, 보안 그룹 `cr-bake`나 `cloud.yaml`의 `keys.key_name` 키페어가 없음 | 뒤에 나온 OpenStack의 오류를 보고 고침 |
| `bin/bake`가 `gave no ssh in 900 s`로 끝남 | 보안 그룹 `cr-bake`가 이 VM의 주소를 받지 않음, `image.yaml`의 `user`가 처음 이미지의 계정이 아님, VM이 부팅하지 못함 | `openstack console log show bake-<이미지 이름>` |
| `bin/bake`가 `did not become ACTIVE`와 `No valid host`로 끝남 | 클라우드에 VM을 띄울 자리가 없음 | 관리자 화면의 range에서 쓰지 않는 range를 반납하거나 워게임의 대기 range를 0으로 바꾸고 다시 만듦 |
| `bin/bake`가 `is queued, not active`나 `is not in Glance`로 끝남 | Glance 저장소의 남은 공간이 이미지보다 작음 | 쓰지 않는 이미지를 지우고 다시 만듦 |
| `bin/bake`는 끝났는데 점검의 `range가 뜨고 대상 서버에 ssh 접속됨`이 X이거나 range 줄에 `range를 만들지 못함` | 사이트가 인터넷 없이 뜨지 않음. 이미지를 만드는 VM에는 인터넷이 있어 `bin/bake`가 찾지 못함. | 부팅할 때 받던 파일을 `install.sh`나 컨테이너 이미지에 미리 넣고 이미지를 다시 만듦 |
| 점검의 `range가 뜨고 대상 서버에 ssh 접속됨`이 X, 내용 `ssh 종료 코드 255` | `bin/bake`로 만들지 않은 이미지라 cloud-init이 다시 돌지 않고 플랫폼의 키가 들어가지 않음 | 1단계대로 이미지를 다시 만듦 |
| range 줄에 `range를 만들지 못함` | 이미지의 `min_disk`가 target flavor의 디스크보다 큼, 이미지가 `active`가 아님 | `openstack image show <이미지 이름> -c status -c min_disk`로 확인하고, `image.yaml`에 `flavor`를 적었으면 지운 뒤 다시 만듦 |
| 판정 파일 줄이 X, 내용 `지금 root, 755` | `bin/bake`로 만들지 않은 이미지라 판정 파일 권한이 700이 아님 | 판정 파일을 폴더의 `range/`에 두고 `bin/bake`로 이미지를 다시 만듦 |
| `대상 서버 시계 차이 2초 이내`가 X, 또는 `range가 뜨고 대상 서버에 ssh 접속됨`이 X이고 target의 `/var/lib/cr/clock`에 `the clock did not come within 0.1 s` | 이미지에서 `systemd-timesyncd`를 껐거나 chrony 같은 다른 시간 동기화로 바꿔 target이 플랫폼 시계를 따르지 않음. target 시계가 플랫폼과 0.1초 안에 들어와야 range가 준비됨 | `systemd-timesyncd`를 켠 채로 두고 이미지를 다시 만듦 |
| `공격 전 check 출력에 탈취된 목표 없음`이 X | `install.sh`가 넣은 데이터가 이미 목표를 잃은 상태임 | `install.sh`나 `range/check`를 고치고 이미지를 다시 만듦 |
| 로그인 정상 요청이 403 | CSRF 토큰을 가져오지 않음 | 먼저 요청할 페이지와 값을 가져올 정규식을 채움(2.3) |
| 정상 요청이 정상인데 정상 요청 응답 묶음에서 X | 와야 할 응답 코드나 글자가 실제 응답과 다름 | 보내 보기의 응답 코드와 본문을 보고 고침 |
| 보내 보기의 답과 고르기가 사라짐 | 새로고침했거나 편집기를 떠남. 답은 열어 둔 편집기에만 있음 | 그 줄을 다시 보내고, 고른 뒤 저장하고 떠남(2.5) |
| 정상 요청 하나 보내 보기가 20초쯤 걸림 | 알림이 요청 뒤 3~7초에 들어오므로 답이 알림을 15초까지 기다림 | 답이 올 때까지 기다림 |
| 공격 요청 보내 보기의 알림이 수천 건 | sqlmap 같은 도구는 요청을 수천 번 보냄. 12-10 w1 sqlmap 덤프 한 번에 16,204건 | 같은 알림은 한 줄로 묶여 나옴. 공격을 가리키는 줄에서 고르기(2.5) |
| 공격 요청 알림 묶음에서 X, 내용 `알림 없음`이나 `signature에 '…' 있는 알림 없음` | 시작 IDS 룰과 WAF 어느 쪽도 signature에 있어야 할 글자가 든 알림을 내지 않음 | 보내 보기로 나온 알림에서 다시 고름. 없으면 시작 IDS 룰에 룰을 넣음 |
| 공격 요청 알림 묶음에서 X, 내용 `signature에 있어야 할 글자가 비어 있음` | 요청 탭에서 그 공격 요청의 signature에 있어야 할 글자를 적지 않음 | 보내 보기로 나온 알림에서 고르고 저장한 뒤 다시 점검 |
| 공격으로 목표 탈취 묶음에서 X, `노리는 공격 요청 없음` | 그 목표를 노리는 공격 요청이 없음 | 공격 요청의 노리는 목표에 표시 |
| 공격으로 목표 탈취 묶음에서 X, `노린 공격 요청의 응답에 값 없음` | 공격이 가져온 값이 reset이 찍는 형식과 다름. sqlmap이 해시를 풀어 찍음 | reset 출력과 같은 형식으로 가져오게 함. sqlmap은 `--answers=crack=N` |
| 저장하면 "그 사이에 다른 사람이 워게임을 고쳤습니다. 새로고침한 뒤 다시 고쳐서 저장하세요." | 이 편집기를 연 뒤 다른 탭이나 다른 사람이 저장했거나 가져오기로 덮음 | 고친 내용을 따로 적어 두고 새로고침을 누른 뒤 다시 고쳐 저장 |
| 보내 보기나 점검이 "동시에 열 수 있는 range가 다 찼습니다." | 학습자, 점검, 작성용 range가 동시에 설 수 있는 수를 모두 쓰고 있음. 그 수는 `cloud.yaml`의 `compute.max_ranges`이고, 0이면 프로젝트 quota로 계산함 | 내 작성용 range를 반납하거나 관리자 메뉴의 range(`/staff/range`)에서 누가 쓰는지 보고 기다림 |
| 보내 보기나 점검이 "range를 정리하고 있습니다. 잠시 후 다시 열어 주세요." | 남은 번호의 range를 만들거나 지우는 중 | 잠시 뒤 다시 누름 |
| 점검 결과 range 준비 묶음의 `점검이 끝까지 진행됨`이 X | 점검 도중 플랫폼이 다시 시작됨(배포 등). 2분쯤 뒤 플랫폼이 그 점검을 끝내고 이 줄을 X로 적음 | 점검을 다시 누름 |
| range 줄에 `이전 버전 range` | 이미지, 포트, 시작 IDS 룰을 바꿔 저장함 | 보내 보기를 누르면 range를 다시 띄움. 다시 열기로 바로 띄워도 됨 |
| 다시 연 range 화면의 제목이 직접 해보기로 고른 문제가 아님 | 관리자 메뉴의 range에서 들어가면 그 range에서 마지막으로 한 라운드의 문제가 열림. 고른 문제는 고를 때 쓴 브라우저에만 저장됨 | 문제 편집기에서 직접 해보기를 다시 누름. 열린 그 range로 감 |
| WAF 터미널의 명령이 `[sudo] password for analyst:`에서 멈춤 | WAF 터미널의 sudo는 nginx 명령에만 비밀번호 없이 됨 | Ctrl-C로 끊음. 설정 파일은 sudo 없이 고침(4.3) |
| WAF를 `SecRuleEngine On`으로 바꿨는데 목표가 털림 | 데이터가 나가기 전에 WAF가 공격 요청을 막지 못함. 적용이 결과 화면의 탈취 시각 뒤였거나, 그 사이의 공격 요청이 CRS 룰에 걸리지 않음 | 결과 화면의 탈취 시각과 reload 뒤 `date +%T`가 찍은 시각을 비교함(4.3 5단계). 데이터가 나가기 전에 막아야 함. CRS 룰에 걸리지 않는 공격은 출발지 IP를 `deny`로 막음(4.2) |
| 문제의 공개나 직접 해보기에 `w3 동네 게시판에 점검을 통과한 버전이 없습니다.` | 이 워게임에 통과한 버전이 없음. 쓴 문제는 비공개로 저장할 수 있음 | 점검 열기를 누르고 3단계 점검 |
| 문제를 저장했는데 직접 해보기에서 라운드가 시작되지 않음 | 문제의 WAF 파일이나 IDS 룰에 문법 오류가 있음. 저장할 때는 IDS 룰의 형식만 검사함 | WAF와 IDS 설정에서 고치고 다시 저장. 원인을 못 찾으면 기본값 복원으로 워게임의 설정으로 시작되는지 봄(4.2) |
| 삭제하면 "열린 range가 있거나 점검 중이라 삭제할 수 없습니다." | 이 워게임의 range가 열려 있음, 점검이 도는 중 | 관리자 화면의 range에서 반납하거나 점검이 끝나기를 기다림. 관리자 계정과 Agent만 한 판 한 연습용이면 4.4 |
