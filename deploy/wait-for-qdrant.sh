#!/usr/bin/env bash
# Qdrant가 응답할 때까지 대기 — systemd ExecStartPre 용.
#
# Qdrant는 docker 컨테이너로 따로 돈다(deploy/docker-compose.yml 또는 기존 인스턴스).
# 사용자 유닛은 시스템 유닛(docker.service)에 Requires=를 걸 수 없으므로,
# 부팅 직후 컨테이너가 뜨기 전에 서버가 먼저 기동해 색인을 못 찾는 것을
# 여기서 막는다.
set -u

URL="${QDRANT_URL:-http://localhost:6333}/readyz"
TIMEOUT="${QDRANT_WAIT_SECS:-120}"
DEADLINE=$((SECONDS + TIMEOUT))

until curl -fsS -o /dev/null --max-time 3 "$URL"; do
    if ((SECONDS >= DEADLINE)); then
        echo "Qdrant 준비 실패(${TIMEOUT}초 초과): $URL" >&2
        exit 1
    fi
    sleep 2
done

echo "Qdrant 준비 완료: $URL"
