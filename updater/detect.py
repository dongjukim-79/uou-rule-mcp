"""변경 감지 — 개정일 검색 목록과 로컬 인덱스를 대조 (요청 1~2회, 1초 내외).

두 종류의 변경을 잡는다.
  1) 신규 제·개정: 사이트의 (SEQ → 최신 hseq)가 로컬과 다르거나 로컬에 없는 규정
  2) 시행일 도래: 로컬이 이미 받아둔 연혁 중 오늘부터 시행되는 본이 있는 경우
     (규정관리시스템은 시행 전 개정본을 미리 올리기도 한다 — "[시행예정]" 표시 기능 존재.
      이 경우 본문은 이미 로컬에 있으므로 재수집 없이 재청킹만 하면 된다.)

빠른 감지는 개정일 검색 첫 N페이지만 본다(최신순). 월 1회 전수 점검은 --full로.
"""
import argparse
import json
import logging
from datetime import date
from pathlib import Path

from crawler.config import load_env
from crawler.http_client import Http
from crawler.login import login_if_configured
from crawler.tree import _paged_readlaw, enumerate_current
from crawler.config import URL_DATE_SEARCH

ROOT = Path(__file__).resolve().parent.parent
HISTORY_INDEX = ROOT / "data" / "history_index.json"

log = logging.getLogger("detect")


def site_recent(http: Http, pages: int = 2) -> dict[int, int]:
    """개정일 검색 최신 N페이지에서 {seq: hseq}. 페이지당 10건."""
    found: dict[int, int] = {}
    for page in range(1, pages + 1):
        r = http.post_xhr(URL_DATE_SEARCH, {"SEARCH_DATE": "1", "PAGE": page})
        import re
        for seq, hseq in re.findall(
                r"lawFullView\.do\?SEQ=(\d+)&(?:amp;)?SEQ_HISTORY=(\d+)", r.text):
            found.setdefault(int(seq), int(hseq))
    return found


def local_index() -> dict:
    if not HISTORY_INDEX.exists():
        return {}
    return json.loads(HISTORY_INDEX.read_text(encoding="utf-8"))


class SiteReadError(RuntimeError):
    """사이트 목록을 읽지 못했다 — 구조 변경·점검 페이지 등. '변경 없음'으로 넘기면 안 된다."""


# 전수 열거가 로컬 규정 수의 이 비율에 못 미치면 목록을 제대로 못 읽은 것으로 본다
FULL_MIN_RATIO = 0.5


def detect(http: Http, full: bool = False, today: str | None = None) -> dict:
    """변경 감지 결과.
    {changed: [{rule_no, seq, old_hseq, new_hseq, reason}], effective_today: [rule_no...]}"""
    today = today or date.today().strftime("%Y%m%d")
    local = local_index()
    by_seq = {v["seq"]: (rule_no, v) for rule_no, v in local.items()}

    if full:
        rules = enumerate_current(http)
        site = {r["seq"]: r["hseq"] for r in rules if r.get("hseq")}
        log.info("전수 열거: %d건", len(site))
    else:
        site = site_recent(http)
        log.info("최신 목록 %d건 확인", len(site))

    # 목록을 하나도 못 읽으면 "변경 없음"과 구별되지 않는다. 사이트 화면이 바뀌어 정규식이
    # 빗나가면 매일 조용히 "변경 없음"이 찍히고 옛 조문을 계속 답하게 된다(2026-09-01~03
    # 사흘 정체와 같은 부류). 실패로 드러내 OnFailure 알림을 받는다.
    if not site:
        raise SiteReadError(f"사이트 목록에서 규정을 하나도 읽지 못했습니다({'전수' if full else '최신'} 모드)"
                            " — 사이트 구조 변경이나 점검 페이지를 의심합니다")
    if full and local and len(site) < len(local) * FULL_MIN_RATIO:
        raise SiteReadError(f"전수 열거가 {len(site)}건뿐입니다(로컬 {len(local)}건) — 목록을 일부만 읽은 것으로 보고"
                            " 폐지·신규 판단을 하지 않습니다")

    changed = []
    for seq, hseq in site.items():
        entry = by_seq.get(seq)
        if entry is None:
            changed.append({"rule_no": None, "seq": seq, "old_hseq": None,
                            "new_hseq": hseq, "reason": "신규 규정"})
            continue
        rule_no, v = entry
        if v.get("current_hseq") != hseq:
            changed.append({"rule_no": rule_no, "seq": seq,
                            "old_hseq": v.get("current_hseq"), "new_hseq": hseq,
                            "reason": "개정"})

    # 시행일 도래: 로컬 연혁에 '오늘' 시행되는 본이 있으면 재청킹 필요
    effective_today = []
    for rule_no, v in local.items():
        if v.get("repealed"):
            continue
        if any(h.get("date") == today for h in v.get("history", [])):
            effective_today.append(rule_no)

    if full:  # 전수 모드에서만 유의미한 누락 점검
        missing = sorted(set(by_seq) - set(site))
        if missing:
            log.warning("사이트 목록에 없는 로컬 규정 %d건(폐지 추정): %s",
                        len(missing), missing[:10])

    return {"today": today, "mode": "full" if full else "recent",
            "checked": len(site), "changed": changed,
            "effective_today": effective_today}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="전수 열거로 점검(월 1회)")
    ap.add_argument("--json", action="store_true", help="결과를 JSON으로 출력")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    env = load_env()
    http = Http()
    login_if_configured(http, env)
    res = detect(http, full=a.full)
    if a.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        log.info("변경 %d건, 오늘 시행 %d건",
                 len(res["changed"]), len(res["effective_today"]))
        for c in res["changed"]:
            log.info("  %s SEQ=%s %s → %s (%s)", c["rule_no"], c["seq"],
                     c["old_hseq"], c["new_hseq"], c["reason"])


if __name__ == "__main__":
    main()
