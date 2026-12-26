# 개발

로컬에서는 단위 테스트만 돌립니다. range는 OpenStack에만 있습니다.

```bash
uv sync --frozen
git config core.hooksPath .githooks
```

| 명령 | 언제 |
|---|---|
| `bin/verify` | push 전에 한 번, 커밋한 뒤. 스키마, 단위 테스트와 API 테스트 전체, front. `origin/dev`와 견주어 문서만 바뀌었으면 문서를 읽는 테스트만 돌림 |
| `.venv/bin/python bin/acceptance --only <모듈>` | range에 닿는 코드를 바꿨을 때. 바뀐 코드가 닿는 `test/` 모듈만 실제 range에서 돌림 |
| `CR_FINAL_CHECK=1 .venv/bin/python bin/acceptance --only <group>` | 플랫폼 VM에서 acceptance(`test/`)를 1시간 안에 끝나는 묶음으로 나눠 돌림. 주소 기본값은 `http://localhost:8000`([test/README.md](../test/README.md)) |

`CR_FINAL_CHECK` 규칙과 `main`에 올리기 전의 최종 검사는 [CLAUDE.md](../CLAUDE.md) "Verifying"에, git hook이 막는 것은
[docs/DECISIONS.md](DECISIONS.md) 맨 위 "Process"에 있습니다.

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
[ARCHITECTURE.md](ARCHITECTURE.md) "화면 바꾸는 법"에 있습니다.

```bash
cd front && npm ci && npm run types && npm run dev
npm run build && npx vitest run
npm run layout
```

워게임을 더하는 순서는 [docs/WARGAME-GUIDE.md](WARGAME-GUIDE.md)에 있고, 화면 없이 API로 넣는 법은
[ARCHITECTURE.md](ARCHITECTURE.md) "워게임 추가"에 있습니다.
