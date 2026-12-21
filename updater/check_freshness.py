"""색인 신선도 점검 — 갱신이 조용히 멈춘 것을 잡아내는 마지막 그물.

멈추는 원인은 매번 다르다(로그인 실패·청킹 오류·색인 오류·디스크·타이머 정지).
원인별 감시를 아무리 붙여도 빠지는 경우가 생기므로, 여기서는 원인이 아니라
**결과가 안 나왔다는 사실 자체**를 본다.

  1. 재색인 밀림 표식(.reindex_pending)이 남아 있는가
  2. 수집 원본이 청크 산출물보다 최신인가 (색인이 원본을 못 따라감)
  3. 갱신 로그가 며칠째 조용한가 (타이머가 안 돌고 있음)
  4. 서비스가 색인보다 먼저 뜬 채로 있는가 (청크는 새것인데 메모리는 옛것)

사용법: python3 -m updater.check_freshness [--max-silent-days 2]
종료코드: 0 정상 / 1 이상 있음 — systemd OnFailure로 알림에 연결한다.
"""
import argparse
import re
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_RAW = ROOT / "data" / "raw"
CHUNKS = ROOT / "data" / "chunks" / "provisions.jsonl"
LOGFILE = ROOT / "data" / "update.log"
REINDEX_PENDING = ROOT / "data" / ".reindex_pending"
LAST_INDEX_AT = ROOT / "data" / ".last_index_at"

_TS = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")


def last_log_time() -> datetime | None:
    """update.log의 마지막 타임스탬프. 로그가 없으면 None."""
    if not LOGFILE.exists():
        return None
    for line in reversed(LOGFILE.read_text(encoding="utf-8", errors="replace").splitlines()):
        m = _TS.match(line)
        if m:
            return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
    return None


def serving_units_started_before(chunks_at: datetime) -> list[str]:
    """청크 파일보다 먼저 뜬 서비스 유닛 목록.

    서버는 청크를 메모리에 올려 두므로, 색인만 새로 만들고 재기동을 놓치면 색인은
    최신인데 답변은 옛 조문 그대로가 된다 — 로그 어디에도 흔적이 남지 않는 실패다
    (2026-09-03: 워커 이름이 바뀐 걸 갱신 파이프라인이 몰라 실제로 발생).
    """
    try:
        r = subprocess.run(["systemctl", "--user", "list-units", "--plain", "--no-legend",
                            "--state=active", "uou-rule-mcp*.service"],
                           capture_output=True, text=True, timeout=30)
        units = [ln.split()[0] for ln in r.stdout.splitlines() if ln.strip()]
    except (OSError, subprocess.SubprocessError):
        return []

    stale = []
    for u in units:
        try:
            r = subprocess.run(["systemctl", "--user", "show", u,
                                "-p", "ActiveEnterTimestamp", "--value"],
                               capture_output=True, text=True, timeout=20)
            ts = (r.stdout or "").strip()
            if not ts:
                continue
            # 예: 'Thu 2026-09-03 08:57:27 KST'
            started = datetime.strptime(" ".join(ts.split()[1:3]), "%Y-%m-%d %H:%M:%S")
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            continue
        if started < chunks_at:
            stale.append(f"{u} (기동 {started:%m-%d %H:%M})")
    return stale


def check(max_silent_days: int) -> list[str]:
    problems = []

    if REINDEX_PENDING.exists():
        since = REINDEX_PENDING.read_text(encoding="utf-8").strip()
        problems.append(f"재색인이 밀려 있습니다 (표식 생성: {since})")

    if not CHUNKS.exists():
        problems.append(f"청크 산출물이 없습니다: {CHUNKS}")
    else:
        # 파이프라인이 남긴 성공 시각을 우선 쓴다. 파일 mtime은 git·백업 복원에도
        # 움직여서, 내용이 그대로인데 "색인이 새것"이라고 오해하게 만든다.
        chunks_at = datetime.fromtimestamp(CHUNKS.stat().st_mtime)
        if LAST_INDEX_AT.exists():
            try:
                chunks_at = datetime.fromisoformat(
                    LAST_INDEX_AT.read_text(encoding="utf-8").strip())
            except ValueError:
                pass
        metas = list(DATA_RAW.glob("*/meta.json"))
        if metas:
            newest = max(metas, key=lambda p: p.stat().st_mtime)
            raw_at = datetime.fromtimestamp(newest.stat().st_mtime)
            # 청킹은 수집 직후에 이어 돌므로 정상이면 청크가 더 새롭다. 시계 오차·동시성
            # 여유로 1시간을 둔다.
            if raw_at > chunks_at + timedelta(hours=1):
                problems.append(
                    f"수집 원본이 색인보다 최신입니다 — 원본 {raw_at:%Y-%m-%d %H:%M}"
                    f"({newest.parent.name}) > 청크 {chunks_at:%Y-%m-%d %H:%M}")

        for u in serving_units_started_before(chunks_at):
            problems.append(f"서비스가 색인보다 먼저 떴습니다 — 재기동 필요: {u}")

    last = last_log_time()
    if last is None:
        problems.append("갱신 로그가 없습니다 — 갱신이 한 번도 돌지 않았습니다")
    else:
        silent = datetime.now() - last
        if silent > timedelta(days=max_silent_days):
            problems.append(
                f"갱신이 {silent.days}일째 돌지 않았습니다 (마지막 {last:%Y-%m-%d %H:%M})")

    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-silent-days", type=int, default=2,
                    help="이 일수 넘게 갱신 로그가 없으면 이상으로 본다 (기본 2)")
    a = ap.parse_args()

    problems = check(a.max_silent_days)
    if not problems:
        print("정상 — 색인이 최신입니다.")
        return 0
    print("규정 색인 이상:")
    for p in problems:
        print(f"  · {p}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
