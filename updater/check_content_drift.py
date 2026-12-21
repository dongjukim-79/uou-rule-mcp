"""현행본 본문 변경 점검 — 개정 이력 없이 고쳐진 본문을 찾는다.

배경(2026-09-24 확인): 규정관리시스템은 개정판 번호(hseq)를 그대로 둔 채 본문을
고치기도 한다. 3-1-1 직제 규정 3488판(9/1 시행)은 9/2 수집 때 제16조 부속기관이
"정보통신원"이었는데, 같은 3488판이 지금은 "AI혁신원"이다. 갱신 파이프라인은
hseq만 비교하므로 이런 수정을 못 잡는다. 이번엔 별표 링크 복구로 그 규정을 다시
받다가 우연히 드러났다.

방법: 사이트의 같은 개정판을 다시 받아 **청커가 실제로 쓰는 내용**(chunker.html_parse:
조문·부칙·별표 목록)으로 지문을 내고 로컬 파일과 비교한다. HTML을 통째로 비교하면
화면 요소 변화에도 경보가 난다.

규정마다 비교하는 판:
  - 지금 답변에 쓰이는 판(chunker.build.select_version과 같은 규칙) — 가장 중요
  - 최근 수집판(content.html)
  - 시행 예정판(history/의 시행일이 오늘 이후인 파일) — 사이트는 시행 전 개정판을
    미리 올려 둔다(2026-09-24: 3건이 10/19판을 선게시). 시행일 전에 고쳐졌는데
    놓치면 시행일에 옛 본문으로 바뀐다.

반영: 다른 판이 있으면 로컬 파일을 새 본문으로 덮어쓴다. 연혁 파일은 재수집
(fetch_history)이 이미 있는 파일을 다시 받지 않기 때문에 여기서 직접 써야 한다.
그 뒤 해당 규정을 재수집·재색인하는 것은 호출하는 쪽(run_update)이 한다.

안전장치:
  - 사이트 응답에서 조문을 하나도 못 읽으면 판정 보류(점검 중 페이지·오류 페이지)
  - 한꺼번에 30% 넘게 다르면 사이트 형식이나 파서가 바뀐 것으로 보고 반영하지
    않는다 — 그 상태로 전량 덮어쓰면 색인 전체가 망가질 수 있다.

실행(점검만, 비로그인): .venv/bin/python -m updater.check_content_drift
월 1회 전수 점검(run_update --full)도 같은 비로그인 병렬 방식으로 find_drift()를 부르고,
다른 판이 있으면 로컬에 반영한 뒤 해당 규정을 재수집·재색인한다.
"""
import argparse
import hashlib
import json
import logging
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from chunker.build import select_version      # noqa: E402
from chunker.html_parse import parse_content  # noqa: E402

DATA_RAW = ROOT / "data" / "raw"
URL_CONTENT = "https://rule.ulsan.ac.kr/lmxsrv/law/lawFullContent.do"
MASS_DRIFT_LIMIT = 0.3

log = logging.getLogger("content_drift")


class MassDrift(RuntimeError):
    """너무 많은 규정이 한꺼번에 달라 보인다 — 반영하지 않고 사람을 부른다."""


def _norm(s: str | None) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def fingerprint(html: str) -> str | None:
    """청커가 쓰는 내용의 지문. 조문을 하나도 못 읽으면 None(판정 불가)."""
    p = parse_content(html)
    if not p["articles"]:
        return None
    parts = [f"A|{_norm(a.get('head'))}|" + "\n".join(_norm(x) for x in a["lines"])
             for a in p["articles"]]
    parts += [f"D|{_norm(d['header'])}|" + "\n".join(_norm(x) for x in d["lines"])
              for d in p["addenda"]]
    parts += [f"X|{_norm(x)}" for x in p["annexes"]]
    return hashlib.sha256("\n\x1e".join(parts).encode("utf-8")).hexdigest()


def targets(today: str | None = None) -> list[dict]:
    """현행 규정마다 비교할 (seq, hseq, 로컬 파일) 목록."""
    today = today or date.today().strftime("%Y%m%d")
    out = []
    for mp in sorted(DATA_RAW.glob("*/meta.json")):
        meta = json.loads(mp.read_text(encoding="utf-8"))
        if meta.get("repealed") or not meta.get("hseq"):
            continue
        d = mp.parent
        seen = set()
        in_use, cur = select_version(meta, d, today)
        cands = [(in_use, cur["hseq"], "시행 중"),
                 (d / "content.html", meta["hseq"], "최근 수집")]
        cands += [(d / "history" / f"{h['date']}_{h['hseq']}.html", h["hseq"], "시행 예정")
                  for h in meta.get("history", []) if (h.get("date") or "") > today]
        for path, hseq, role in cands:
            if hseq in seen or not path.exists():
                continue
            seen.add(hseq)
            out.append({"dir": d.name, "seq": meta["seq"], "hseq": hseq,
                        "path": path, "role": role})
    return out


def find_drift(get_html: Callable[[int, int], str], workers: int = 1,
               today: str | None = None) -> tuple[list[dict], int, int]:
    """(다른 판 목록, 비교한 판 수, 판정 보류 수). 다른 판에는 새 html이 붙는다.

    get_html(seq, hseq) -> 사이트 본문 HTML. 본문은 비로그인으로도 같은 내용이 온다
    (2026-09-24: 309개 판 전부 로그인 수집본과 지문 일치). 사이트가 한 쪽에 2초 넘게
    걸려 순차로는 10분이 넘으므로 병렬로 부른다.
    """
    items = targets(today)

    def one(t: dict):
        try:
            html = get_html(t["seq"], t["hseq"])
        except Exception as e:           # 네트워크 오류 — 판정 보류
            log.warning("  받기 실패 %s hseq=%s: %s", t["dir"], t["hseq"], e)
            return t, None, None
        return t, html, fingerprint(html)

    if workers > 1:
        with ThreadPoolExecutor(workers) as pool:
            results = list(pool.map(one, items))
    else:
        results = [one(t) for t in items]

    drift, unknown = [], 0
    for t, html, fp_site in results:
        if fp_site is None:
            unknown += 1
            continue
        fp_local = fingerprint(t["path"].read_text(encoding="utf-8"))
        if fp_local != fp_site:
            drift.append({**t, "html": html})

    if items and len(drift) > len(items) * MASS_DRIFT_LIMIT:
        raise MassDrift(f"{len(items)}개 판 중 {len(drift)}개가 달라 보입니다 — "
                        "사이트 형식이나 파서 변경을 의심해 반영하지 않습니다")
    return drift, len(items), unknown


def public_fetcher():
    """비로그인 본문 fetcher. (get_html, close) 반환."""
    import httpx
    client = httpx.Client(timeout=30, follow_redirects=True)

    def get_html(seq: int, hseq: int) -> str:
        r = client.get(URL_CONTENT, params={"SEQ": seq, "SEQ_HISTORY": hseq})
        r.raise_for_status()
        return r.text
    return get_html, client.close


def apply_drift(drift: list[dict]) -> None:
    """다른 판의 로컬 파일을 사이트 본문으로 덮어쓴다."""
    for d in drift:
        d["path"].write_text(d["html"], encoding="utf-8")
        log.info("  본문 갱신: %s hseq=%s (%s, %s)",
                 d["dir"], d["hseq"], d["role"], d["path"].name)


def main() -> int:
    ap = argparse.ArgumentParser(description="현행본 본문 무개정 수정 점검(비로그인, 점검만)")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    get_html, close = public_fetcher()
    try:
        drift, n, unknown = find_drift(get_html, workers=a.workers)
    except MassDrift as e:
        log.error("%s", e)
        return 1
    finally:
        close()
    log.info("본문 %d개 판 비교: 같음 %d · 다름 %d · 판정 보류 %d",
             n, n - len(drift) - unknown, len(drift), unknown)
    for d in drift:
        log.warning("  다름: %s hseq=%s (%s)", d["dir"], d["hseq"], d["role"])
    return 1 if drift else 0


if __name__ == "__main__":
    sys.exit(main())
