# 자동 갱신 — 운영 안내

## 무엇이 언제 도는가

| 유닛 | 주기 | 하는 일 |
|---|---|---|
| `uou-rule-update.timer` | 매일 00:30 (±5분) | 최신 목록으로 변경 감지 → 변경분만 재수집 → 재청킹 → 증분 재색인 → 서버 재기동 |
| `uou-rule-update-full.timer` | 매월 1일 02:00 | 전수 열거로 감지 누락까지 점검 + 현행본 본문 해시 비교 (전량 재색인) |
| `uou-rule-annex-links.timer` | 매일 05:00 (±10분) | 별표 링크 전수 점검 → 죽은 링크의 규정만 재수집. 갱신 중이면 끝날 때까지 기다림 |
| `uou-rule-freshness.timer` | 매일 09:00 (±10분) | 색인이 실제로 최신인지 점검. 이상이면 실패 |
| `uou-rule-alert@.service` | 위 유닛의 `OnFailure=` | 실패 알림(Home Assistant 푸시, 설정했을 때만) |

OS 자동 업데이트(unattended-upgrades)를 쓴다면 위 시간대와 겹치지 않게 두는 것이 좋다.

전부 **systemd user 유닛**이다(`~/.config/systemd/user/`). 저장소의 `deploy/`가 원본이고,
유닛 파일의 저장소 경로는 `@REPO@` 자리표시자다. 고친 뒤에는 `deploy/install-units.sh`
(경로를 채워 설치하고 daemon-reload; `--dry-run`으로 바뀔 것만 확인)로 설치한다.
시각을 바꾸려면 `deploy/*.timer`의 `OnCalendar=`를 고친 뒤 다시 설치한다.

```bash
systemctl --user list-timers 'uou-rule-*'
```

## 실패하면 어떻게 되는가

1. **파이프라인이 실패하면 `exit 1`** — systemd가 실패로 기록하고 `OnFailure`가 푸시를 보낸다.
   로그에만 남기고 성공으로 끝내면 아무도 모른다(2026-09-01~03에 실제로 사흘간 그랬다).
2. **`data/.reindex_pending` 표식**이 남는다. 수집 원본은 새것인데 색인이 못 따라간 상태라는 뜻.
   다음 회차는 변경이 없어도 이 표식을 보고 **색인을 다시 시도한다.** 스스로 회복한다.
3. 실패 단계의 출력 전문은 `data/update_failures/<시각>_<단계>.log`.

## 신선도 점검이 보는 것

`python3 -m updater.check_freshness` — 원인이 아니라 **결과**를 본다. 원인별 감시는 늘 빠지는 게
생기지만, "색인이 최신이 아니다"는 어떤 원인이든 걸린다.

- `.reindex_pending`이 남아 있는가
- 수집 원본(`data/raw`)이 색인보다 최신인가
- 갱신 로그가 며칠째 조용한가 (타이머가 멈춤)
- **서비스가 색인보다 먼저 뜬 채인가** — 청크는 새것인데 서버 메모리는 옛것.
  로그에 아무 흔적도 남지 않는 종류의 실패라 시각 비교로만 잡힌다.

기준 시각은 파일 mtime이 아니라 파이프라인이 남긴 `data/.last_index_at`을 쓴다.
mtime은 `git checkout`·백업 복원에도 움직여 오탐을 낸다.

## 손으로 복구할 때

로그인이 필요 없는 단계는 따로 돌릴 수 있다.

```bash
.venv/bin/python -m chunker.build          # 재청킹
.venv/bin/python -m chunker.annex_build    # 별표 청킹
.venv/bin/python -m indexer.build_index    # 전량 재색인 (먼저 qdrant 스냅샷)
.venv/bin/python -c 'from updater.run_update import restart_mcp, setup_logging; setup_logging(); restart_mcp()'
```

전량 재색인 전에는 스냅샷을 뜬다:

```bash
curl -X POST http://127.0.0.1:6333/collections/uou_rules/snapshots
```

`history_index.json`은 감지의 기준 데이터다. 되돌렸거나 어긋났으면 다시 만든다
(로그인 불필요):

```bash
.venv/bin/python -c 'from updater.run_update import rebuild_history_index; rebuild_history_index()'
```

## 재발견하지 말아야 할 함정

- (계정으로 수집할 때) **로그인 실패는 즉시 중단한다. 재시도 금지** — 캡차·계정 잠김.
  포털 비밀번호를 바꿨으면 `.env`의 `RULE_USER_PW`도 바꿔야 한다.
- **트리에 없는 신규 제정 규정은 제목이 빈 채로 들어온다.** 일일 변경 목록도 제목을 주지 않는다.
  제목→(번호, 이름) 분해는 반드시 `crawler.fetch.split_rule_no()`를 거친다. 공백으로 쪼개면
  규정명 첫 낱말이 번호로 둔갑한다.
- **디렉터리는 SEQ 기준으로 잡는다**(`dir_for_seq`). 번호는 나중에 붙거나 바뀌지만 SEQ는 그대로다.
  이름으로 잡으면 `x_490`과 `5-1-101_490`이 동시에 생겨 같은 규정이 중복 색인된다.
- **재기동 대상을 이름으로 박아 두지 않는다.** 갱신기는 실행 중인 `uou-rule-mcp-worker@*`를 찾고,
  없으면 `uou-rule-mcp`를 재기동한다. 다른 이름으로 띄우면 새 조문이 반영되지 않는다.
- **systemd 유닛 파일에 줄 뒤쪽 주석을 붙이지 않는다** — 줄 전체가 버려지고 조용히 기본값이 된다.
- 전량 재색인(`recreate_collection`)과 증분 upsert가 겹치면 색인이 깨진다. 잠금(`.update.lock`)이
  막아 주지만, 손으로 돌릴 때는 타이머와 겹치지 않게 한다.

## 알림 설정

`.env`에 세 값이 있어야 푸시가 나간다. 없으면 로그만 남기고 조용히 넘어간다.

```
HA_URL=http://homeassistant.local:8123   # mDNS(.local)는 같은 LAN에서만 풀린다
HA_TOKEN=<장기 액세스 토큰>
HA_NOTIFY_SERVICE=mobile_app_<기기 이름>
```

`HA_NOTIFY_SERVICE`에는 **서비스 이름만** 둔다. 호출 경로는
`/api/services/notify/<이름>`이 된다.

시험 발송:

```bash
echo test > data/.reindex_pending && systemctl --user start uou-rule-freshness.service
sleep 5 && rm -f data/.reindex_pending
journalctl --user -u 'uou-rule-alert@uou-rule-freshness.service.service' -n 5 -o cat
```
