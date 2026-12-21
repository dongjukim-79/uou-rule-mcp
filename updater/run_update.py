"""자동 갱신 파이프라인 (3090에서 systemd timer로 실행).

흐름: 로그인 → 변경 감지 → (변경분 재수집) → 재청킹 → 증분 재색인 → MCP 재기동
변경도 시행일 도래도 없으면 아무 것도 하지 않고 한 줄만 남긴다.

사용법:
  python3 -m updater.run_update                # 매일: 최신 목록만 확인
  python3 -m updater.run_update --full         # 월 1회: 전수 열거로 누락까지 점검
  python3 -m updater.run_update --dry-run      # 감지만 하고 변경은 적용하지 않음

로그: data/update.log (systemd journal에도 남음)
"""
import argparse
import json
import logging
import fcntl
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from crawler.config import DATA_RAW, load_env
from crawler.fetch import fetch_rule, split_rule_no
from crawler.http_client import Http
from crawler.login import LoginError, login_if_configured

from .check_content_drift import MassDrift, apply_drift, find_drift, public_fetcher
from .detect import SiteReadError, detect, local_index

ROOT = Path(__file__).resolve().parent.parent
LOGFILE = ROOT / "data" / "update.log"
HISTORY_INDEX = ROOT / "data" / "history_index.json"
FAILDIR = ROOT / "data" / "update_failures"   # 실패 단계의 출력 전문
LOCKFILE = ROOT / "data" / ".update.lock"
# 원본(data/raw)은 갱신됐는데 색인이 아직 못 따라간 상태를 남겨 두는 표식.
# 이게 없으면 다음 회차가 "변경 없음"으로 그냥 돌아가 색인이 영구히 뒤처진다
# (2026-09-03: 재청킹이 죽은 뒤 history_index만 갱신돼 스스로 낫지 못했다).
REINDEX_PENDING = ROOT / "data" / ".reindex_pending"
# 마지막으로 색인이 성공한 시각. 청크 파일의 mtime을 쓰면 git checkout·백업 복원처럼
# 내용과 무관한 조작에도 시각이 움직여 오탐이 난다(2026-09-03 실제로 겪음).
LAST_INDEX_AT = ROOT / "data" / ".last_index_at"

log = logging.getLogger("update")


def setup_logging():
    LOGFILE.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(LOGFILE, encoding="utf-8")],
    )


def acquire_lock():
    """갱신을 한 번에 하나만 돌게 한다. 잡으면 열린 파일 객체, 못 잡으면 None.

    두 타이머(매일 00:30 / 매월 1일 02:00)는 별개 유닛이라 systemd가 겹침을 막지 않는다.
    실제로 겹치는 경로가 둘 있다(2026-08-08 3090 점검):
    1. **재부팅 몰아치기** — `Persistent=true`라 매월 1일에 장비가 꺼져 있었으면
       부팅 직후 두 타이머가 놓친 실행을 거의 동시에 발동한다. 이 장비는 재부팅이 잦다.
    2. daily 실행이 길어져 02:00을 넘길 때.

    겹치면 `--full`의 전량 재색인(recreate_collection: 컬렉션을 지웠다 다시 만든다)과
    daily의 upsert가 같은 컬렉션에서 만나 **색인이 깨진다.** 무인 실행이라 아무도 못 본다.

    파일 객체를 반환해 호출자가 붙들고 있어야 한다 — 닫히면 잠금도 풀린다.
    """
    LOCKFILE.parent.mkdir(parents=True, exist_ok=True)
    f = open(LOCKFILE, "w")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    f.write(f"{os.getpid()} {datetime.now():%Y-%m-%d %H:%M:%S}\n")
    f.flush()
    return f


def run(cmd: list[str], desc: str) -> bool:
    """하위 단계 실행. 성공하면 요약 3줄, **실패하면 전문을 파일로 남긴다.**

    무인 실행(타이머)에서는 사람이 화면을 보고 있지 않다. 마지막 3줄만 남기면
    재색인처럼 긴 단계가 실패했을 때 원인 줄이 잘려 나가 추적이 막힌다.
    """
    log.info("실행: %s", desc)
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    out = ((r.stdout or "") + ("\n" + r.stderr if r.stderr else "")).strip()

    if r.returncode == 0:
        for line in out.splitlines()[-3:]:
            log.info("  %s", line)
        return True

    FAILDIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    name = "".join(c if c.isalnum() else "_" for c in desc)[:40]
    p = FAILDIR / f"{stamp}_{name}.log"
    p.write_text(f"$ {' '.join(cmd)}\nrc={r.returncode}\n\n{out}\n", encoding="utf-8")
    log.error("실패(%s): rc=%d — 전문: %s", desc, r.returncode, p)
    for line in out.splitlines()[-30:]:     # 로그에도 넉넉히 남긴다
        log.error("  %s", line)
    return False


def refetch(http: Http, changed: list[dict]) -> list[dict]:
    """변경된 규정만 재수집(연혁 포함). 실패해도 나머지는 계속."""
    local = local_index()
    by_seq = {v["seq"]: (rule_no, v) for rule_no, v in local.items()}
    done = []
    for c in changed:
        seq = c["seq"]
        rule_no, v = by_seq.get(seq, (None, {}))
        rule = {"seq": seq, "hseq": c["new_hseq"],
                "title": v.get("title", ""), "repealed": v.get("repealed", False),
                "type_code": "", "path": v.get("path", [])}
        try:
            res = fetch_rule(http, rule, DATA_RAW, with_files=True, with_history=True)
            log.info("  재수집 %s SEQ=%s → %s (%d자, 첨부 %d, 연혁 %d)",
                     rule_no or "신규", seq, res.get("dir"), res.get("chars", 0),
                     res.get("attachments", 0), res.get("history_fetched", 0))
            done.append(res)
        except Exception as e:
            log.error("  재수집 실패 SEQ=%s: %s", seq, e)
    return done


# --refetch가 다른 갱신에 막혔을 때의 종료 코드(sysexits EX_TEMPFAIL — "나중에 다시").
# 타이머 실행(daily/full)은 겹치면 조용히 건너뛰는 게 맞지만, --refetch를 부른 별표 점검은
# 성공(0)과 구별해야 재확인에서 거짓 실패 알림을 내지 않는다.
EXIT_BUSY = 75


def update_running() -> bool:
    """다른 갱신이 잠금을 쥐고 있나. 점검 쪽(별표 링크·10분 점검)이 갱신 중 판정을 피하려고 쓴다.
    전수 점검은 컬렉션을 지웠다 다시 만들므로 그동안의 검색 실패는 장애가 아니다."""
    LOCKFILE.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCKFILE, "a") as f:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        return False


def forced_changes(spec: str, reason: str = "재수집 요청(첨부 재게시)") -> dict:
    """--refetch 대상을 detect() 결과와 같은 모양으로 만든다.

    개정판은 그대로 두고(현행 hseq) 다시 받는다. 규정관리시스템은 개정 이력 없이
    현행본의 별표 파일만 교체하기도 하는데, 그러면 첨부 번호가 새로 발급되고 옛 번호는
    삭제된다 — hseq만 비교하는 detect()로는 잡히지 않는다(2026-09-24, check_annex_links 참고).
    SEQ(숫자)와 규정 번호("3-1-23") 둘 다 받는다.
    """
    local = local_index()
    by_seq = {v["seq"]: (rule_no, v) for rule_no, v in local.items()}
    changed = []
    for tok in (t.strip() for t in spec.split(",") if t.strip()):
        if tok.isdigit():
            rule_no, v = by_seq.get(int(tok), (None, None))
        else:
            rule_no, v = tok, local.get(tok)
        if not v:
            log.error("--refetch: 로컬 색인에 없는 규정 %s — 건너뜀", tok)
            continue
        changed.append({"rule_no": rule_no, "seq": v["seq"], "old_hseq": v["current_hseq"],
                        "new_hseq": v["current_hseq"], "reason": reason})
    return {"changed": changed, "effective_today": [], "mode": "refetch",
            "checked": len(changed)}


def content_drift(apply: bool = True) -> list[int]:
    """개정 이력 없이 고쳐진 본문을 찾아 로컬 파일에 반영하고 해당 규정 SEQ를 돌려준다.

    detect()는 hseq만 비교하므로 같은 개정판의 본문 수정을 못 잡는다
    (2026-09-24: 3-1-1 직제 규정 3488판 제16조 "정보통신원"→"AI혁신원"). 자세한 근거와
    안전장치는 updater/check_content_drift.py. 너무 많이 다르면 MassDrift를 올린다.
    """
    get_html, close = public_fetcher()
    try:
        drift, n, unknown = find_drift(get_html, workers=4)
    finally:
        close()
    log.info("본문 점검: %d개 판 — 다름 %d · 판정 보류 %d", n, len(drift), unknown)
    for d in drift:
        log.info("  다름: %s hseq=%s (%s)", d["dir"], d["hseq"], d["role"])
    if apply:
        apply_drift(drift)
    return sorted({d["seq"] for d in drift})


def restart_mcp() -> bool:
    """서버는 청크 파일을 메모리에 올려두므로 재기동해야 새 조문이 반영된다.

    무엇을 재기동할지는 systemd에 물어서 정한다. 2026-09-02에 단일 서비스에서 워커
    인스턴스 4개로 바뀌었는데 여기만 옛 유닛 이름(uou-rule-mcp)을 계속 재기동하고 있었다.
    그 결과 새 색인이 만들어져도 서비스는 옛 조문을 그대로 물고 있었다(2026-09-03 확인).
    이름을 박아 두면 구성이 바뀔 때마다 같은 일이 반복되므로 실행 중인 것을 찾아 쓴다.

    워커를 하나씩 돌려 무중단으로 교체한다(예열 확인 후 다음 대).
    """
    r = subprocess.run(["systemctl", "--user", "list-units", "--plain", "--no-legend",
                        "--state=active", "uou-rule-mcp-worker@*.service"],
                       capture_output=True, text=True, timeout=30)
    units = [ln.split()[0] for ln in r.stdout.splitlines() if ln.strip()]
    if not units:
        units = ["uou-rule-mcp.service"]  # 워커 다중화 이전 구성
        log.warning("실행 중인 워커가 없어 단일 서비스(%s)를 재기동합니다", units[0])
    # 한 대씩 돌리고 예열(검색 모델 로딩)이 끝난 걸 확인한 뒤 다음 대로 넘어간다.
    # 예전에는 4대를 연달아 재기동해 몇십 초 동안 모든 워커가 예열 중이었고, 한 대가
    # 기동에 실패해도 다음 대를 계속 내렸다. 실패하면 거기서 멈춰 나머지는 살려 둔다.
    for u in units:
        since = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if not run(["systemctl", "--user", "restart", u], f"MCP 재기동({u})"):
            return False
        state = wait_warm(u, since)
        if state != "ok":
            log.error("  %s 예열 실패(%s) — 나머지 워커는 재기동하지 않습니다", u, state)
            return False
        log.info("  %s 예열 완료", u)
    return True


def borrow_worker_gpu() -> str | None:
    """임베딩 동안 워커 한 대를 내려 GPU 메모리(약 2.5GB)를 비운다. 내린 유닛 이름을 돌려준다.

    GPU를 검색 워커 여러 대와 다른 서비스가 나눠 쓰면 여유가 부족해 bge-m3 적재가 OOM으로
    실패할 수 있다(2026-10-19 실제 사고). 나머지 워커가 요청을 받으므로 서비스는 끊기지 않는다.
    워커가 한 대뿐이면 내리지 않는다. 쿠버네티스처럼 systemd가 없으면 건너뛴다.
    """
    if not shutil.which("systemctl"):
        return None
    r = subprocess.run(["systemctl", "--user", "list-units", "--plain", "--no-legend",
                        "--state=active", "uou-rule-mcp-worker@*.service"],
                       capture_output=True, text=True, timeout=30)
    units = sorted(ln.split()[0] for ln in r.stdout.splitlines() if ln.strip())
    if len(units) < 2:
        return None
    u = units[-1]
    if not run(["systemctl", "--user", "stop", u], f"GPU 확보 — 워커 일시 정지({u})"):
        return None
    return u


def return_worker(u: str) -> bool:
    since = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not run(["systemctl", "--user", "start", u], f"워커 복귀({u})"):
        return False
    state = wait_warm(u, since)
    if state != "ok":
        log.error("  %s 복귀 후 예열 실패(%s)", u, state)
        return False
    return True


WARM_MARK = "Searcher 준비 완료"   # mcp_server/server.py 예열 스레드가 남기는 로그
WARM_TIMEOUT_S = 180


def wait_warm(unit: str, since: str) -> str:
    """재기동 뒤 예열 완료를 저널에서 기다린다. 'ok' / 'traceback' / 'timeout'."""
    deadline = time.time() + WARM_TIMEOUT_S
    while time.time() < deadline:
        r = subprocess.run(["journalctl", "--user", "-u", unit, "--since", since, "-o", "cat",
                            "--no-pager"], capture_output=True, text=True, timeout=30)
        if WARM_MARK in r.stdout:
            return "ok"
        if "Traceback" in r.stdout:
            return "traceback"
        time.sleep(3)
    return "timeout"


def rebuild_history_index():
    """meta.json들로 history_index.json 재생성(감지 기준 데이터)."""
    out = {}
    for p in sorted(DATA_RAW.glob("*/meta.json")):
        m = json.loads(p.read_text(encoding="utf-8"))
        # 제목 없는 규정도 반드시 넣는다. 빼면 detect가 매일 '신규'로 다시 보고하고
        # 그때마다 전량 재색인이 걸린다(2026-09-03 확인). x_{SEQ}가 임시 번호가 된다.
        rule_no, _ = split_rule_no(m.get("title", ""), m["seq"])
        out[rule_no] = {"seq": m["seq"], "title": m["title"],
                        "repealed": m.get("repealed", False), "path": m.get("path", []),
                        "current_hseq": m["hseq"], "history": m.get("history", [])}
    HISTORY_INDEX.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    log.info("history_index 갱신: 규정 %d건", len(out))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="전수 열거 점검(월 1회)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-restart", action="store_true", help="MCP 재기동 생략")
    ap.add_argument("--refetch", metavar="SEQ|규정번호[,...]",
                    help="변경 감지 없이 지정 규정만 현행본으로 재수집·증분 재색인")
    a = ap.parse_args()
    setup_logging()

    # 로그인보다 먼저 잡는다 — 겹쳤을 때 로그인 시도를 낭비하면 안 된다(캡차 위험).
    lock = acquire_lock()
    if lock is None:
        log.warning("다른 갱신이 실행 중 — 이번 회차는 건너뜁니다 (%s)",
                    "refetch" if a.refetch else "full" if a.full else "daily")
        if a.refetch:
            sys.exit(EXIT_BUSY)
        return

    env = load_env()
    http = Http()
    try:
        login_if_configured(http, env)
    except LoginError as e:
        log.error("로그인 실패 — 중단: %s", e)
        sys.exit(2)

    if a.refetch:
        res = forced_changes(a.refetch)
        if not res["changed"]:
            log.error("--refetch: 유효한 대상이 없습니다 (%s)", a.refetch)
            sys.exit(2)
    else:
        try:
            res = detect(http, full=a.full)
        except SiteReadError as e:
            log.error("변경 감지 실패 — %s", e)
            sys.exit(1)

    drift_error = None
    if a.full:
        try:
            known = {c["seq"] for c in res["changed"]}
            extra = [str(s) for s in content_drift(apply=not a.dry_run) if s not in known]
            if extra:
                res["changed"] += forced_changes(",".join(extra), "본문 무개정 수정")["changed"]
        except MassDrift as e:
            # 반영은 건너뛰되 나머지 전수 점검은 계속한다. 끝에서 실패로 알린다.
            drift_error = str(e)
            log.error("본문 점검 중단: %s", e)
    n_changed, n_eff = len(res["changed"]), len(res["effective_today"])
    pending = REINDEX_PENDING.exists()
    if not n_changed and not n_eff and not pending:
        log.info("변경 없음 (%s 모드, %d건 확인)", res["mode"], res["checked"])
        if drift_error:
            sys.exit(1)
        return
    if pending:
        log.warning("지난 회차의 재색인이 밀려 있습니다 — 변경 유무와 무관하게 다시 시도합니다")
    log.info("변경 %d건, 오늘 시행 도래 %d건", n_changed, n_eff)
    for c in res["changed"]:
        log.info("  변경: %s SEQ=%s %s → %s (%s)",
                 c["rule_no"], c["seq"], c["old_hseq"], c["new_hseq"], c["reason"])
    for r in res["effective_today"]:
        log.info("  시행 도래: %s", r)

    if a.dry_run:
        log.info("dry-run — 여기서 종료")
        return

    if n_changed:
        refetch(http, res["changed"])
        rebuild_history_index()

    # 여기서부터 원본이 색인보다 앞선다. 끝까지 성공했을 때만 지운다.
    REINDEX_PENDING.write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")

    # 재청킹 → 재색인 (시행일 도래만 있어도 재청킹은 필요)
    ok = run([sys.executable, "-m", "chunker.build"], "재청킹")
    if ok:
        # 별표 HWP → md. 이 단계가 없으면 새로 붙은 별표가 조용히 색인에서 빠진다
        # (annex_build는 md를 읽기만 한다). kordoc이 없으면 경고만 남기고 넘어간다.
        ok = run([sys.executable, "-m", "updater.convert_annexes"], "별표 변환")
    if ok:
        ok = run([sys.executable, "-m", "chunker.annex_build"], "별표 청킹")
    if ok:
        # 영향 규정이 특정되면 증분 색인(서비스 중단 없음), 아니면 전량 재색인
        touched = sorted({c["rule_no"] for c in res["changed"] if c["rule_no"]}
                         | set(res["effective_today"]))
        new_rules = [c for c in res["changed"] if not c["rule_no"]]
        borrowed = borrow_worker_gpu()
        try:
            if touched and not new_rules and not a.full:
                ok = run([sys.executable, "-m", "indexer.build_index",
                          "--rules", ",".join(touched)], f"증분 재색인({len(touched)}개 규정)")
            else:
                ok = run([sys.executable, "-m", "indexer.build_index"], "전량 재색인")
        finally:
            # 색인이 실패해도 워커는 반드시 되돌린다. restart_mcp는 실행 중인 워커만 돌리므로
            # 여기서 올리지 않으면 내린 한 대가 영영 빠진다.
            if borrowed and not return_worker(borrowed):
                ok = False
    # 색인이 끝난 시각 — 워커 재기동 **전에** 잡는다. 신선도 점검은 "워커 기동 < 이 시각"이면
    # 옛 색인을 물고 있다고 본다. 재기동이 끝난 뒤의 시각을 쓰면, 한 대씩 예열하며 도는
    # 동안(약 40초) 먼저 재기동된 워커가 전부 "색인보다 먼저 떴다"로 잡힌다
    # (2026-10-01 월간 전수 뒤 10/1·10/2 09시 거짓 경보).
    index_done_at = datetime.now()
    if ok and not a.no_restart:
        ok = restart_mcp()

    if not ok:
        # 실패를 종료코드로 드러낸다. 로그에만 남기면 systemd가 성공으로 보고하고
        # 아무도 모르는 채 색인이 멈춘다 — 2026-09-01~03 사흘간 실제로 그랬다.
        log.error("갱신 실패 — 색인이 갱신되지 않았습니다. 표식(%s)을 남겨 다음 회차에 재시도합니다",
                  REINDEX_PENDING.name)
        sys.exit(1)

    LAST_INDEX_AT.write_text(index_done_at.isoformat(timespec="seconds"), encoding="utf-8")
    REINDEX_PENDING.unlink(missing_ok=True)
    log.info("갱신 완료 (%s)", datetime.now().strftime("%Y-%m-%d %H:%M"))
    if drift_error:
        log.error("갱신은 끝났지만 본문 점검은 반영하지 못했습니다 — 사람 확인 필요")
        sys.exit(1)


if __name__ == "__main__":
    main()
