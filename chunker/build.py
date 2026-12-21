"""전체 규정 → 조 단위 청크 JSONL.

사용법: python3 -m chunker.build [--include-repealed] [--max-chars 1800]

입력:  data/raw/{규정번호}_{SEQ}/ (meta.json, content.html, history/)
출력:  data/chunks/provisions.jsonl  — 조·부칙 청크
       data/chunks/annex_refs.jsonl  — 별표·별지 참조(파일 링크, kordoc 변환 전)
       data/chunks/build_report.json

현행본 선택: meta.history에서 시행일(date) ≤ 오늘 인 최신 항목.
  그 hseq == meta.hseq → content.html, 아니면 history/{date}_{hseq}.html.
"""
import argparse
import json
import logging
from datetime import date
from pathlib import Path

from crawler.fetch import split_rule_no
from .html_parse import parse_content

ROOT = Path(__file__).resolve().parent.parent
DATA_RAW = ROOT / "data" / "raw"
OUT_DIR = ROOT / "data" / "chunks"

log = logging.getLogger("chunker")


def select_version(meta: dict, rule_dir: Path, today: str) -> tuple[Path, dict] | None:
    """시행일 도래 최신본 파일 경로와 이력 항목 반환."""
    hist = [h for h in meta.get("history", []) if h.get("date") and h["date"] <= today]
    if not hist:
        # 연혁 정보 없음 — 수집본을 그대로 사용
        return rule_dir / "content.html", {"hseq": meta["hseq"], "date": None, "kind": None}
    cur = max(hist, key=lambda h: h["date"])
    if cur["hseq"] == meta["hseq"]:
        return rule_dir / "content.html", cur
    p = rule_dir / "history" / f"{cur['date']}_{cur['hseq']}.html"
    if p.exists():
        return p, cur
    log.warning("%s: 현행본 파일 없음(%s) — 수집본으로 대체", rule_dir.name, p.name)
    return rule_dir / "content.html", {"hseq": meta["hseq"], "date": None, "kind": None}


def article_chunks(rule: dict, art: dict, max_chars: int) -> list[dict]:
    """조 1건 → 청크 1개(또는 항 단위 분할). 프리픽스로 규정명·조 헤더 유지."""
    header = f"{rule['rule_no']} {rule['rule_title']}"
    art_label = f"제{art['no']}조" if art["no"] else "(무제)"
    if art.get("title"):
        art_label += f"({art['title']})"
    ctx = f"[{header} {art_label}]"
    body = "\n".join(art["lines"])

    base = {
        "rule_seq": rule["seq"], "rule_no": rule["rule_no"],
        "rule_title": rule["rule_title"], "hseq": rule["hseq"],
        "effective_date": rule["effective_date"], "book": rule["book"],
        "chapter": art["chapter"], "kind": "article",
        "article_no": art["no"], "article_title": art.get("title"),
    }
    if len(body) <= max_chars or len(art["lines"]) < 2:
        return [{**base, "chunk_id": f"{rule['rule_no']}#{art_label}",
                 "text": f"{ctx}\n{body}"}]
    # 항 단위 분할: ①②… 로 시작하는 줄을 경계로
    parts, cur = [], []
    for ln in art["lines"]:
        if cur and ln[:1] in "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳":
            parts.append(cur)
            cur = [ln]
        else:
            cur.append(ln)
    if cur:
        parts.append(cur)
    if len(parts) == 1:  # 항 구분 없음 — 그냥 크기로 자름
        out, buf, n = [], [], 0
        for ln in art["lines"]:
            if n + len(ln) > max_chars and buf:
                out.append(buf)
                buf, n = [], 0
            buf.append(ln)
            n += len(ln)
        if buf:
            out.append(buf)
        parts = out
    return [{**base, "chunk_id": f"{rule['rule_no']}#{art_label}/{i+1}",
             "part": i + 1, "parts": len(parts),
             "text": f"{ctx} ({i+1}/{len(parts)})\n" + "\n".join(p)}
            for i, p in enumerate(parts)]


def build(include_repealed: bool, max_chars: int):
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    today = date.today().strftime("%Y%m%d")

    provisions, annex_refs = [], []
    stats = {"rules": 0, "skipped_repealed": 0, "from_history_file": 0,
             "articles": 0, "split_articles": 0, "addenda": 0, "annexes": 0,
             "empty_articles": 0, "skipped_untitled": 0}

    for rule_dir in sorted(DATA_RAW.iterdir()):
        meta_p = rule_dir / "meta.json"
        if not meta_p.exists():
            continue
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
        if meta.get("repealed") and not include_repealed:
            stats["skipped_repealed"] += 1
            continue

        # 제목이 없는 규정 1건 때문에 전체 청킹이 죽지 않게 한다. 2026-09-03에 신규 제정
        # 2건이 제목 없이 들어와 465건 전부가 색인되지 않았다 — 한 건은 건너뛰고 나머지는 살린다.
        rule_no, rule_title = split_rule_no(meta.get("title", ""), meta["seq"])
        if not rule_title:
            log.warning("제목을 구하지 못해 건너뜀: %s (SEQ=%s)", rule_dir.name, meta.get("seq"))
            stats["skipped_untitled"] += 1
            continue

        src, cur = select_version(meta, rule_dir, today)
        if src.name != "content.html":
            stats["from_history_file"] += 1
        parsed = parse_content(src.read_text(encoding="utf-8"))

        rule = {
            "seq": meta["seq"], "rule_no": rule_no,
            "rule_title": rule_title,
            "hseq": cur["hseq"], "effective_date": cur["date"],
            "book": meta["path"][1] if len(meta["path"]) > 1 else None,
        }
        stats["rules"] += 1

        for art in parsed["articles"]:
            if not art["lines"]:
                stats["empty_articles"] += 1
                continue
            chunks = article_chunks(rule, art, max_chars)
            if len(chunks) > 1:
                stats["split_articles"] += 1
            provisions.extend(chunks)
            stats["articles"] += 1

        for i, ad in enumerate(parsed["addenda"], 1):
            stats["addenda"] += 1
            provisions.append({
                "chunk_id": f"{rule_no}#부칙/{i}",
                "rule_seq": rule["seq"], "rule_no": rule_no,
                "rule_title": rule["rule_title"], "hseq": rule["hseq"],
                "effective_date": rule["effective_date"], "book": rule["book"],
                "chapter": None, "kind": "addenda",
                "article_no": None, "article_title": None,
                "text": f"[{rule_no} {rule['rule_title']} 부칙 {i}]\n"
                        + "\n".join(ad["lines"]),
            })

        att_by_name = {a.get("name"): a for a in meta.get("attachments_downloaded", [])
                       if a.get("name")}
        for annex in parsed["annexes"]:
            stats["annexes"] += 1
            annex_refs.append({
                "rule_seq": rule["seq"], "rule_no": rule_no,
                "rule_title": rule["rule_title"],
                "annex_name": annex,
                "attachment_file": next(
                    (a["saved"] for n, a in att_by_name.items()
                     if n and annex.split(".")[0].replace(" ", "") in n.replace("_", "").replace(" ", "")),
                    None),
                "dir": rule_dir.name,
            })

    # chunk_id 전역 유일화 (같은 조번호 반복·무제 조 대비)
    seen = {}
    for c in provisions:
        cid = c["chunk_id"]
        if cid in seen:
            seen[cid] += 1
            c["chunk_id"] = f"{cid}~{seen[cid]}"
        else:
            seen[cid] = 1

    with open(OUT_DIR / "provisions.jsonl", "w", encoding="utf-8") as f:
        for c in provisions:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    with open(OUT_DIR / "annex_refs.jsonl", "w", encoding="utf-8") as f:
        for c in annex_refs:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")

    stats["chunks_total"] = len(provisions)
    lens = sorted(len(c["text"]) for c in provisions)
    if lens:
        stats["chunk_chars"] = {"min": lens[0], "p50": lens[len(lens)//2],
                                "p95": lens[int(len(lens)*.95)], "max": lens[-1]}
    (OUT_DIR / "build_report.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("완료: %s", json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--include-repealed", action="store_true")
    ap.add_argument("--max-chars", type=int, default=1800)
    a = ap.parse_args()
    build(a.include_repealed, a.max_chars)
