"""설정·상수. .env는 저장소 루트(커밋 금지)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_RAW = ROOT / "data" / "raw"
DATA_DIR = ROOT / "data"

BASE = "https://rule.ulsan.ac.kr"
SSO_LOGIN_PROCESS = "https://s.ulsan.ac.kr/authentication/idpw/loginProcess"

URL_HOME = f"{BASE}/lmxsrv/member/ulsanHome.do"
URL_MAIN = f"{BASE}/lmxsrv/main/main.do"
URL_TREE = f"{BASE}/lmxsrv/law/lawTreeNodes.do"
URL_LIST = f"{BASE}/lmxsrv/law/lawListManager_areaC.do"
URL_DATE_SEARCH = f"{BASE}/lmxsrv/search/dateLawSerach_areaC.do"
URL_CONTENT = f"{BASE}/lmxsrv/law/lawFullContent.do"
URL_TITLE = f"{BASE}/lmxsrv/law/lawFullLawTitle.do"
URL_VIEW = f"{BASE}/lmxsrv/law/lawFullView.do"
URL_FILEDOWN = f"{BASE}/lmxsrv/fileDown.do"

# 기대 수량 (2026-08-06 실측, 무결성 검증 기준)
EXPECT_CURRENT = 463   # 현행 규정
EXPECT_FORMS = 338     # 서식 파일
EXPECT_HISTORY = 3302  # 연혁 전문

# lawFullContent hseq=0 빈 페이지가 5,667자 → 이보다 약간 큰 값 미만이면 의심
EMPTY_CONTENT_THRESHOLD = 6500

MIN_DELAY = 0.5
MAX_DELAY = 1.0


def load_env(path: Path = ROOT / ".env") -> dict:
    """.env(있으면) + 환경변수. 같은 키는 환경변수가 이긴다(컨테이너·CI에서 파일 없이 쓰기)."""
    env = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    env.update(os.environ)
    return env
