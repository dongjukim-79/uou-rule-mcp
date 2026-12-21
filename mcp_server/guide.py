"""커넥터 등록 안내 페이지 — 울산대학교 디자인 그램마(DESIGN-UOU) 적용.

UOU Green(#006B3C/#004D2B) + 윤고딕(YDYGO 135/155/165 자체 호스팅, 폴백 Pretendard 계열),
헤어라인(1px #E5E5E5) 카드, 딥그린 히어로 밴드 1회, 옐로우는 강조 배지에만.
사이트 셸(글로벌 내비·기린 시그니처·푸터)은 의도적으로 미사용.
"""

import html

TOOLS = [
    ("search_rule", "규정 조문 검색 (하이브리드 + 리랭킹). 자연어 질문으로 관련 조문을 찾음"),
    ("get_provision", "조문 원문 조회 (chunk_id로, 앞뒤 조문 포함 가능)"),
    ("list_rules", "규정 목록 (규정명 검색·편 필터)"),
    ("get_rule_full", "규정 전문 조회 (긴 규정은 분할)"),
    ("get_rule_history", "제·개정 연혁 (시행일·구분)"),
    ("get_annexes", "별표·별지서식 내용 (Markdown 변환본)"),
]

# 하단 표기용. 갱신 시각은 deploy/uou-rule-update.timer(OnCalendar=*-*-* 00:30:00)와 맞춘다.
PAGE_CREATED = "2026-12-21"
UPDATE_TIME = "00:30"

EXAMPLES = [
    "일반휴학은 최대 몇 학기까지 가능해?",
    "교원 연구년 신청 자격 조건을 알려줘",
    "연구비 관리 규정에서 연구활동비 사용 기준 찾아줘",
    "대학원 학위논문 제출 자격시험 규정은?",
    "교원인사위원회는 어떻게 구성돼? 근거 조문도 보여줘",
]


def _links_section(links: dict) -> str:
    """'더 알아보기' 칸 — .env GUIDE_PROJECT_URL(소스 저장소)·GUIDE_DOCS_URL(웹 매뉴얼).
    둘 다 비어 있으면 칸을 만들지 않는다. 보고서는 웹 매뉴얼의 reports/ 아래에 있다고 본다."""
    project = (links or {}).get("project", "").strip()
    docs = (links or {}).get("docs", "").strip().rstrip("/")
    if not project and not docs:
        return ""
    e = html.escape
    rows = []
    if docs:
        rows.append(f'''<p><b>검색 성능</b> — 737문항 × 9개 AI 모델로 측정했습니다. 정답 조문이 검색 상위 5위 안에
    드는 비율 <b>99.6%</b>, 규정명을 준 질문은 모든 모델이 98~99% 정확히 인용했습니다.
    두 규정에 걸친 질문은 "관련 규정을 모두 찾아줘"라고 하면 더 정확합니다.
    <a href="{e(docs)}/evaluation.html" target="_blank" rel="noopener">성능 요약 보기</a></p>
    <p><b>벤치마크 보고서</b> —
    <a href="{e(docs)}/reports/bench-10.html" target="_blank" rel="noopener">10문항</a> ·
    <a href="{e(docs)}/reports/bench-100.html" target="_blank" rel="noopener">100문항</a> ·
    <a href="{e(docs)}/reports/bench-737.html" target="_blank" rel="noopener">737문항 × 9모델</a> ·
    <a href="{e(docs)}/reports/bench-737-all-answers.html" target="_blank" rel="noopener">737문항 전체 문답</a>
    <span style="color:var(--muted-60);font-size:13px">(13MB)</span></p>
    <p><b>웹 매뉴얼</b> — <a href="{e(docs)}/" target="_blank" rel="noopener">이용 안내·어떻게 만들었나</a></p>''')
    if project:
        rows.append(f'''<p><b>GitHub</b> — <a href="{e(project)}" target="_blank" rel="noopener">{e(project)}</a>
    <span style="color:var(--muted-60);font-size:13px">(소스 코드·평가 자료. 이 커넥터 주소는 들어 있지 않습니다)</span></p>''')
    return f'''<section>
  <h2><span class="no">05</span>더 알아보기</h2>
  <div class="card">
    {"".join(rows)}
  </div>
</section>
'''


def render_guide(connector_url: str, stats: dict, contact: tuple[str, str] = ("", ""),
                 links: dict | None = None) -> str:
    """contact: (이름, 이메일) — .env GUIDE_CONTACT_NAME·GUIDE_CONTACT_EMAIL. 비어 있으면 표시하지 않는다.
    links: {"project": 소스 저장소 주소, "docs": 웹 매뉴얼 주소} — 비어 있으면 '더 알아보기' 칸을 뺀다."""
    name, email = (contact or ("", ""))
    if email:
        contact_html = f' · 문의: {html.escape(name or email)} (<a href="mailto:{html.escape(email)}">{html.escape(email)}</a>)'
    elif name:
        contact_html = f" · 문의: {html.escape(name)}"
    else:
        contact_html = ""
    # 폰트는 루트 기준 경로로 건다. 안내 페이지 주소는 끝에 /가 없어서 상대 경로 "fonts/…"가
    # /fonts/…로 풀려 404였다 — 2026-09-25까지 윤고딕이 한 번도 적용되지 않았다(nginx 로그 확인).
    from urllib.parse import urlparse
    fonts = urlparse(connector_url).path.rsplit("/mcp", 1)[0] + "/fonts"
    tool_rows = "\n".join(
        f'<tr><td><code>{n}</code></td><td>{d}</td></tr>' for n, d in TOOLS)
    example_chips = "\n".join(f'<span class="chip">{q}</span>' for q in EXAMPLES)
    more = _links_section(links or {})
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>울산대학교 규정 검색 MCP — 이용 안내</title>
<style>
  @font-face {{ font-family: "YoonGothic"; font-weight: 400; font-display: swap;
               src: url("{fonts}/YDYGO135.ttf") format("truetype"); }}
  @font-face {{ font-family: "YoonGothic"; font-weight: 600; font-display: swap;
               src: url("{fonts}/YDYGO155.ttf") format("truetype"); }}
  @font-face {{ font-family: "YoonGothic"; font-weight: 700; font-display: swap;
               src: url("{fonts}/YDYGO165.ttf") format("truetype"); }}

  :root {{
    --primary: #006B3C; --primary-deep: #004D2B;
    --ink: #1A1A1A; --body: #222222; --muted-60: #666666; --muted-40: #999999;
    --hairline: #E5E5E5; --canvas-warm: #F7F7F5; --pearl: #FAFAFA;
    --yellow: #F2A900; --focus: #F2A900;
  }}
  * {{ box-sizing: border-box; }}
  html {{ -webkit-text-size-adjust: 100%; }}
  body {{
    margin: 0; background: #FFFFFF; color: var(--body);
    font-family: YoonGothic, Pretendard, "Noto Sans KR", "Malgun Gothic",
                 -apple-system, sans-serif;
    font-size: 15px; font-weight: 400; line-height: 1.7; letter-spacing: -0.3px;
  }}

  /* 히어로 밴드 (딥그린 — 페이지당 1회) */
  .hero {{ background: var(--primary-deep); color: #FFFFFF; padding: 64px 32px; }}
  .hero-inner {{ max-width: 860px; margin: 0 auto; }}
  .hero .wordmark {{ font-size: 13px; font-weight: 600; letter-spacing: -0.26px;
                     color: rgba(255,255,255,.85); margin-bottom: 16px; }}
  .hero h1 {{ font-size: 32px; font-weight: 700; line-height: 1.3;
              letter-spacing: -0.64px; margin: 0 0 12px; }}
  .hero .lead {{ font-size: 17px; font-weight: 400; line-height: 1.65;
                 letter-spacing: -0.34px; color: rgba(255,255,255,.92); margin: 0;
                 max-width: 640px; }}

  .wrap {{ max-width: 860px; margin: 0 auto; padding: 0 32px 64px; }}

  section {{ padding-top: 48px; }}
  h2 {{ font-size: 22px; font-weight: 600; line-height: 1.4; letter-spacing: -0.44px;
        color: var(--ink); margin: 0 0 16px; }}
  h2 .no {{ color: var(--primary); font-weight: 700; margin-right: 8px; }}

  .card {{ background: #FFFFFF; border: 1px solid var(--hairline);
           border-radius: 8px; padding: 24px; }}
  .card + .card {{ margin-top: 12px; }}

  ol {{ margin: 0; padding-left: 22px; }}
  ol li {{ margin: 8px 0; }}
  b {{ font-weight: 600; color: var(--ink); }}

  .url {{ display: flex; gap: 10px; align-items: center; background: var(--pearl);
          border: 1px solid var(--hairline); border-radius: 8px;
          padding: 12px 16px; margin-top: 16px; }}
  .url code {{ flex: 1; word-break: break-all; font-size: 13px;
               letter-spacing: 0; color: var(--ink);
               font-family: "SF Mono", Consolas, Menlo, monospace; }}
  .btn {{ background: var(--primary); color: #FFFFFF; border: 0; border-radius: 4px;
          padding: 12px 24px; font-family: inherit; font-size: 15px; font-weight: 600;
          letter-spacing: -0.3px; cursor: pointer; white-space: nowrap; }}
  .btn:hover {{ background: var(--primary-deep); }}
  .btn:focus-visible {{ outline: 2px solid var(--focus); outline-offset: 2px; }}

  .chip {{ display: inline-block; border: 1px solid var(--hairline); border-radius: 8px;
           background: var(--pearl); padding: 8px 14px; margin: 4px 6px 4px 0;
           font-size: 15px; color: var(--body); }}

  table {{ width: 100%; border-collapse: collapse; font-size: 15px; }}
  th, td {{ border: 1px solid var(--hairline); padding: 10px 12px; text-align: left;
            vertical-align: top; }}
  th {{ background: var(--pearl); font-weight: 600; color: var(--ink);
        font-size: 13px; letter-spacing: -0.26px; }}
  code {{ background: var(--pearl); border: 1px solid var(--hairline);
          padding: 1px 6px; border-radius: 2px; font-size: .9em;
          font-family: "SF Mono", Consolas, Menlo, monospace; letter-spacing: 0; }}
  pre {{ background: var(--ink); color: #FFFFFF; padding: 14px 16px; border-radius: 8px;
        overflow-x: auto; font-size: 13px; line-height: 1.6; letter-spacing: 0; }}
  pre code {{ background: none; border: 0; padding: 0; color: inherit; }}

  .notes {{ background: var(--canvas-warm); border: 1px solid var(--hairline);
            border-radius: 8px; padding: 20px 24px; }}
  .notes p {{ margin: 8px 0; }}
  .badge {{ display: inline-block; background: var(--yellow); color: var(--ink);
            font-size: 11px; font-weight: 700; letter-spacing: 0; border-radius: 2px;
            padding: 3px 6px; vertical-align: 2px; margin-right: 6px; }}
  a {{ color: var(--primary); text-decoration: none; }}
  a:hover {{ color: var(--primary-deep); text-decoration: underline; }}

  .meta {{ margin-top: 48px; padding-top: 16px; border-top: 1px solid var(--hairline);
           font-size: 12px; line-height: 1.5; letter-spacing: -0.24px;
           color: var(--muted-60); }}

  @media (max-width: 640px) {{
    .hero {{ padding: 48px 20px; }}
    .hero h1 {{ font-size: 26px; }}
    .wrap {{ padding: 0 20px 48px; }}
    .url {{ flex-direction: column; align-items: stretch; }}
  }}
</style>
</head>
<body>

<div class="hero">
  <div class="hero-inner">
    <div class="wordmark">UNIVERSITY OF ULSAN · 울산대학교</div>
    <h1>규정 검색 MCP 이용 안내</h1>
    <p class="lead">교내 전체 규정(현행 {stats.get('rules', 307)}건)을 조문 단위로 검색해
    Claude가 근거 조문을 인용하며 답합니다. 학교법인 정관부터 학칙·인사·연구·위원회
    규정과 별표·서식까지 포함합니다.</p>
  </div>
</div>

<div class="wrap">

<section>
  <h2><span class="no">01</span>Claude에 등록하기 <span style="font-weight:400;color:var(--muted-60);font-size:15px">(웹 · 데스크톱 앱)</span></h2>
  <div class="card">
    <ol>
      <li>아래 커넥터 주소를 복사합니다.</li>
      <li>Claude에서 <b>설정 → 커넥터(Connectors) → 커스텀 커넥터 추가</b>를 엽니다.</li>
      <li>이름에 <b>울산대 규정</b>, URL에 복사한 주소를 붙여넣고 <b>추가</b>를 누릅니다.</li>
      <li>새 대화를 시작하면 자동으로 연결됩니다. 별도 로그인·인증은 없습니다.</li>
    </ol>
    <div class="url">
      <code id="u">{connector_url}</code>
      <button class="btn" onclick="navigator.clipboard.writeText(document.getElementById('u').textContent).then(()=>{{this.textContent='복사됨';setTimeout(()=>this.textContent='주소 복사',1500)}})">주소 복사</button>
    </div>
  </div>
</section>

<section>
  <h2><span class="no">02</span>이렇게 질문하세요</h2>
  <div class="card">
    등록 후에는 규정에 관해 그냥 질문하면 됩니다. Claude가 관련 조문을 찾아 인용하며 답합니다.
    <div style="margin-top:12px">{example_chips}</div>
  </div>
</section>

<section>
  <h2><span class="no">03</span>제공 도구</h2>
  <div class="card" style="padding:0;overflow:hidden">
    <table style="border-style:hidden">
      <tr><th style="width:180px">도구</th><th>기능</th></tr>
      {tool_rows}
    </table>
  </div>
</section>

<section>
  <h2><span class="no">04</span>Claude Code (CLI) 사용자</h2>
  <div class="card">
    터미널에서 한 줄로 등록할 수 있습니다:
    <pre><code>claude mcp add --transport http uou-rules "{connector_url}"</code></pre>
  </div>
</section>

{more}<section>
  <h2><span class="no">{"06" if more else "05"}</span>유의사항</h2>
  <div class="notes">
    <p><span class="badge">중요</span><b>이 주소는 비공개입니다.</b> URL 자체가 접근 키이므로
    게시판·단체 채팅방 등 공개된 곳에 올리지 말아 주세요.</p>
    <p><b>답변은 참고용입니다.</b> 규정 해석·적용이 중요한 사안은 반드시
    <a href="https://rule.ulsan.ac.kr" target="_blank" rel="noopener">규정관리시스템 원문</a>으로 확인하세요.</p>
  </div>
  <div class="meta">
    규정 검색 MCP 이용 안내 페이지 생성일 {PAGE_CREATED} · 매일 {UPDATE_TIME} 갱신{contact_html}
  </div>
</section>

</div>
</body>
</html>"""
