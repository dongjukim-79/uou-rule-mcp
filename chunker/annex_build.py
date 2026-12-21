"""별표·서식 Markdown → 청크 JSONL.

입력: data/chunks/annex_refs.jsonl + data/annex_md/{dir}/*.md (kordoc 변환본)
출력: data/chunks/annexes.jsonl — 별표 1건당 청크 1개(길면 분할)

사용법: python3 -m chunker.annex_build [--max-chars 4000]
(별표는 표 위주라 조문보다 큰 청크 허용 — 표를 중간에 자르면 의미가 깨짐,
 분할은 마크다운 표/빈줄 경계에서만)
"""
import argparse
import json
import logging
import os
import re
import unicodedata
from pathlib import Path

from .table_flatten import flatten_tables

ROOT = Path(__file__).resolve().parent.parent
ANNEX_MD = ROOT / "data" / "annex_md"
OUT_DIR = ROOT / "data" / "chunks"

# 표를 행 단위로 편 청크의 상한. 리랭커가 보는 길이(RERANK_TEXT_CHARS=1200)와 맞춰
# 청크 전체가 리랭킹에 들어가게 한다. 이 값을 올리면 뒷부분이 리랭킹에서 잘린다.
# 실험용으로 환경변수로 바꿀 수 있게 둔다(TABLE_MAX_CHARS=700 python3 -m chunker.annex_build).
# 작게 하면 청크마다 고유한 행의 비중이 커져 검색에 유리하지만 청크 수가 늘어난다.
TABLE_MAX_CHARS = int(os.environ.get("TABLE_MAX_CHARS", "1100"))

log = logging.getLogger("annex")


_IDX_PREFIX = re.compile(r"^(\d+)_")


def resolve_file(d: Path, filename: str, ext: str) -> Path | None:
    """참조에 적힌 파일명으로 실제 파일을 찾는다. 문자열 비교만으로는 못 찾는다.

    두 가지가 어긋난다(둘 다 2026-08-08 실측):
    1. **유니코드 정규화** — 맥은 NFD, 리눅스는 NFC로 저장한다. 참조 349건 중 1건
       (私學倫理綱領)이 NFD라 맥에서는 열리고 3090에서는 "변환 실패"로 빠졌다.
       지표에는 안 잡히는 조용한 손실이었다.
    2. **파일명 잘림** — 저장 시 바이트 한계로 끝이 잘리는데, 글자 중간에서 잘려
       마지막 글자가 깨진다("…면접심사표" → "…면접심ᄉ"). 접두 비교도 안 통한다.

    첨부 파일명은 항상 "{idx}_"로 시작하고 idx는 디렉터리 안에서 유일하다 — 그걸 쓴다.
    """
    stem = Path(filename).stem
    p = d / (stem + ext)
    if p.exists():
        return p
    if not d.is_dir():
        return None
    cands = list(d.glob("*" + ext))
    target = unicodedata.normalize("NFC", stem)
    for c in cands:
        if unicodedata.normalize("NFC", c.stem) == target:
            return c
    m = _IDX_PREFIX.match(stem)
    if m:
        hits = [c for c in cands if c.name.startswith(m.group(1) + "_")]
        if len(hits) == 1:
            return hits[0]
    return None


_SEP = re.compile(r"^[\s━─—=_·\d]*$")
_ANNOT = re.compile(r"<[^<>]*>")                          # <신설 2020. 6. 1.>, <삭 제>
_NAME = re.compile(r"^\s*[\[\(][^\]\)]{0,60}[\]\)]\s*")   # (별표 1), [별지서식 2]


def is_deleted_stub(body: str) -> bool:
    """내용 없이 '삭 제<2013. 2. 1.>' 만 남은 별표인가.

    폐지된 별표의 HWP에는 삭제 표시만 들어 있다. 이걸 색인하면 정보는 0인데
    후보 자리만 차지한다(2026-08-08 기준 14건). 규정명·구분선·쪽번호를 걷어낸
    나머지가 삭제 표시뿐이면 버린다.

    표기가 제각각이라 한 패턴으로는 안 잡힌다 — 실제 사례:
        [별표 2] 삭 제<2024. 8. 1.>
        (별지 2호 서식) <삭제>
        (별표 1) <신설 2020. 6. 1.><삭 제 2025. 2. 1.>
    그래서 주석(<…>)과 별표 이름을 걷어낸 뒤 알맹이가 남는지로 판정한다.
    """
    keep = []
    for line in body.splitlines():
        s = line.strip().lstrip("#*> ").strip()
        if not s or _SEP.match(s) or s.startswith("「"):
            continue
        keep.append(s)
    rest = " ".join(keep)
    if len(rest) > 120 or not re.search(r"삭\s*제", rest):
        return False
    core = _NAME.sub("", _ANNOT.sub(" ", rest))
    core = re.sub(r"[\s.,·]+", "", core)
    return len(core) <= 4          # "삭제"만 남거나 아무것도 안 남으면 껍데기


def split_md(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    # 빈 줄(문단/표 경계) 기준 분할
    blocks = text.split("\n\n")
    parts, buf, n = [], [], 0
    for b in blocks:
        if n + len(b) > max_chars and buf:
            parts.append("\n\n".join(buf))
            buf, n = [], 0
        buf.append(b)
        n += len(b) + 2
    if buf:
        parts.append("\n\n".join(buf))
    return parts


def split_table(text: str, max_chars: int) -> list[tuple[str, dict]]:
    """HTML 표가 있으면 행 단위 자연어로 펴서 (본문, 소속라벨) 목록을 돌려준다.

    표를 태그째 색인하면 태그가 텍스트의 63%를 차지하고 "○가 어느 열인지"가
    임베딩에 전달되지 않아 검색이 실패한다(실측). 행 문장으로 펴서 색인하면
    각 행이 독립적으로 검색 가능해진다. 헤더 줄은 모든 조각에 반복해 맥락을 유지한다.

    소속 라벨("16. 의과대학 교학행정국 … / ② 교육지원팀")은 **본문에 넣지 않는다.**
    넣어봤더니 1,100자짜리 짧은 청크의 dense·sparse 표현이 조직명 쪽으로 끌려가
    질의와 표면어가 겹치는 조문 청크들에 후보 30칸을 빼앗겼다(2026-08-08 실측:
    Q3이 1위 → 후보 풀 탈락). 라벨은 `section` 메타로만 싣고 응답에서 보여준다.
    """
    if "<table" not in text and "<tr" not in text:
        return [(p, {}) for p in split_md(text, max_chars)]

    tables, outside = flatten_tables(text)
    if not tables:
        return [(p, {}) for p in split_md(text, max_chars)]

    # HWP→마크다운 변환이 페이지마다 앞 내용을 다시 싣는 별표가 있다
    # (이수구분별 최소이수학점: 행의 53%가 중복). 같은 표(헤더가 같은)에서 이미 나온
    # 행은 버린다 — 헤더가 다르면 뜻이 다른 행이므로 남긴다.
    seen = set()
    for t in tables:
        keep = []
        for r in t["rows"]:
            k = (t["header"], r)
            if k in seen:
                continue
            seen.add(k)
            keep.append(r)
        t["rows"] = keep

    parts = []       # [(본문, 메타)]  메타 = {section, aligned}
    lead = outside if outside and len(outside) < 400 else ""
    # 표는 행이 독립적이므로 리랭커 입력 창(1200자) 안에 들어오게 잘게 나눈다.
    # 그래야 청크 전체가 리랭킹에 반영된다(절단 손실 0).
    max_chars = min(max_chars, TABLE_MAX_CHARS)
    for t in tables:
        if not t["rows"]:
            continue                       # 데이터 행 없는 빈 서식 표 — 색인 가치 없음
        meta = {"section": t.get("label", ""), "aligned": t.get("aligned", True)}
        head = []
        if t["title"]:
            head.append(f"[표] {t['title']}")
        if t["header"]:
            head.append(f"[표 항목] {t['header']}")
        # 헤더는 조각마다 반복 — 행만 있으면 어느 표인지 알 수 없다
        prefix = "\n".join(x for x in ([lead] if lead else []) + head)
        prefix = prefix + "\n" if prefix else ""

        budget = max(300, max_chars - len(prefix))   # 머리말도 청크 길이에 포함된다
        buf, n = [], 0
        for l in t["rows"]:
            if n + len(l) > budget and buf:
                parts.append((prefix + "\n".join(buf), meta))
                buf, n = [], 0
            buf.append(l)
            n += len(l) + 1
        if buf:
            parts.append((prefix + "\n".join(buf), meta))
    if outside and len(outside) >= 400:
        parts.extend((p, {}) for p in split_md(outside, max_chars))
    return parts or [(text[:max_chars], {})]


def build(max_chars: int):
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    refs = [json.loads(l) for l in open(OUT_DIR / "annex_refs.jsonl", encoding="utf-8")]
    chunks = []
    missing = []
    for r in refs:
        if not r["attachment_file"]:
            missing.append((r["rule_no"], r["annex_name"], "파일 미매칭"))
            continue
        md_path = resolve_file(ANNEX_MD / r["dir"], r["attachment_file"], ".md")
        if md_path is None:
            missing.append((r["rule_no"], r["annex_name"], "변환 실패"))
            continue
        text = md_path.read_text(encoding="utf-8").strip()
        if is_deleted_stub(text):
            missing.append((r["rule_no"], r["annex_name"], "삭제된 별표"))
            continue
        parts = split_table(text, max_chars)
        for i, (p, meta) in enumerate(parts, 1):
            suffix = f"/{i}" if len(parts) > 1 else ""
            chunks.append({
                "section": meta.get("section", ""),
                "aligned": meta.get("aligned", True),
                "chunk_id": f"{r['rule_no']}#별표:{r['annex_name']}{suffix}",
                "rule_seq": r["rule_seq"], "rule_no": r["rule_no"],
                "rule_title": r["rule_title"], "kind": "annex",
                "annex_name": r["annex_name"],
                "source_file": r["attachment_file"],
                "part": i, "parts": len(parts),
                "text": f"[{r['rule_no']} {r['rule_title']} — {r['annex_name']}"
                        + (f" ({i}/{len(parts)})" if len(parts) > 1 else "") + "]\n" + p,
            })

    # 임시 파일에 다 쓴 뒤 한 번에 바꾼다 — 별표 링크 점검 등 다른 프로세스가 읽는 도중에
    # 파일이 비워진 채로(반쯤 쓰인 채로) 보이지 않게.
    out = OUT_DIR / "annexes.jsonl"
    tmp = out.with_suffix(".jsonl.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    os.replace(tmp, out)

    lens = sorted(len(c["text"]) for c in chunks)
    report = {
        "refs": len(refs), "chunks": len(chunks),
        "missing": len(missing), "missing_detail": missing,
        "chunk_chars": {"min": lens[0], "p50": lens[len(lens)//2],
                        "p95": lens[int(len(lens)*.95)], "max": lens[-1]} if lens else None,
    }
    (OUT_DIR / "annex_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("완료: 참조 %d → 청크 %d, 누락 %d", len(refs), len(chunks), len(missing))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-chars", type=int, default=4000)
    build(ap.parse_args().max_chars)
