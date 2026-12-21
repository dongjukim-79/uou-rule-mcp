"""BGE-M3 임베딩 → Qdrant 하이브리드(dense+sparse) 색인.

사용법 (venv):
  python3 -m indexer.build_index            # 전체 색인 (기존 컬렉션 재생성)
  python3 -m indexer.build_index --dry-run  # 청크 로드·통계만

GPU 메모리: bge-m3 fp16 약 2.3GB. GPU가 차 있으면(OOM) CPU로 전환해 이어간다 —
GPU를 다른 서비스와 나눠 쓰면 적재가 실패할 수 있다(2026-10-19 OOM 사고).
임베딩을 전부 끝낸 뒤에 기존 포인트를 지우므로, 임베딩 단계에서 실패해도 색인은 그대로다.
"""
import argparse
import json
import logging
import uuid

from .settings import (CHUNK_FILES, QDRANT_URL, QDRANT_ADMIN_API_KEY, COLLECTION, EMBED_MODEL,
                       DENSE_DIM, BATCH_SIZE, MAX_LENGTH)

log = logging.getLogger("indexer")


def load_chunks() -> list[dict]:
    chunks = []
    for p in CHUNK_FILES:
        with open(p, encoding="utf-8") as f:
            for line in f:
                chunks.append(json.loads(line))
    return chunks


def point_id(chunk_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))


def _load_model(device: str | None = None):
    from FlagEmbedding import BGEM3FlagModel
    if device == "cpu":
        return BGEM3FlagModel(EMBED_MODEL, use_fp16=False, devices="cpu")
    return BGEM3FlagModel(EMBED_MODEL, use_fp16=True)


def embed(chunks: list[dict]) -> list[tuple]:
    """(청크, dense, lexical) 목록. GPU 우선, OOM이면 CPU로 바꿔 그 배치부터 다시 한다."""
    import torch
    model, on_cpu = _load_model(), False
    out_all = []
    i = 0
    while i < len(chunks):
        batch = chunks[i:i + BATCH_SIZE]
        try:
            out = model.encode([c["text"] for c in batch],
                               batch_size=BATCH_SIZE, max_length=MAX_LENGTH,
                               return_dense=True, return_sparse=True)
        except torch.OutOfMemoryError:
            if on_cpu:
                raise
            log.warning("GPU 메모리 부족 — CPU로 전환해 이어갑니다 (%d/%d부터)", i, len(chunks))
            del model
            torch.cuda.empty_cache()
            model, on_cpu = _load_model("cpu"), True
            continue
        out_all.extend(zip(batch, out["dense_vecs"], out["lexical_weights"]))
        i += BATCH_SIZE
        if (i // BATCH_SIZE) % 20 == 1:
            log.info("임베딩 %d/%d%s", len(out_all), len(chunks), " (CPU)" if on_cpu else "")
    return out_all


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--rules", help="증분 색인할 규정번호 목록(쉼표 구분). "
                                    "지정 시 해당 규정만 갱신하고 컬렉션은 유지한다.")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")

    chunks = load_chunks()
    target_rules = None
    if args.rules:
        target_rules = {r.strip() for r in args.rules.split(",") if r.strip()}
        chunks = [c for c in chunks if c["rule_no"] in target_rules]
    kinds = {}
    for c in chunks:
        kinds[c["kind"]] = kinds.get(c["kind"], 0) + 1
    log.info("청크 %d개 로드: %s%s", len(chunks), kinds,
             f" (증분: {sorted(target_rules)})" if target_rules else "")
    if args.dry_run:
        return

    from qdrant_client import QdrantClient, models

    # 삭제보다 먼저 임베딩한다. 2026-10-19에는 지운 뒤 모델 적재에서 OOM이 나
    # 3개 규정이 색인에서 통째로 빠졌다.
    embedded = embed(chunks)

    client = QdrantClient(url=QDRANT_URL, timeout=120, api_key=QDRANT_ADMIN_API_KEY)
    if target_rules:
        # 서비스 중단 없이 해당 규정의 기존 포인트만 지우고 다시 넣는다.
        # (조문이 삭제된 경우까지 반영하려면 upsert만으로는 부족하다)
        client.delete(
            collection_name=COLLECTION,
            points_selector=models.FilterSelector(filter=models.Filter(must=[
                models.FieldCondition(key="rule_no",
                                      match=models.MatchAny(any=sorted(target_rules)))
            ])),
        )
        log.info("증분 모드: %d개 규정의 기존 포인트 삭제 후 재삽입", len(target_rules))
    elif client.collection_exists(COLLECTION):
        # 전량 재색인 — 컬렉션은 두고 포인트만 전부 지운 뒤 다시 넣는다(2026-09-28).
        # recreate_collection은 Qdrant 전역 관리 권한이 필요하다. 갱신기는 uou_rules 전용
        # 쓰기 토큰(JWT)만 가질 수 있으므로(같은 Qdrant에 다른 컬렉션이 있는 경우) 재생성을 쓰지 않는다.
        # 벡터 스키마(DENSE_DIM 등)를 바꿀 때만 관리 키로 수동 재생성한다.
        client.delete(collection_name=COLLECTION,
                      points_selector=models.FilterSelector(filter=models.Filter()))
        log.info("전량 모드: 컬렉션 %s의 포인트 전부 삭제 후 재삽입", COLLECTION)
    else:
        client.create_collection(          # 최초 1회 — 관리 키가 필요하다
            collection_name=COLLECTION,
            vectors_config={"dense": models.VectorParams(
                size=DENSE_DIM, distance=models.Distance.COSINE)},
            sparse_vectors_config={"sparse": models.SparseVectorParams()},
        )
        log.info("컬렉션 생성: %s @ %s", COLLECTION, QDRANT_URL)

    total = 0
    for i in range(0, len(embedded), BATCH_SIZE):
        points = []
        for c, dense, lex in embedded[i:i + BATCH_SIZE]:
            idx = [int(k) for k in lex.keys()]
            val = [float(v) for v in lex.values()]
            points.append(models.PointStruct(
                id=point_id(c["chunk_id"]),
                vector={"dense": dense.tolist(),
                        "sparse": models.SparseVector(indices=idx, values=val)},
                payload=c,
            ))
        client.upsert(collection_name=COLLECTION, points=points)
        total += len(points)
        if (i // BATCH_SIZE) % 20 == 0:
            log.info("진행 %d/%d", total, len(chunks))

    info = client.get_collection(COLLECTION)
    log.info("완료: %d 포인트 색인 (컬렉션 상태: %s, 총 %s)",
             total, info.status, info.points_count)
    if not target_rules:
        assert info.points_count == len(chunks), \
            f"포인트 수 불일치: {info.points_count} != {len(chunks)}"


if __name__ == "__main__":
    main()
