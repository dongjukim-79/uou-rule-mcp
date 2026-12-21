"""실패 알림 — systemd OnFailure에서 호출되어 Home Assistant로 푸시한다.

여기까지 오면 갱신이나 신선도 점검이 실패한 것이다. 이 경로가 없으면 실패가 로그에만
남아 아무도 모른다(2026-09-01~03: 사흘간 규정 갱신이 멈춘 것을 사람이 먼저 발견했다).

사용법: python3 -m updater.notify <실패한 유닛명>
자격증명은 .env의 HA_URL · HA_TOKEN · HA_NOTIFY_SERVICE. 없으면 로그만 남기고 조용히 끝낸다
(알림 설정이 없다고 해서 실패 처리를 또 실패시키지 않는다).
"""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env() -> dict:
    """.env(있으면) + 환경변수. 같은 키는 환경변수가 이긴다 — crawler.config.load_env와 같은 규칙."""
    env = {}
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip().strip('"').strip("'")
    env.update(os.environ)
    return env


def recent_log(unit: str, lines: int = 12) -> str:
    """실패한 유닛의 최근 저널. 원인을 푸시 본문에 같이 실어 보낸다."""
    try:
        r = subprocess.run(["journalctl", "--user", "-u", unit, "-n", str(lines),
                            "--no-pager", "-o", "cat"],
                           capture_output=True, text=True, timeout=20)
        out = (r.stdout or "").strip()
    except Exception:  # noqa: BLE001
        out = ""
    if not out:
        return ""
    keep = [ln for ln in out.splitlines() if ln.strip()][-6:]
    return "\n".join(keep)[:700]


# 유닛별 알림 제목·설명. 없는 유닛은 갱신 실패 문구를 쓴다.
MESSAGES = {
    # 10분 점검은 문제를 직접 알린다. 여기로 오는 건 점검 스크립트 자체가 죽은 경우뿐이다.
    "uou-rule-reach": ("울산대 규정 MCP 점검 스크립트 오류",
                       "10분 점검(외부 접속·검색·Claude 오류) 자체가 실패했습니다. 점검이 멈춘 상태입니다."),
    "uou-rule-kernel-check": ("3090 커널·드라이버 점검 스크립트 오류",
                              "월간 커널·드라이버 점검 자체가 실패했습니다. deploy/kernel-nvidia-update.sh check 를 직접 실행해 보세요."),
    "uou-rule-freshness": ("울산대 규정 색인 점검 이상",
                           "09시 색인 상태 점검에서 이상을 찾았습니다(갱신 작업 자체는 성공했을 수 있음)."),
    "uou-rule-annex-links": ("울산대 규정 별표 링크 복구 실패",
                             "열리지 않는 별표 링크를 자동으로 고치지 못했습니다."),
}


def push(title: str, message: str) -> bool:
    """Home Assistant 푸시. 자격증명이 없거나 전송이 실패해도 예외를 올리지 않는다."""
    env = load_env()
    url, token = env.get("HA_URL"), env.get("HA_TOKEN")
    service = env.get("HA_NOTIFY_SERVICE", "")
    if not (url and token and service):
        print("[notify] HA 자격증명이 없어 푸시를 건너뜁니다 (.env: HA_URL/HA_TOKEN/HA_NOTIFY_SERVICE)")
        return False
    payload = json.dumps({"title": title, "message": message}).encode("utf-8")

    # 클러스터 규약: HA_NOTIFY_SERVICE에는 서비스 이름만 둔다(예: mobile_app_내폰).
    # 도메인까지 적힌 값(notify.xxx)도 받아 준다.
    domain, _, name = service.rpartition(".")
    endpoint = f"{url.rstrip('/')}/api/services/{domain or 'notify'}/{name}"
    req = urllib.request.Request(endpoint, data=payload, method="POST", headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            print(f"[notify] 푸시 전송됨 ({r.status})")
            return True
    except (urllib.error.URLError, OSError) as e:  # noqa: BLE001
        print(f"[notify] 푸시 실패: {e}")
        return False


def main() -> int:
    unit = sys.argv[1] if len(sys.argv) > 1 else "(알 수 없음)"
    detail = recent_log(unit)
    print(f"[notify] 실패 유닛: {unit}")
    if detail:
        print(detail)
    base = unit.split("@")[0].removesuffix(".service")
    title, desc = MESSAGES.get(base, ("울산대 규정 갱신 실패", "규정 색인이 갱신되지 않았습니다."))
    body = f"{unit} 실패 — {desc}"
    if detail:
        body += "\n\n" + detail
    push(title, body)
    # 알림 실패가 다시 OnFailure를 부르는 고리를 만들지 않도록 항상 0으로 끝낸다.
    return 0


if __name__ == "__main__":
    sys.exit(main())
