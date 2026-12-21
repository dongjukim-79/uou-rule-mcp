# 직접 운영하기

> 이 문서는 **규정 MCP 서버를 직접 설치해 운영하려는 사람**을 위한 것입니다.
> 이미 운영 중인 서버의 커넥터 주소를 공유받았다면 설치할 필요가 없습니다 — [이용 안내](../README.md)를 보십시오.

## 구성

```
규정관리시스템 ──수집(crawler)──▶ data/raw ──청킹(chunker)──▶ data/chunks
                                                         │
                     BGE-M3 임베딩(indexer) ──▶ Qdrant(dense + sparse)
                                                         │
          Claude 등 ◀── HTTPS ── 리버스 프록시 ◀── MCP 서버(mcp_server, FastMCP)
                                                         ▲
                      매일 변경 감지·증분 갱신(updater, systemd 타이머)
```

## 요구 사항

| 항목 | 내용 |
|---|---|
| OS | Linux (Ubuntu 22.04 이상에서 확인). 맥·WSL2도 동작하나 자동 갱신 유닛은 systemd 전용 |
| Python | 3.10 이상 (운영은 3.12) |
| Docker | Qdrant 실행용 |
| Node.js | 별표·서식(HWP) → Markdown 변환용 [`kordoc`](https://www.npmjs.com/package/kordoc) |
| GPU | **권장.** NVIDIA GPU 메모리 약 2.5GB. 없으면 CPU로 동작하나 검색 한 번에 8~20초 |
| 디스크 | 약 10GB (모델 6.5GB, 수집 원본 0.5GB) |
| 메모리 | 서버 프로세스 약 3~8GB |

GPU에서는 검색 한 번이 0.2초 안팎입니다. CPU로만 돌린다면 `.env`에 `RERANK_K=10`을 두면
약 8초로 줄어듭니다(리랭킹 후보를 줄이는 대신 정확도가 조금 떨어집니다).

## 빠른 시작

단계별 자세한 절차는 [설치 안내](INSTALL_GUIDE.md)에 있습니다.

```bash
git clone https://github.com/dongjukim-79/uou-rule-mcp.git UOU_Rule_MCP && cd UOU_Rule_MCP
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.lock          # 검증된 버전 그대로
npm install -g kordoc                     # 별표 변환
cp .env.example .env                      # MCP_PATH를 새로 만들어 넣는다(아래)
python3 -c "import secrets; print('/mcp-'+secrets.token_hex(8))"

(cd deploy && docker compose up -d)       # Qdrant

# 최초 구축 (수집 1~2시간, 대부분 연혁 내려받기)
python3 -m crawler.main --full --with-history
python3 -m chunker.build
python3 -m updater.convert_annexes
python3 -m chunker.annex_build
python3 -m indexer.build_index
python3 -c 'from updater.run_update import rebuild_history_index; rebuild_history_index()'

python3 -m mcp_server.server              # http://127.0.0.1:8766{MCP_PATH}/mcp
```

브라우저로 `http://127.0.0.1:8766{MCP_PATH}`를 열면 **이용 안내 페이지**(커넥터 주소·등록 방법)가 나옵니다.
Claude 웹·데스크톱 커넥터는 **HTTPS 주소**를 요구하므로, 외부에서 쓰려면 리버스 프록시
(nginx + 인증서, Tailscale Funnel 등)를 앞에 둡니다.

## 수집에 대해

- **로그인 없이** 규정관리시스템의 외부 공개 목록을 수집합니다. 비로그인 목록에 나오지 않는
  일부 규정(2026-11 기준 2건)은 수집되지 않습니다.
- 요청 사이에 0.5~1초를 쉬고, User-Agent로 `uou-rule-mcp/1.0`을 밝힙니다. 최초 전체 수집 외에는
  매일 바뀐 규정만 가져옵니다.
- `.env`에 규정관리시스템 계정(`RULE_USER_ID`·`RULE_USER_PW`)을 넣으면 로그인해 수집합니다.
  이 경우 비공개 목록의 규정까지 들어오므로 **외부에 공개하는 서버에서는 쓰지 마십시오.**
  로그인에 실패하면 계정 잠김을 막으려고 즉시 멈추며 재시도하지 않습니다.

## 운영

- 자동 갱신(매일 변경 감지, 월 1회 전수 점검, 별표 링크 점검, 신선도 점검):
  [deploy/README.md](../deploy/README.md)
- 처리량이 필요하면 워커 여러 대 + nginx + NVIDIA MPS: [deploy/examples/](../deploy/examples/)
- 접근 통제: 커넥터 주소의 `MCP_PATH`(무작위 경로)가 사실상 접근 키입니다. 주소를 아는 사람은
  누구나 쓸 수 있으므로 공유 범위를 정해 두고, 더 엄격한 통제가 필요하면 프록시에서
  IP 제한·인증을 거십시오.
