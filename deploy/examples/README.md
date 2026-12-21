# 예시: 워커 여러 대 + nginx + NVIDIA MPS

기본 구성(`uou-rule-mcp.service` 한 대)으로 충분하지 않을 때 쓰는 구성입니다.
운영 서버(RTX 3090 한 장)에서 실제로 쓰는 설정이며, 동시 요청 처리량이
4.1 → 10.7 req/s로 올랐습니다. 측정과 배경은 [README-workers.md](README-workers.md)에 있습니다.

```
HTTPS 프록시 → 127.0.0.1:8766 (nginx, least_conn)
                   ├→ 127.0.0.1:8771  워커1 ┐
                   ├→ 127.0.0.1:8772  워커2 │  같은 GPU를 MPS로 공유
                   ├→ 127.0.0.1:8773  워커3 │  (워커당 GPU 약 2.5GB, RSS 약 3.2GB)
                   └→ 127.0.0.1:8774  워커4 ┘
```

| 파일 | 설치 위치 |
|---|---|
| `uou-rule-mcp-worker@.service` | `deploy/install-units.sh examples/uou-rule-mcp-worker@.service` |
| `nvidia-mps.service` | `deploy/install-units.sh examples/nvidia-mps.service` |
| `nginx-uou-mcp.conf` | `/etc/nginx/conf.d/uou-mcp.conf` (sudo) |

```bash
deploy/install-units.sh examples/nvidia-mps.service examples/uou-rule-mcp-worker@.service
systemctl --user disable --now uou-rule-mcp          # 단일 서버는 끈다(같은 8766을 nginx가 쓴다)
systemctl --user enable --now nvidia-mps
for p in 8771 8772 8773 8774; do systemctl --user enable --now uou-rule-mcp-worker@$p; done
sudo cp deploy/examples/nginx-uou-mcp.conf /etc/nginx/conf.d/uou-mcp.conf
sudo nginx -t && sudo systemctl reload nginx
```

- 워커 수를 바꾸면 `nginx-uou-mcp.conf`의 `server` 줄과 `nvidia-mps.service`의 `Before=` 줄을 맞춥니다.
- 자동 갱신은 실행 중인 `uou-rule-mcp-worker@*`를 찾아 **한 대씩** 재기동합니다(무중단).
  색인할 때 GPU가 모자라면 워커 한 대를 잠시 내려 메모리를 빌립니다.
- 서버는 무상태(`stateless_http=True`)로 돌기 때문에 요청이 어느 워커로 가도 됩니다.
