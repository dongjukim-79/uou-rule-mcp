"""청크·규정 메타 인메모리 스토어 (Phase 4).

입력: data/chunks/provisions.jsonl, annexes.jsonl, data/history_index.json
전부 로드해도 수십 MB 수준 — 프로세스 메모리에 상주.
"""
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHUNKS = ROOT / "data" / "chunks"
HISTORY_INDEX = ROOT / "data" / "history_index.json"


class Store:
    def __init__(self):
        self.by_chunk_id: dict[str, dict] = {}
        self.rule_articles: dict[str, list[dict]] = defaultdict(list)  # rule_no → 조 청크(순서 유지)
        self.rule_addenda: dict[str, list[dict]] = defaultdict(list)
        self.rule_annexes: dict[str, list[dict]] = defaultdict(list)

        for fname in ("provisions.jsonl", "annexes.jsonl"):
            with open(CHUNKS / fname, encoding="utf-8") as f:
                for line in f:
                    c = json.loads(line)
                    self.by_chunk_id[c["chunk_id"]] = c
                    bucket = {"article": self.rule_articles,
                              "addenda": self.rule_addenda,
                              "annex": self.rule_annexes}[c["kind"]]
                    bucket[c["rule_no"]].append(c)

        self.rules: dict[str, dict] = {}
        if HISTORY_INDEX.exists():
            self.rules = json.loads(HISTORY_INDEX.read_text(encoding="utf-8"))
        else:  # 이력 파일이 없으면 청크에서 최소 정보 구성
            for rule_no, arts in self.rule_articles.items():
                a = arts[0]
                self.rules[rule_no] = {"seq": a["rule_seq"],
                                       "title": f"{rule_no} {a['rule_title']}",
                                       "repealed": False, "path": [], "history": []}

    # ---- 조회 ----
    def rule_summary(self, rule_no: str) -> dict | None:
        r = self.rules.get(rule_no)
        if not r:
            return None
        arts = self.rule_articles.get(rule_no, [])
        out = {
            "rule_no": rule_no, "title": r["title"], "repealed": r.get("repealed", False),
            "book": r["path"][1] if len(r.get("path", [])) > 1 else None,
            "effective_date": arts[0]["effective_date"] if arts else None,
            "articles": len(arts),
            "addenda": len(self.rule_addenda.get(rule_no, [])),
            "annexes": len(self.rule_annexes.get(rule_no, [])),
            "history_entries": len(r.get("history", [])),
        }
        seq, hseq = r.get("seq"), r.get("current_hseq") or (arts[0]["hseq"] if arts else None)
        if seq and hseq:
            from .links import rule_url
            out["url"] = rule_url(seq, hseq)
        return out

    def neighbors(self, chunk: dict) -> dict:
        arts = self.rule_articles.get(chunk["rule_no"], [])
        try:
            i = next(j for j, c in enumerate(arts) if c["chunk_id"] == chunk["chunk_id"])
        except StopIteration:
            return {}
        return {
            "prev": arts[i - 1]["chunk_id"] if i > 0 else None,
            "next": arts[i + 1]["chunk_id"] if i + 1 < len(arts) else None,
        }
