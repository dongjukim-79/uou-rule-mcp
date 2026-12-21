#!/usr/bin/env bash
# systemd user 유닛 설치 — deploy/의 *.service·*.timer에 적힌 @REPO@를 이 저장소의 실제 경로로
# 바꿔 ~/.config/systemd/user/ 에 넣는다. 저장소를 어디에 받든 그대로 쓸 수 있게 하려는 것.
#
# 사용:  deploy/install-units.sh [--dry-run] [유닛파일 ...]     (유닛을 안 주면 전부)
#        예시 유닛도 경로로 줄 수 있다:  deploy/install-units.sh examples/uou-rule-mcp-worker@.service
#        내용이 같은 유닛은 건드리지 않는다. 켜기는 직접:  systemctl --user enable --now <타이머>
# 사용자 세션 밖(재부팅 직후 등)에서도 돌게 하려면 한 번:  sudo loginctl enable-linger "$USER"
set -euo pipefail
REPO=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)
DEST=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
DRY=0
[ "${1:-}" = "--dry-run" ] && { DRY=1; shift; }

cd "$REPO/deploy"
units=("$@"); [ ${#units[@]} -eq 0 ] && units=(*.service *.timer)
mkdir -p "$DEST"
changed=0
for u in "${units[@]}"; do
    [ -f "$u" ] || { echo "  없음: $u"; continue; }
    name=$(basename "$u")
    rendered=$(sed "s#@REPO@#$REPO#g" "$u")
    if [ -f "$DEST/$name" ] && [ "$rendered" = "$(cat "$DEST/$name")" ]; then
        echo "  같음  $name"; continue
    fi
    state=$([ -f "$DEST/$name" ] && echo "변경" || echo "새로")
    echo "  $state  $name"
    changed=1
    [ $DRY -eq 1 ] || printf '%s\n' "$rendered" > "$DEST/$name"
done
if [ $DRY -eq 0 ] && [ $changed -eq 1 ]; then
    systemctl --user daemon-reload && echo "daemon-reload 완료 (켜기·재시작은 직접)"
fi
echo "저장소: $REPO → $DEST"
