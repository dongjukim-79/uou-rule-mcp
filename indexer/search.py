"""하이브리드 검색(RRF) + bge-reranker-v2-m3 리랭킹.

CLI 테스트:  python3 -m indexer.search "휴학 기간은 최대 몇 년인가"
옵션:        --kind article  (article/addenda/annex 필터)  --no-rerank
Phase 4의 FastMCP 서버가 이 모듈의 Searcher를 그대로 임포트해 쓴다.
"""
import argparse
import json
import threading

from .settings import (QDRANT_URL, QDRANT_API_KEY, COLLECTION, EMBED_MODEL, RERANK_MODEL,
                       SEARCH_DEVICE,
                       MAX_LENGTH, PREFETCH_K, RERANK_K, TOP_K,
                       RERANK_MAX_LENGTH, RERANK_TEXT_CHARS, RERANK_BATCH,
                       SEARCH_CONCURRENCY)


class Searcher:
    def __init__(self, with_reranker: bool = True):
        from FlagEmbedding import BGEM3FlagModel
        from qdrant_client import QdrantClient
        self.client = QdrantClient(url=QDRANT_URL, timeout=60, api_key=QDRANT_API_KEY)
        # GPU면 예전과 똑같이(장치 미지정·fp16) 부른다. GPU가 없거나 SEARCH_DEVICE=cpu면 CPU·fp32.
        on_gpu = SEARCH_DEVICE == "cuda"
        if SEARCH_DEVICE == "auto":
            import torch
            on_gpu = torch.cuda.is_available()
        dev = {} if on_gpu else {"devices": "cpu"}
        self.device = "cuda" if on_gpu else "cpu"
        self.model = BGEM3FlagModel(EMBED_MODEL, use_fp16=on_gpu, **dev)
        self.reranker = None
        if with_reranker:
            from FlagEmbedding import FlagReranker
            self.reranker = FlagReranker(RERANK_MODEL, use_fp16=on_gpu, **dev)
        # 동시 요청이 GPU를 한꺼번에 점유하지 못하게 막는다. 이 제한이 없으면
        # 소수(4명 실측) 동시 접속만으로도 메모리가 터져 프로세스가 죽는다.
        self._gpu = threading.Semaphore(max(1, SEARCH_CONCURRENCY))
        # HF fast tokenizer는 스레드 안전하지 않다. 동시 검색이 같은 모델을 함께 부르면
        # "RuntimeError: Already borrowed"로 그 요청이 실패한다(2026-10-21, 버스트 시 실측).
        # 모델별로 잠가 같은 모델 호출만 한 줄로 세운다 — 한 요청이 리랭킹하는 동안
        # 다른 요청은 임베딩·Qdrant 조회를 진행할 수 있다.
        self._encode_lock = threading.Lock()
        self._rerank_lock = threading.Lock()

    def search(self, query: str, top_k: int = TOP_K, kind: str | None = None,
               rule_no: str | None = None) -> list[dict]:
        with self._gpu:
            return self._search(query, top_k, kind, rule_no)

    def _search(self, query: str, top_k: int, kind: str | None,
                rule_no: str | None) -> list[dict]:
        from qdrant_client import models
        with self._encode_lock:
            out = self.model.encode([query], max_length=MAX_LENGTH,
                                    return_dense=True, return_sparse=True)
        dense = out["dense_vecs"][0].tolist()
        lex = out["lexical_weights"][0]
        sparse = models.SparseVector(indices=[int(k) for k in lex.keys()],
                                     values=[float(v) for v in lex.values()])
        flt = None
        must = []
        if kind:
            must.append(models.FieldCondition(key="kind",
                                              match=models.MatchValue(value=kind)))
        if rule_no:
            must.append(models.FieldCondition(key="rule_no",
                                              match=models.MatchValue(value=rule_no)))
        if must:
            flt = models.Filter(must=must)

        res = self.client.query_points(
            collection_name=COLLECTION,
            prefetch=[
                models.Prefetch(query=dense, using="dense", limit=PREFETCH_K, filter=flt),
                models.Prefetch(query=sparse, using="sparse", limit=PREFETCH_K, filter=flt),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            limit=RERANK_K if self.reranker else top_k,
            with_payload=True,
        )
        hits = [{"score": p.score, **p.payload} for p in res.points]

        if self.reranker and hits:
            # 후보 전문을 그대로 넘기면 별표 청크(최대 1.4만 자)에서 토큰이 폭발한다.
            # 앞부분만 잘라 넘겨도 리랭킹 품질은 유지된다(판단 근거는 조문 서두에 몰려 있다).
            pairs = [[query, h["text"][:RERANK_TEXT_CHARS]] for h in hits]
            with self._rerank_lock:
                scores = self.reranker.compute_score(
                    pairs, normalize=True,
                    batch_size=RERANK_BATCH, max_length=RERANK_MAX_LENGTH)
            if not isinstance(scores, list):
                scores = [scores]
            for h, s in zip(hits, scores):
                h["rerank_score"] = float(s)
            hits.sort(key=lambda h: h["rerank_score"], reverse=True)
        return hits[:top_k]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--kind")
    ap.add_argument("--top-k", type=int, default=TOP_K)
    ap.add_argument("--no-rerank", action="store_true")
    a = ap.parse_args()
    s = Searcher(with_reranker=not a.no_rerank)
    for h in s.search(a.query, top_k=a.top_k, kind=a.kind):
        print(json.dumps({
            "chunk_id": h["chunk_id"],
            "score": round(h.get("rerank_score", h["score"]), 4),
            "preview": h["text"][:120].replace("\n", " "),
        }, ensure_ascii=False))


if __name__ == "__main__":
    main()
