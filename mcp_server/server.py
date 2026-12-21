"""울산대학교 규정 검색 MCP 서버 (FastMCP, HTTP).

실행: .venv/bin/python -m mcp_server.server
바인드: 127.0.0.1:{MCP_PORT} 경로 {MCP_PATH}/mcp (둘 다 .env)
공개: HTTPS 리버스 프록시(nginx·Tailscale Funnel 등) 뒤에 둔다 → https://<공개 호스트>{MCP_PATH}/mcp
"""
import logging
import os
import threading
import time
from pathlib import Path

from fastmcp import FastMCP

from .data_store import Store
from .links import annex_url, context_url, provision_url, rule_url
try:   # 사용량 기록·대시보드 — 운영 전용 모듈(공개판에는 없다). 없으면 기록하지 않는다.
    from . import usage
except ImportError:
    usage = None

log = logging.getLogger("mcp_server")
ROOT = Path(__file__).resolve().parent.parent


def _env() -> dict:
    env = {}
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    env.update(os.environ)
    return env


mcp = FastMCP(
    "uou-rules",
    instructions=(
        "울산대학교 현행 규정 전체(조 단위 청크) 검색 서버입니다. "
        "규정 관련 질문에는 반드시 search_rule로 근거 조문을 찾고, 조문 원문을 "
        "인용해 답하십시오. 검색 결과가 부족하면 질의어를 바꿔 재검색하고, "
        "조 전체 맥락이 필요하면 get_provision(include_neighbors=True) 또는 "
        "get_rule_full을 사용하십시오. 별표·서식은 kind='annex'로 검색됩니다. "
        "개정 연혁은 get_rule_history로 확인합니다.\n\n"
        "별표 결과의 section은 그 표가 어느 조직의 것인지를 나타냅니다. 위임전결표처럼 "
        "부서별 표가 수십 개 들어 있는 별표에서는 같은 문구의 행이 여러 부서에서 나오므로, "
        "점수 1위를 그대로 인용하지 말고 section이 질문자가 물은 조직과 맞는지 확인한 뒤 "
        "답에 소속을 함께 밝히십시오. 조직이 특정되지 않은 질문이면 후보별 section과 답을 "
        "나란히 제시하십시오.\n\n"
        "alignment_lost가 true인 별표 결과는 원본 변환 과정에서 표시(○)와 항목의 대응이 "
        "소실된 표입니다. 어떤 업무가 그 표에 있는지는 알 수 있지만 **누가 전결하는지는 "
        "읽어낼 수 없습니다.** 이런 결과에서 특정 결재권자를 단정하지 말고, 해당 항목이 그 "
        "표에 있다는 사실과 url(첨부 원문)을 안내해 질문자가 직접 확인하게 하십시오.\n\n"
        "other_sections가 붙어 있으면 같은 질의에 서로 다른 조직의 표가 걸렸다는 뜻입니다. "
        "**앞선 대화에서 어떤 조직이 언급됐더라도 그것을 이번 질문의 조건으로 이어받지 "
        "마십시오.** 이번 질문에 조직이 명시되지 않았으면 하나를 고르지 말고 조직별 답을 "
        "모두 제시한 뒤 소속을 되물으십시오. 매 질문마다 새로 검색하고, 답변 범위는 그 "
        "질문에 쓰인 말로만 정하십시오.\n\n"
        "조문을 인용할 때는 도구 응답의 url(조문은 규정 원문, 별표는 첨부 뷰어)을 함께 제시해 "
        "질문자가 원문을 확인할 수 있게 하십시오. url은 완성된 주소이므로 **그대로** 쓰고 "
        "편집하거나 다른 주소와 조합하지 마십시오."
    ),
)

# 도구 호출·연결 시작을 data/usage/usage.db에 남긴다(사용량 대시보드용). 기록 실패는 호출을 막지 않는다.
if usage is not None:
    mcp.add_middleware(usage.middleware())

store = Store()
searcher = None  # lazy — 첫 검색 시 로드(기동 빠르게), 이후 상주


_searcher_lock = threading.Lock()


def _searcher():
    """검색 스택(bge-m3 + 리랭커) 지연 로딩. 예열 스레드와 첫 질의가 겹쳐도 1회만 로드."""
    global searcher
    with _searcher_lock:
        if searcher is None:
            log.info("Searcher 로딩(bge-m3 + reranker)...")
            import sys
            sys.path.insert(0, str(ROOT))
            from indexer.search import Searcher
            searcher = Searcher(with_reranker=True)
            log.info("Searcher 준비 완료")
    return searcher


def _warmup():
    """예열 스레드 본체. MCP_WARM_SEARCH=1이면 모델 적재 뒤 실제 검색도 한 번 돌린다.

    일부 GPU 환경은 적재가 끝나도 첫 검색이 40초 넘게 걸려(2026-11-02 실측) 첫 사용자가 그 시간을
    맞게 된다. 값을 넣지 않으면 모델 적재까지만 한다.
    """
    s = _searcher()
    if os.environ.get("MCP_WARM_SEARCH") != "1":
        return
    started = time.monotonic()
    try:
        s.search("일반휴학 기간은 최대 몇 학기인가")
        log.info("첫 검색 예열 완료 %.1f초", time.monotonic() - started)
    except Exception:
        log.exception("첫 검색 예열 실패 — 첫 사용자 검색이 느릴 수 있음")


def _hit_view(h: dict) -> dict:
    out = _hit_fields(h)
    url = out.get("url")
    if url:
        # 출처를 본문 끝에도 붙인다. 서버 instructions를 시스템 프롬프트에 넣지 않는
        # 클라이언트(LibreChat 사용자 정의 서버 등)에서는 모델이 url 필드를 답변으로
        # 옮기지 않는다(2026-09-13 실측, Qwen3.8-27B) — 인용할 본문 바로 옆에 두면 따라온다.
        # 같은 주소를 반복할 뿐이라 url 하나만 준다는 원칙(아래)은 그대로다.
        out["text"] = f"{out['text']}\n\n출처: {url}"
    return out


def _hit_fields(h: dict) -> dict:
    out = {
        "chunk_id": h["chunk_id"],
        "rule_no": h.get("rule_no"),
        "rule_title": h.get("rule_title"),
        "kind": h.get("kind"),
        "article_no": h.get("article_no"),
        "article_title": h.get("article_title"),
        "book": h.get("book"),
        "chapter": h.get("chapter"),
        "effective_date": h.get("effective_date"),
        "score": round(h.get("rerank_score", h.get("score", 0.0)), 4),
        "text": h["text"],
    }
    # 별표 소속("16. 의과대학 교학행정국 … / ② 교육지원팀").
    # 위임전결표 하나에 부서별 표가 100개 넘게 들어 있어, 이게 없으면 같은 문구의
    # 행이 여러 부서에서 나와 **다른 부서의 답**을 인용하게 된다.
    # 검색 본문에는 넣지 않는다(넣으면 후보 검색에서 표가 조문에 밀린다 — 2026-08-08 실측).
    if h.get("section"):
        out["section"] = h["section"]
    # 표시(○)와 항목의 대응이 소실된 표. HWP 원본에서는 세로로 맞춰져 있었으나
    # 변환 과정에서 빈 줄이 사라져 복원할 수 없다(별표 청크의 11%).
    # 여기서 전결권자를 읽어내면 틀린 답이 된다 — 모델에게 알려 단정하지 않게 한다.
    if h.get("kind") == "annex" and h.get("aligned") is False:
        out["alignment_lost"] = True
    # 원문 링크(교차검증용) — **url 하나만** 준다.
    # Claude Desktop 커넥터는 url 필드 하나만 자동 인용(Sources)으로 렌더링하므로
    # 링크를 여럿 주면 노출되지 않거나 모델이 주소를 섞어 깨진 링크를 만든다(2026-08-08 실측).
    # 규정 전체 맥락이 필요하면 context_url()을 별도 도구로 노출하는 편이 낫다.
    if h.get("kind") == "annex":
        # 별표는 첨부파일이라 조문 링크로 열리지 않는다. 첨부 뷰어로 보낸다.
        url = annex_url(h.get("source_file"))
        if url:
            out["url"] = url
            return out
    seq, hseq = h.get("rule_seq"), h.get("hseq")
    if seq and hseq:
        # 규정 전체 본문을 띄우고 **해당 조로 스크롤**한다(lawFullContent + #앵커).
        # 전문 뷰어(lawFullView)는 iframe 껍데기라 부모 URL로 조를 지정할 수 없지만,
        # 안쪽 프레임인 lawFullContent는 앵커가 동작한다 — 조문 앞뒤 맥락을 함께 보면서
        # 해당 조로 바로 이동하므로 교차검증에 가장 낫다.
        #   …/lawFullContent.do?SEQ=87&SEQ_HISTORY=3292#c020000000  (제20조)
        # 조문만 보여주려면 provision_url(), 목차·개정정보가 필요하면 rule_url().
        out["url"] = context_url(seq, hseq, h.get("article_no"))
    return out


def _mark_section_conflicts(views: list[dict]) -> None:
    """같은 질의에 서로 다른 조직의 별표가 함께 걸리면 각 결과에 경쟁 조직을 적어준다.

    맥락 오염 대책이다. 앞선 대화에서 특정 조직이 언급되면 모델이 그 조직으로 단정해
    버리는데(2026-08-08 실측: 이어진 대화에서 "의과대학 교육지원팀"만 답), 지시문은
    이전 턴에 묻혀 힘을 잃는다. **이 필드는 이번 응답 안에 있으므로 묻히지 않는다.**
    "선택지가 여럿"이라는 사실을 서버가 계산해서 넘기는 것이라 프롬프트보다 강하다.
    """
    secs = list(dict.fromkeys(
        v["section"] for v in views if v.get("kind") == "annex" and v.get("section")))
    if len(secs) < 2:
        return
    for v in views:
        if v.get("kind") == "annex" and v.get("section"):
            v["other_sections"] = [s for s in secs if s != v["section"]]


@mcp.tool
def search_rule(query: str, top_k: int = 8, kind: str | None = None,
                rule_no: str | None = None) -> list[dict]:
    """규정 조문 하이브리드 검색(BGE-M3 dense+sparse + 리랭킹).

    별표 결과에는 section(소속 표) 필드가 붙습니다. 위임전결표처럼 한 별표에
    부서별 표가 100개 넘게 들어 있는 경우가 있어, **같은 문구의 행이 여러 부서에서
    나옵니다.** 점수만 보고 1위를 인용하면 다른 부서의 답을 인용하게 됩니다.
    반드시 section을 읽고 질문자가 물은 조직과 맞는 것을 고르고, 답에 소속을 밝히십시오.
    어느 조직인지 질문에 없으면 후보들의 section과 각각의 답을 함께 제시하십시오.

    답변에는 인용한 조문의 url(본문 끝 "출처:" 줄과 같은 주소)을 출처 링크로 **그대로**
    제시하십시오.

    Args:
        query: 자연어 질의 (예: "일반휴학 기간은 최대 몇 학기인가")
        top_k: 반환 개수 (기본 8)
        kind: 청크 유형 필터 — "article"(조문) / "addenda"(부칙) / "annex"(별표·서식)
        rule_no: 특정 규정 번호로 한정 (예: "3-3-1")
    """
    views = [_hit_view(h) for h in
             _searcher().search(query, top_k=top_k, kind=kind, rule_no=rule_no)]
    _mark_section_conflicts(views)
    return views


@mcp.tool
def get_provision(chunk_id: str, include_neighbors: bool = False) -> dict:
    """조문 청크 원문 조회. include_neighbors=True면 앞뒤 조문 텍스트 포함.
    답변에는 url을 출처 링크로 그대로 제시하십시오.

    Args:
        chunk_id: search_rule이 반환한 chunk_id (예: "3-3-1#제7조(휴학)")
    """
    c = store.by_chunk_id.get(chunk_id)
    if not c:
        return {"error": f"chunk_id 없음: {chunk_id}"}
    out = _hit_view({**c, "score": 1.0})
    if include_neighbors:
        nb = store.neighbors(c)
        out["neighbors"] = {
            k: (store.by_chunk_id[v]["text"] if v else None)
            for k, v in nb.items()
        }
    return out


@mcp.tool
def list_rules(query: str | None = None, book: str | None = None,
               include_repealed: bool = False) -> list[dict]:
    """규정 목록 조회.

    Args:
        query: 규정명 부분 일치 필터 (예: "장학")
        book: 편 필터 (예: "제3편 행정")
        include_repealed: 폐지 규정 포함 여부
    """
    out = []
    for rule_no, r in sorted(store.rules.items()):
        if not include_repealed and r.get("repealed"):
            continue
        if query and query not in r["title"]:
            continue
        s = store.rule_summary(rule_no)
        if book and (s or {}).get("book") != book:
            continue
        if s:
            out.append(s)
    return out


@mcp.tool
def get_rule_full(rule_no: str, part: int = 1, max_chars: int = 30000) -> dict:
    """규정 전문(조문 전체) 조회. 길면 part로 분할 반환.

    Args:
        rule_no: 규정 번호 (예: "2-1-1")
        part: 페이지 번호(1부터)
    """
    arts = store.rule_articles.get(rule_no)
    if not arts:
        return {"error": f"규정 없음(또는 폐지·미색인): {rule_no}"}
    texts = [c["text"] for c in arts]
    pages, buf, n = [], [], 0
    for t in texts:
        if n + len(t) > max_chars and buf:
            pages.append("\n\n".join(buf))
            buf, n = [], 0
        buf.append(t)
        n += len(t)
    if buf:
        pages.append("\n\n".join(buf))
    if part < 1 or part > len(pages):
        return {"error": f"part 범위 밖: 1~{len(pages)}"}
    return {
        **(store.rule_summary(rule_no) or {}),
        "part": part, "parts": len(pages),
        "text": pages[part - 1],
    }


@mcp.tool
def get_rule_history(rule_no: str) -> dict:
    """규정 제·개정 연혁 목록 (시행일·구분). 특정 시점 본문 원문은 아카이브(맥) 보관.

    Args:
        rule_no: 규정 번호 (예: "1-0-1")
    """
    r = store.rules.get(rule_no)
    if not r:
        return {"error": f"규정 없음: {rule_no}"}
    seq = r.get("seq")
    history = [
        {**h, "url": rule_url(seq, h["hseq"])} if seq and h.get("hseq") else h
        for h in r.get("history", [])
    ]
    out = {"rule_no": rule_no, "title": r["title"],
           "repealed": r.get("repealed", False),
           "current_hseq": r.get("current_hseq"),
           "history": history}
    if seq and r.get("current_hseq"):
        out["url"] = rule_url(seq, r["current_hseq"])
    return out


@mcp.tool
def get_annexes(rule_no: str) -> list[dict]:
    """규정의 별표·별지서식 목록과 내용(Markdown 변환본).

    Args:
        rule_no: 규정 번호
    """
    return [_hit_view({**c, "score": 1.0})
            for c in store.rule_annexes.get(rule_no, [])]


def main():
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    env = _env()
    port = int(env.get("MCP_PORT", "8000"))
    path = env.get("MCP_PATH", "/mcp").rstrip("/")
    # 안내 페이지에 보여 줄 공개 주소. PUBLIC_URL(예: https://example.org) 또는 FUNNEL_HOST(호스트만).
    # 둘 다 없으면 요청의 Host로 만든다 — 어디에 띄워도 안내 페이지가 맞는 주소를 보여 준다.
    public_url = (env.get("PUBLIC_URL") or
                  (f"https://{env['FUNNEL_HOST']}" if env.get("FUNNEL_HOST") else "")).rstrip("/")

    # 안내 페이지 — 비밀 경로 루트(GET). 공개 루트("/")에는 아무것도 없음(404).
    from starlette.responses import HTMLResponse, FileResponse, Response
    from .guide import render_guide

    n_rules = sum(1 for r in store.rules.values() if not r.get("repealed"))
    stats = {"rules": n_rules}
    contact = (env.get("GUIDE_CONTACT_NAME", ""), env.get("GUIDE_CONTACT_EMAIL", ""))
    links = {"project": env.get("GUIDE_PROJECT_URL", ""), "docs": env.get("GUIDE_DOCS_URL", "")}

    def connector_url_for(request) -> str:
        base = public_url
        if not base:
            h = request.headers
            scheme = h.get("x-forwarded-proto") or request.url.scheme
            host = h.get("x-forwarded-host") or h.get("host") or request.url.netloc
            base = f"{scheme}://{host}"
        return f"{base}{path}/mcp"

    async def guide_page(request):
        return HTMLResponse(render_guide(connector_url_for(request), stats, contact, links))

    for p in (f"{path}", f"{path}/"):
        mcp.custom_route(p, methods=["GET"])(guide_page)

    # 윤고딕 자체 호스팅 (비밀 경로 아래, UOU 웹 임베딩 라이선스 확보 — DESIGN-UOU.md)
    fonts_dir = Path(__file__).parent / "static" / "fonts"
    allowed_fonts = {"YDYGO135.ttf", "YDYGO155.ttf", "YDYGO165.ttf"}

    async def font_file(request):
        name = request.path_params["name"]
        if name not in allowed_fonts or not (fonts_dir / name).exists():
            return Response(status_code=404)
        return FileResponse(fonts_dir / name, media_type="font/ttf",
                            headers={"Cache-Control": "public, max-age=2592000"})

    mcp.custom_route(f"{path}/fonts/{{name}}", methods=["GET"])(font_file)

    # 사용량 대시보드 — 테일넷 신원이 확인되거나(Tailscale serve) 이 기기 안에서 온 요청만 보여 주고,
    # 나머지(Funnel 공개 경로, 다른 프록시 입구)는 없는 페이지처럼 404.
    # 커넥터 주소를 받은 사람은 누구나 {path}를 알기 때문에 경로 비밀만으로는 막을 수 없다.

    def rule_title(rule_no: str | None) -> str:
        r = store.rules.get(rule_no or "")
        return (r or {}).get("title") or (rule_no or "")

    # USAGE_DASHBOARD: off(기본, 공개판) / local(이 기기에서만) / tailnet(테일넷 신원 + 이 기기)
    dash_mode = env.get("USAGE_DASHBOARD", "off").strip().lower()
    dash_allowed = {"off": (), "local": ("local",), "tailnet": ("tailnet", "local")}.get(dash_mode)
    if dash_allowed is None:
        log.warning("USAGE_DASHBOARD=%r 를 모릅니다 — 대시보드를 끕니다(off/local/tailnet)", dash_mode)
        dash_allowed = ()

    if usage is None:
        dash_allowed = ()
    if dash_allowed:
        from .dashboard import collect, render

    async def usage_page(request):
        if usage.via_of(dict(request.headers)) not in dash_allowed:
            return Response(status_code=404)
        return HTMLResponse(render(collect(rule_title), f"{path}/fonts"),
                            headers={"Cache-Control": "no-store"})

    if dash_allowed:
        for p in (f"{path}/usage", f"{path}/usage/"):
            mcp.custom_route(p, methods=["GET"])(usage_page)

    log.info("스토어: 청크 %d, 규정 %d", len(store.by_chunk_id), len(store.rules))
    # 검색 모델 예열은 백그라운드로 — 기동 즉시 포트를 열어 재기동 후 바로 연결되게 한다.
    # (예열을 동기로 하면 모델 로딩 30~60초 동안 커넥터가 '연결 실패'로 보인다)
    threading.Thread(target=_warmup, name="warmup", daemon=True).start()
    # stateless_http=True: 요청마다 독립 처리 — 워커를 여러 개 띄워도 세션 고정이 필요 없다.
    # (도구 6개뿐이고 리소스·프롬프트·구독 같은 상태 의존 기능이 없어 안전하다)
    # MCP_HOST: 기본 127.0.0.1(리버스 프록시 뒤). 컨테이너·쿠버네티스 pod처럼 밖에서 닿아야 하면 0.0.0.0.
    mcp.run(transport="http", host=env.get("MCP_HOST", "127.0.0.1"), port=port,
            path=f"{path}/mcp", stateless_http=True)


if __name__ == "__main__":
    main()
