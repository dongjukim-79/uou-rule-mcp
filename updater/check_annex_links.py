"""별표 링크 점검 — 규정관리시스템이 첨부를 다시 올리면 옛 링크가 죽는다.

배경(2026-09-24 확인): 별표 링크 pdfView.do?idx=N 의 idx는 첨부파일 번호다.
담당 부서가 **개정 이력을 새로 남기지 않고** 현행본의 별표 파일만 교체하면 새 번호가
발급되고 옛 번호는 삭제된다. 3-1-23 위임전결 규정은 개정판(3491)이 그대로인데
별표 번호가 21561 → 21749로 바뀌어 있었다. 갱신 파이프라인은 개정판 번호(hseq)만
비교하므로 이를 알아채지 못하고, MCP는 죽은 링크를 계속 인용했다(339건 중 5건, 규정 3건).
예전 개정판의 첨부 번호는 살아 있다 — 죽는 것은 현행본의 교체된 파일뿐이다.

동작: 색인된 별표의 첨부 번호를 전부 열어 보고, 죽은 것이 있으면 그 규정만
run_update --refetch로 재수집·증분 재색인한 뒤 다시 확인한다.
복구 후에도 죽어 있으면 실패로 끝나 OnFailure 알림이 나간다.

판정: HTTP 상태는 살아 있든 죽었든 200이라 쓸 수 없다. 살아 있는 뷰어는
DEFAULT_URL에 실제 PDF 경로를 싣고, 죽은 번호는 빈 alert('')만 띄운다.
DEFAULT_URL이 있으면 그 PDF까지 HEAD로 확인한다.

실행: .venv/bin/python -m updater.check_annex_links [--no-repair]
"""
import argparse
import json
import logging
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin

import httpx

ROOT = Path(__file__).resolve().parent.parent
ANNEXES = ROOT / "data" / "chunks" / "annexes.jsonl"
VIEWER = "https://rule.ulsan.ac.kr/lmxsrv/print/pdfView.do?idx={idx}&type=attach"

_IDX = re.compile(r"^(\d+)_")            # links.annex_url()과 같은 규칙
_PDF = re.compile(r'DEFAULT_URL\s*=\s*"([^"]+\.pdf)"')

WORKERS = 6            # 339건이 1~2분 — 학교 사이트에 부담을 주지 않는 선
LOCK_WAIT_S = 3600     # 갱신이 돌고 있으면 끝날 때까지 기다리는 최대 시간
UNKNOWN_LIMIT = 0.2    # 응답 없음이 이 비율을 넘으면 사이트 장애로 보고 판정하지 않는다

log = logging.getLogger("annex_links")


def indexed_attachments() -> dict[str, dict]:
    """색인에 들어간 별표의 {첨부 번호: 규정 정보}."""
    out: dict[str, dict] = {}
    with ANNEXES.open(encoding="utf-8") as f:
        for line in f:
            c = json.loads(line)
            m = _IDX.match(c.get("source_file") or "")
            if m:
                out.setdefault(m.group(1), {"rule_no": c.get("rule_no"),
                                            "seq": c.get("rule_seq"),
                                            "file": c["source_file"]})
    return out


def probe(client: httpx.Client, idx: str) -> str:
    """'ok' / 'dead' / 'unknown'(네트워크 오류·비정상 응답 — 판정 보류)."""
    for _ in range(2):
        try:
            r = client.get(VIEWER.format(idx=idx))
            if r.status_code != 200:
                continue
            m = _PDF.search(r.text)
            if not m:
                return "dead"
            pdf = client.head(urljoin(str(r.url), m.group(1)))
            return "ok" if pdf.status_code == 200 else "dead"
        except httpx.HTTPError:
            continue
    return "unknown"


def check(atts: dict[str, dict]) -> tuple[dict[str, dict], list[str]]:
    """(죽은 링크 {idx: 규정 정보}, 응답 없는 idx 목록)."""
    with httpx.Client(timeout=15, follow_redirects=True) as client, \
            ThreadPoolExecutor(WORKERS) as pool:
        results = dict(zip(atts, pool.map(lambda i: probe(client, i), atts)))
    dead = {i: atts[i] for i, st in results.items() if st == "dead"}
    unknown = [i for i, st in results.items() if st == "unknown"]
    return dead, unknown


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-repair", action="store_true", help="점검만 하고 재수집하지 않는다")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    # 갱신(특히 매월 1일 02:00 전수)이 돌고 있으면 annexes.jsonl이 다시 쓰이는 중일 수 있고,
    # 복구용 --refetch도 잠금에 막힌다. 끝날 때까지 기다렸다가 본다.
    from updater.run_update import EXIT_BUSY, update_running
    waited = 0
    while update_running() and waited < LOCK_WAIT_S:
        if waited == 0:
            log.info("갱신이 실행 중 — 끝날 때까지 기다립니다(최대 %d분)", LOCK_WAIT_S // 60)
        time.sleep(30)
        waited += 30
    if update_running():
        log.warning("갱신이 %d분 넘게 끝나지 않아 오늘 점검은 건너뜁니다", LOCK_WAIT_S // 60)
        return 0

    atts = indexed_attachments()
    dead, unknown = check(atts)
    log.info("별표 링크 %d건 점검: 정상 %d · 죽음 %d · 응답 없음 %d",
             len(atts), len(atts) - len(dead) - len(unknown), len(dead), len(unknown))

    if len(unknown) > len(atts) * UNKNOWN_LIMIT:
        # 사이트가 느리거나 멈춘 날 재수집을 돌리면 로그인만 낭비하고 실패한다.
        log.error("응답 없음이 %d건 — 사이트 장애로 보고 판정을 보류합니다", len(unknown))
        return 1
    if unknown:
        log.warning("응답 없음(판정 보류): %s", ", ".join(sorted(unknown)))
    if not dead:
        return 0

    for idx, info in sorted(dead.items()):
        log.warning("  죽은 링크: %s idx=%s (%s)", info["rule_no"], idx, info["file"])
    if a.no_repair:
        return 1

    seqs = sorted({str(i["seq"]) for i in dead.values() if i.get("seq")}, key=int)
    log.info("해당 규정 재수집: SEQ %s", ",".join(seqs))
    r = subprocess.run([sys.executable, "-m", "updater.run_update", "--refetch", ",".join(seqs)],
                       cwd=ROOT)
    if r.returncode == EXIT_BUSY:
        # 기다린 뒤에 다른 갱신이 막 시작된 경우 — 실패가 아니다. 다음 회차에 고친다.
        log.warning("복구 직전에 다른 갱신이 시작돼 이번 회차는 미룹니다")
        return 0
    if r.returncode != 0:
        log.error("재수집 실패(rc=%d) — 죽은 링크가 그대로 남아 있습니다", r.returncode)
        return 1

    # 복구 확인 — 재수집한 규정이 지금 가리키는 번호만 다시 본다.
    targets = {i: v for i, v in indexed_attachments().items() if str(v.get("seq")) in seqs}
    still_dead, _ = check(targets)
    if still_dead:
        for idx, info in sorted(still_dead.items()):
            log.error("  복구 후에도 죽은 링크: %s idx=%s", info["rule_no"], idx)
        return 1
    log.info("복구 완료 — 규정 %d건, 링크 %d건 정상", len(seqs), len(targets))
    return 0


if __name__ == "__main__":
    sys.exit(main())
