# 설치 안내 (직접 운영하는 분용)

> 운영 중인 서비스의 커넥터 주소를 공유받았다면 설치할 필요가 없습니다 — [이용 안내](../README.md)를 보십시오.

리눅스(Ubuntu 22.04 이상) 기준입니다. 맥·WSL2 차이는 각 단계 끝에 적었습니다.
모델 다운로드와 최초 수집을 포함해 2~3시간 걸립니다(대부분 기다리는 시간).

---

## 0. 사전 준비

| 항목 | 요구 사항 |
|---|---|
| OS | Ubuntu 22.04 LTS 이상 (맥 13+, 윈도우는 WSL2) |
| Python | 3.10 이상 |
| Docker | Qdrant 실행용 |
| Node.js | 18 이상 — 별표·서식 변환(`kordoc`) |
| GPU | 선택. NVIDIA 약 2.5GB. 없으면 CPU(검색당 8~20초) |
| 디스크 | 여유 10GB 이상 |

```bash
# 리눅스
sudo apt update && sudo apt install -y python3-venv docker.io git nodejs npm
sudo usermod -aG docker $USER      # 다시 로그인해야 적용

# 맥: Homebrew + Docker Desktop
brew install python@3.12 node && brew install --cask docker
```

---

## 1. 소스와 Python 환경

```bash
git clone https://github.com/dongjukim-79/uou-rule-mcp.git ~/UOU_Rule_MCP && cd ~/UOU_Rule_MCP
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.lock     # 운영에서 검증한 버전 그대로
npm install -g kordoc                # 별표(HWP) → Markdown
```

`requirements.lock`은 리눅스·CUDA 환경에서 고정한 목록입니다. 맥 등에서 설치가 안 되면
범위만 적은 목록으로 설치합니다:

```bash
pip install -r indexer/requirements.txt -r mcp_server/requirements.txt \
            requests beautifulsoup4 lxml pyhwp
```

> **맥(Apple Silicon)**: GPU(MPS)를 쓰지 않고 CPU로 검색합니다. 동작에는 문제없습니다.

---

## 2. 설정 파일(.env)

```bash
cp .env.example .env
python3 -c "import secrets; print('/mcp-'+secrets.token_hex(8))"   # 이 값을 MCP_PATH에
```

꼭 바꿀 것은 `MCP_PATH` 하나입니다. 커넥터 주소에 들어가며 **사실상 접근 키**이므로
예시 값을 그대로 쓰지 마십시오. 나머지는 `.env.example`의 설명을 참고합니다.

---

## 3. Qdrant

```bash
(cd deploy && docker compose up -d)
curl -s localhost:6333/readyz        # "all shards are ready"
```

이미 쓰는 Qdrant가 있으면 그것을 써도 됩니다(`uou_rules` 컬렉션만 추가됩니다).
API 키를 켠 Qdrant라면 `.env`에 `QDRANT_API_KEY`(검색)와 `QDRANT_ADMIN_API_KEY`(색인)를 넣습니다.

---

## 4. 수집 (1~2시간)

```bash
python3 -m crawler.main --enumerate-only        # 목록만 확인(수 초)
python3 -m crawler.main --pilot 5               # 5건 시험
python3 -m crawler.main --full --with-history   # 전체 + 연혁
```

- 로그인 없이 외부 공개 목록을 수집합니다(현행 규정 약 460건, 연혁 약 3,300건).
- 요청 사이에 0.5~1초를 쉽니다. 시간 대부분은 연혁 내려받기입니다.
- 산출물: `data/raw/<규정번호>_<SEQ>/`, 점검 보고서: `data/collect_report.json`

> 계정으로 수집하려면 `.env`에 `RULE_USER_ID`·`RULE_USER_PW`를 넣고
> `python3 -m crawler.main --login-only`로 먼저 확인합니다. 로그인에 실패하면 **재시도하지 말고**
> 원인을 확인하십시오(반복 실패는 캡차·계정 잠금으로 이어집니다).

---

## 5. 청킹과 별표 변환 (수 분)

```bash
python3 -m chunker.build             # 조문 청크 + 별표 참조 목록
python3 -m updater.convert_annexes   # 별표·서식 HWP → Markdown (kordoc)
python3 -m chunker.annex_build       # 별표 청크
```

`kordoc`이 없으면 경고만 남기고 넘어가며, 그 경우 별표는 검색되지 않습니다.

---

## 6. 색인 (GPU 수 분 / CPU 30분 이상)

```bash
python3 -m indexer.build_index --dry-run   # 청크 수 확인
python3 -m indexer.build_index             # 전량 색인
python3 -m indexer.search "일반휴학 기간은 최대 몇 학기인가"
```

첫 실행 때 모델(BAAI/bge-m3, BAAI/bge-reranker-v2-m3, 합계 약 6.5GB)을 내려받습니다.

자동 갱신의 변경 감지 기준을 만들어 둡니다:

```bash
python3 -c 'from updater.run_update import rebuild_history_index; rebuild_history_index()'
```

---

## 7. MCP 서버

```bash
python3 -m mcp_server.server
```

다른 터미널에서 확인합니다:

```bash
P=$(grep '^MCP_PATH=' .env | cut -d= -f2)
curl -s -X POST "localhost:8766$P/mcp" \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"t","version":"0"}}}'
```

`serverInfo`가 오면 정상입니다. 브라우저로 `http://127.0.0.1:8766$P`를 열면 이용 안내 페이지가
나옵니다.

상시 구동(systemd user):

```bash
deploy/install-units.sh uou-rule-mcp.service     # 저장소 경로를 채워 ~/.config/systemd/user/에 설치
systemctl --user enable --now uou-rule-mcp
sudo loginctl enable-linger "$USER"              # 로그아웃·재부팅 뒤에도 유지
```

> **맥**: systemd 대신 `launchd`, `pm2`, `tmux` 등을 씁니다. **WSL2**: systemd를 켜면 위 절차 그대로.

---

## 8. 외부 공개 (HTTPS)

서버는 127.0.0.1에만 열고, 앞에 HTTPS 리버스 프록시를 둡니다. Claude 웹·데스크톱 커넥터는
**HTTPS 주소만** 받습니다.

nginx 예시:

```nginx
server {
    listen 443 ssl;
    server_name rules.example.org;
    ssl_certificate     /etc/letsencrypt/live/rules.example.org/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/rules.example.org/privkey.pem;

    location /mcp-xxxxxxxxxxxxxxxx {             # .env의 MCP_PATH
        proxy_pass http://127.0.0.1:8766;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header Connection "";          # 스트리밍(SSE) 유지
        proxy_buffering off;
        proxy_read_timeout 300s;
    }
}
```

도메인·인증서가 없다면 [Tailscale Funnel](https://tailscale.com/kb/1223/funnel)로도 HTTPS 주소를
얻을 수 있습니다: `tailscale funnel --bg 8766`.

`.env`의 `PUBLIC_URL`을 공개 주소로 두면 안내 페이지가 그 주소로 커넥터 URL을 보여 줍니다
(비우면 요청이 들어온 주소로 만듭니다).

커넥터 주소: `https://<공개 호스트><MCP_PATH>/mcp`

---

## 9. 자동 갱신 (권장)

```bash
deploy/install-units.sh
systemctl --user enable --now uou-rule-update.timer uou-rule-update-full.timer \
                              uou-rule-annex-links.timer uou-rule-freshness.timer
python3 -m updater.run_update --dry-run          # 동작 확인
```

무엇이 언제 도는지, 실패하면 어떻게 되는지는 [deploy/README.md](../deploy/README.md)에 있습니다.
