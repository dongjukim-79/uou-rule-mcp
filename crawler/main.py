"""전체 수집 파이프라인.

사용법:
  python -m crawler.main --enumerate-only          # 열거·수량 검증만
  python -m crawler.main --pilot 5                 # 파일럿 5건 (view.html 포함 저장)
  python -m crawler.main --full                    # 전체 수집
  python -m crawler.main --full --no-files         # 파일 다운로드 생략

산출물: data/raw/... + data/rules_index.json + data/collect_report.json
"""
import argparse
import json
import logging
import sys
from datetime import datetime, timezone

from .config import DATA_DIR, DATA_RAW, EXPECT_CURRENT, EXPECT_FORMS, load_env
from .http_client import Http
from .login import LoginError, login_if_configured
from .tree import enumerate_current, list_by_date
from .fetch import fetch_rule

log = logging.getLogger("crawler")


def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(DATA_DIR / "crawl.log", encoding="utf-8"),
        ],
    )


def do_enumerate(http: Http) -> list[dict]:
    rules = enumerate_current(http)
    with_hseq = [r for r in rules if r.get("hseq")]
    log.info("열거 완료: 총 %d건, hseq 확보 %d건 (기대 현행 %d건)",
             len(rules), len(with_hseq), EXPECT_CURRENT)

    # 교차검증: 개정일 검색 경로
    dated = list_by_date(http)
    log.info("개정일 검색 교차검증: %d건 (기대 %d건)", len(dated), EXPECT_CURRENT)
    only_tree = {r["seq"] for r in with_hseq} - set(dated)
    only_date = set(dated) - {r["seq"] for r in with_hseq}
    if only_tree:
        log.warning("트리에만 있음(%d): %s", len(only_tree), sorted(only_tree)[:20])
    if only_date:
        log.warning("개정일 검색에만 있음(%d): %s", len(only_date), sorted(only_date)[:20])

    index_path = DATA_DIR / "rules_index.json"
    index_path.write_text(json.dumps({
        "enumerated_at": datetime.now(timezone.utc).isoformat(),
        "total": len(rules),
        "with_hseq": len(with_hseq),
        "cross_check_date_search": len(dated),
        "only_in_tree": sorted(only_tree),
        "only_in_date_search": sorted(only_date),
        "rules": rules,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("색인 저장: %s", index_path)
    return rules


def do_fetch(http: Http, rules: list[dict], limit: int | None,
             with_files: bool, with_history: bool) -> list[dict]:
    targets = [r for r in rules if r.get("hseq")]
    if limit:
        targets = targets[:limit]
    results = []
    for i, rule in enumerate(targets, 1):
        log.info("[%d/%d] SEQ=%s %s", i, len(targets), rule["seq"], rule.get("title", ""))
        try:
            results.append(fetch_rule(http, rule, DATA_RAW,
                                      with_files=with_files, with_history=with_history))
        except Exception as e:
            log.error("수집 실패 SEQ=%s: %s", rule["seq"], e)
            results.append({"seq": rule["seq"], "ok": False, "error": str(e)})
    return results


def report(rules: list[dict], results: list[dict]):
    ok = [r for r in results if r.get("ok")]
    bad = [r for r in results if not r.get("ok")]
    total_att = sum(r.get("attachments", 0) for r in results)
    repealed = sum(1 for r in rules if r.get("repealed"))
    rep = {
        "reported_at": datetime.now(timezone.utc).isoformat(),
        "enumerated": len(rules),
        "enumerated_repealed": repealed,
        "enumerated_active": len(rules) - repealed,
        "expected_current": EXPECT_CURRENT,
        "fetched_ok": len(ok),
        "fetched_fail": len(bad),
        "failures": bad,
        "attachments_downloaded": total_att,
        "history_entries_total": sum(r.get("history_entries", 0) for r in results),
        "history_fetched_total": sum(r.get("history_fetched", 0) for r in results),
        "expected_forms_note": f"별지서식 기대 {EXPECT_FORMS}건 — 전문 HWP/PDF 포함 수치이므로 파싱 후 대조 필요",
    }
    p = DATA_DIR / "collect_report.json"
    p.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("무결성 리포트: 수집 %d/%d 성공, 실패 %d, 첨부 %d개 → %s",
             len(ok), len(rules), len(bad), total_att, p)


def main(argv=None):
    ap = argparse.ArgumentParser(description="울산대 규정 크롤러 (Phase 1)")
    ap.add_argument("--login-only", action="store_true", help="로그인 검증만 하고 종료")
    ap.add_argument("--enumerate-only", action="store_true")
    ap.add_argument("--pilot", type=int, metavar="N", help="파일럿 N건만 수집(view.html 저장)")
    ap.add_argument("--full", action="store_true", help="전체 수집")
    ap.add_argument("--no-files", action="store_true", help="HWP/PDF 다운로드 생략")
    ap.add_argument("--with-history", action="store_true",
                    help="연혁 전문도 다운로드(약 3,300건 — 1시간 내외 추가)")
    args = ap.parse_args(argv)

    if not (args.login_only or args.enumerate_only or args.pilot or args.full):
        ap.error("--login-only / --enumerate-only / --pilot N / --full 중 하나를 지정하세요")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DATA_RAW.mkdir(parents=True, exist_ok=True)
    setup_logging()

    env = load_env()
    http = Http()
    try:
        logged_in = login_if_configured(http, env)
    except LoginError as e:
        log.error("%s", e)
        sys.exit(2)
    if args.login_only:
        if not logged_in:
            log.error("--login-only: RULE_USER_ID·RULE_USER_PW가 없습니다")
            sys.exit(2)
        return

    rules = do_enumerate(http)
    if args.enumerate_only:
        return

    limit = args.pilot if args.pilot else None
    results = do_fetch(http, rules, limit,
                       with_files=not args.no_files,
                       with_history=args.with_history)
    report(rules, results)


if __name__ == "__main__":
    main()
