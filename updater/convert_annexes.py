"""별표·서식 HWP → Markdown 증분 변환 (kordoc).

왜 필요한가: `chunker.annex_build`는 `data/annex_md/*.md`를 **읽기만** 한다.
Phase 6 파이프라인에 이 단계가 없으면, 개정으로 별표가 새로 붙거나 바뀌어도
md가 만들어지지 않아 그 별표는 **조용히 색인에서 빠진다**(annex_report의 "변환 실패").
Phase 1~3에서는 사람이 손으로 변환했기 때문에 드러나지 않던 구멍이다.

동작: `data/chunks/annex_refs.jsonl`(현행 규정이 실제로 참조하는 별표 349건)을 돌며
      md가 없거나 원본 hwp보다 오래되었으면 변환한다.

      **raw를 훑지 않고 refs를 따라간다.** data/raw에는 구버전 개정본의 첨부까지 쌓여 있어
      (hwp 363개 vs 참조 349건), raw 기준으로 변환하면 현행 규정이 참조하지 않는 옛 별표까지
      변환한다. 2026-08-08 3090에서 그렇게 16건을 변환했는데 색인 증가는 0이었다 — 전부
      옛 개정본 첨부였다. 참조를 따라가면 이 헛일이 없어지고, 갱신 파이프라인에서
      chunker.build(refs 갱신) 직후에 돌면 새로 붙은 별표가 정확히 잡힌다.

사용법:
    python3 -m updater.convert_annexes            # 증분(신규·변경분만)
    python3 -m updater.convert_annexes --all      # 전량 재변환
    python3 -m updater.convert_annexes --dry-run  # 대상만 표시

전제: kordoc CLI. 없으면 경고만 남기고 종료 코드 0으로 끝난다
      (파이프라인 전체를 세우지 않기 위해 — 대신 update.log에 남는다).
      설치: npm install -g kordoc
"""
import argparse
import json
import logging
import subprocess
from pathlib import Path

from chunker.annex_build import resolve_file
from .hwp_align import align_html, find_exe, needs_align

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "annex_md"
REFS = ROOT / "data" / "chunks" / "annex_refs.jsonl"

log = logging.getLogger("convert")


def targets(force: bool) -> tuple[list[tuple[Path, Path]], list[str]]:
    """변환할 (원본 hwp, 출력 md) 목록과, 원본을 못 찾은 참조 목록."""
    jobs, orphan = [], []
    for line in open(REFS, encoding="utf-8"):
        r = json.loads(line)
        if not r.get("attachment_file"):
            continue
        src = resolve_file(RAW / r["dir"] / "attachments", r["attachment_file"], ".hwp")
        if src is None:
            src = resolve_file(RAW / r["dir"] / "attachments", r["attachment_file"], ".hwpx")
        if src is None:
            orphan.append(f"{r['rule_no']} {r['annex_name']}")
            continue
        dst = OUT / r["dir"] / (Path(r["attachment_file"]).stem + ".md")
        cur = resolve_file(OUT / r["dir"], r["attachment_file"], ".md")
        if force or cur is None or cur.stat().st_mtime < src.stat().st_mtime:
            jobs.append((src, cur or dst))
    return jobs, orphan


def realign() -> tuple[int, int]:
    """표시(○)와 항목의 대응이 깨진 변환본을 HWP 원본에서 되살린다.

    kordoc은 셀 안의 빈 줄을 버려서 "세부업무 19개 · ○ 17개"처럼 개수가 어긋난다.
    그 표에서는 누가 전결하는지 읽을 수 없다(실사용 오답의 원인이었다).
    pyhwp는 빈 문단을 남기므로 줄 번호로 정렬을 복원할 수 있다 — 자세한 근거는
    `updater/hwp_align.py` 참조. 대상은 2026-08-08 기준 별표 2건뿐이다.
    """
    fixed = failed = 0
    for line in open(REFS, encoding="utf-8"):
        r = json.loads(line)
        if not r.get("attachment_file"):
            continue
        md = resolve_file(OUT / r["dir"], r["attachment_file"], ".md")
        if md is None or not needs_align(md.read_text(encoding="utf-8")):
            continue
        src = (resolve_file(RAW / r["dir"] / "attachments", r["attachment_file"], ".hwp")
               or resolve_file(RAW / r["dir"] / "attachments", r["attachment_file"], ".hwpx"))
        if src is None:
            continue
        log.info("정렬 복원 시도: %s %s", r["rule_no"], r["annex_name"])
        out = align_html(src)
        if out:
            md.write_text(out, encoding="utf-8")
            fixed += 1
            log.info("  복원 완료 (%d자)", len(out))
        else:
            failed += 1
            log.warning("  복원 실패 — 기존 변환본 유지")
    return fixed, failed


def convert(jobs: list[tuple[Path, Path]], exe: str) -> tuple[int, list[str]]:
    done, failed = 0, []
    for src, dst in jobs:
        dst.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run([exe, str(src), "-o", str(dst)],
                           capture_output=True, text=True, timeout=180)
        if r.returncode == 0 and dst.exists() and dst.stat().st_size > 0:
            done += 1
        else:
            failed.append(src.name)
            log.warning("변환 실패: %s — %s", src.name,
                        (r.stderr or r.stdout or "").strip()[:200])
            dst.unlink(missing_ok=True)    # 빈 md를 남기면 다음 회차에 건너뛴다
    return done, failed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="전량 재변환")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    jobs, orphan = targets(a.all)
    if orphan:
        log.warning("원본 hwp를 못 찾은 참조 %d건: %s", len(orphan), ", ".join(orphan[:5]))
    if not jobs:
        log.info("변환 대상 없음 (참조 기준)")
        if not a.dry_run:
            f, x = realign()
            if f or x:
                log.info("정렬 복원 %d건, 실패 %d건", f, x)
        return 0

    log.info("변환 대상 %d건", len(jobs))
    if a.dry_run:
        for src, _ in jobs[:20]:
            log.info("  %s", src.name)
        if len(jobs) > 20:
            log.info("  … 외 %d건", len(jobs) - 20)
        return 0

    # PATH에만 의존하면 타이머(절대경로로 인터프리터 호출)에서 조용히 실패한다 — 3090 실측.
    exe = find_exe("kordoc", "KORDOC_BIN")
    if not exe:
        # 파이프라인을 세우지 않는다 — 기존 별표 색인은 그대로 유효하다.
        log.warning("kordoc 없음 — 별표 %d건이 색인되지 않는다. "
                    "설치: npm install -g kordoc", len(jobs))
        return 0

    done, failed = convert(jobs, exe)
    log.info("변환 완료 %d건, 실패 %d건", done, len(failed))
    if failed:
        log.warning("실패 목록: %s", ", ".join(failed[:10]))
    f, x = realign()
    if f or x:
        log.info("정렬 복원 %d건, 실패 %d건", f, x)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
