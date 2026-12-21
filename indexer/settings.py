"""색인·검색 설정 (RTX 3090)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHUNKS_DIR = ROOT / "data" / "chunks"
CHUNK_FILES = [CHUNKS_DIR / "provisions.jsonl", CHUNKS_DIR / "annexes.jsonl"]

QDRANT_URL = os.environ.get("QDRANT_URL", "http://localhost:6333")


def _dotenv(key: str) -> str:
    """환경변수 → 없으면 저장소 .env에서 읽는다(워커·갱신기가 .env를 export하지 않으므로)."""
    v = os.environ.get(key)
    if v:
        return v
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith(key + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


# Qdrant API 키 (2026-09-28 도입). 같은 Qdrant에 다른 컬렉션이 함께 있을 때 권한을 나누려는 것.
#   검색(워커) = 읽기 전용 키 QDRANT_API_KEY / 색인(build_index) = 관리 키 QDRANT_ADMIN_API_KEY
# 둘 다 비어 있으면 무인증 접속(키 도입 전 호환).
QDRANT_API_KEY = _dotenv("QDRANT_API_KEY") or None
QDRANT_ADMIN_API_KEY = _dotenv("QDRANT_ADMIN_API_KEY") or QDRANT_API_KEY
COLLECTION = os.environ.get("QDRANT_COLLECTION", "uou_rules")
# 검색 장치: auto(GPU 있으면 GPU, 없으면 CPU) / cuda / cpu. CPU는 fp16 없이 돌고 느리다.
SEARCH_DEVICE = (_dotenv("SEARCH_DEVICE") or "auto").strip().lower()

EMBED_MODEL = "BAAI/bge-m3"            # dense 1024 + sparse(lexical weights)
RERANK_MODEL = "BAAI/bge-reranker-v2-m3"
DENSE_DIM = 1024
BATCH_SIZE = int(os.environ.get("EMBED_BATCH", "32"))
MAX_LENGTH = 1024                       # 별표 청크 p95≈6천자 → 토큰 여유

# 하이브리드 1차 후보(dense·sparse 각각). 융합 순위를 좌우한다.
#
# 30 → 60으로 올렸다(2026-08-08). 별표를 행 단위로 재청킹하면서 위임전결표 청크가
# 127 → 145개로 늘자, 정답이 융합 후보 **31위**로 밀려 RERANK_K=30 컷오프 바로 밖에
# 떨어졌다("등록 및 수강 신청지침" 미검출). 리랭커는 그 청크를 이미 정확히 평가하고
# 있었으므로(별표 한정 검색에서 1위), 도달만 시키면 곧바로 1위가 된다.
#
# **리랭킹 비용은 늘지 않는다** — RERANK_K가 따로 자르므로 GPU 부하는 그대로고
# Qdrant 검색만 몇 밀리초 는다. 100으로 더 올려도 결과는 60과 같았다.
PREFETCH_K = int(os.environ.get("PREFETCH_K", "60"))
# 리랭커 입력 후보 수.
# **줄이지 말 것** — 처리량은 오르지만 검색 품질이 눈에 띄게 나빠지는 것을 실사용에서
# 확인했다(2026-08-07). 처리량이 필요하면 워커를 늘린다.
# **올리지도 말 것** — 40으로 올렸더니 별표는 살아났지만 리랭커가 보는 경쟁자가 늘어
# 조문 1문항이 5위 → 6위로 밀렸다(Recall@5 0.98 → 0.97). 같은 목적이면 PREFETCH_K를
# 올리는 쪽이 낫다 — 후보의 질만 개선하고 리랭킹 비용은 건드리지 않는다(2026-08-08).
RERANK_K = int(os.environ.get("RERANK_K", "30"))
TOP_K = int(os.environ.get("TOP_K", "10"))     # 최종 반환

# --- 리랭킹 자원 상한 (2026-08-08 추가) ---
# 길이 제한 없이 후보 전문을 넘기면 별표 청크(최대 1.4만 자)에서 토큰이 폭발한다.
# 동시 요청이 겹치면 그 배수로 메모리를 쓰다 서버가 죽는다(4명 동시 접속 시 실측).
RERANK_MAX_LENGTH = int(os.environ.get("RERANK_MAX_LENGTH", "512"))   # 토큰
RERANK_TEXT_CHARS = int(os.environ.get("RERANK_TEXT_CHARS", "1200"))  # 사전 절단(자)
RERANK_BATCH = int(os.environ.get("RERANK_BATCH", "16"))              # 고정 배치
# GPU를 동시에 쓰는 검색 수. 1이면 완전 직렬(가장 안전), 2~3이면 처리량이 늘지만
# 순간 메모리 사용도 그만큼 늘어난다.
SEARCH_CONCURRENCY = int(os.environ.get("SEARCH_CONCURRENCY", "2"))
