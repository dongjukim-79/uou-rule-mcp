# 울산대학교 규정 검색 MCP — 이용 안내

울산대학교 [규정관리시스템](https://rule.ulsan.ac.kr)의 **현행 규정 전체**(학교법인 정관부터 학칙·인사·연구·위원회
규정, 별표·서식까지 약 310건)를 조문 단위로 검색하는 MCP(Model Context Protocol) 서비스입니다.
Claude에 **커넥터로 연결**하면 규정에 관한 질문에 **근거 조문과 원문 링크**를 붙여 답합니다.

이 페이지는 운영 중인 규정 MCP 서비스의 **커넥터 주소를 공유받은 분**이 연결하고 사용하는 방법을 안내합니다.
따로 프로그램을 설치할 필요가 없습니다.

<!-- family:start -->
<!-- cards -->
### 이런 도구도 만들었습니다

<p>
<a href="https://github.com/dongjukim-79/uwin-mcp-dist"><img src="https://dongjukim-79.github.io/uou-design-md/assets/family/uwin.png" width="270" alt="업무를 말로 자동화하고 싶다면 — UWIN MCP"></a>
<a href="https://github.com/dongjukim-79/pseudonymizer-mcp"><img src="https://dongjukim-79.github.io/uou-design-md/assets/family/pseudo.png" width="270" alt="AI에 명단을 넣기 불안하다면 — 가명화 MCP"></a>
<a href="https://github.com/dongjukim-79/UOU_Event_Helper"><img src="https://dongjukim-79.github.io/uou-design-md/assets/family/event.png" width="270" alt="행사 서류가 산더미라면 — 행사의 여왕"></a>
<a href="https://github.com/dongjukim-79/uou-parking-helper"><img src="https://dongjukim-79.github.io/uou-design-md/assets/family/park.png" width="270" alt="행사 주차등록이 번거롭다면 — 주차등록 자동화 도우미"></a>
<a href="https://github.com/dongjukim-79/my-ai-secretary-guide"><img src="https://dongjukim-79.github.io/uou-design-md/assets/family/secretary.png" width="270" alt="내 일을 아는 비서가 필요하다면 — AI 비서 만들기"></a>
<a href="https://github.com/dongjukim-79/agent-cluster-kit"><img src="https://dongjukim-79.github.io/uou-design-md/assets/family/cluster.png" width="270" alt="여러 PC의 AI를 묶고 싶다면 — 에이전트 클러스터"></a>
<a href="https://github.com/dongjukim-79/uou-design-md"><img src="https://dongjukim-79.github.io/uou-design-md/assets/family/design.png" width="270" alt="문서를 학교답게 꾸미려면 — UOU 디자인 문법"></a>
<a href="#함께-만든-도구"><img src="https://dongjukim-79.github.io/uou-design-md/assets/family/all.png" width="270" alt="함께 만든 도구 전체 보기"></a>
</p>
<!-- family:end -->

> **비공식 도구입니다.** 답변은 검색을 돕는 참고 자료이며, 효력이 있는 것은 규정관리시스템의 원문입니다.
> 규정 해석·적용이 중요한 사안은 반드시 원문으로 확인하십시오.

| 더 읽을거리 | |
|---|---|
| [어떻게 만들었나](docs/HOW_IT_WAS_BUILT.md) | 설계 결정, 수집·청킹·검색 구조, 운영하며 고친 것 |
| [검색 성능](docs/EVALUATION.md) | 737문항 × 9개 AI 모델 벤치마크와 검색 정확도 |
| 벤치마크 보고서 원문 | [10문항](https://dongjukim-79.github.io/uou-rule-mcp/reports/bench-10.html) · [100문항](https://dongjukim-79.github.io/uou-rule-mcp/reports/bench-100.html) · [737문항 × 9모델](https://dongjukim-79.github.io/uou-rule-mcp/reports/bench-737.html) · [737문항 전체 문답](https://dongjukim-79.github.io/uou-rule-mcp/reports/bench-737-all-answers.html) |
| 사용 안내 영상 | [해커톤 사용 안내 모션그래픽 (약 3분 30초, 음성)](https://dongjukim-79.github.io/uou-rule-mcp/video/hackathon-guide.html) — 연결·질문·결과물에 붙이기 |
| [직접 운영하기](docs/SELF_HOSTING.md) | 같은 서비스를 직접 띄우려는 분(이용자는 필요 없음) |

## 1. 커넥터 주소 받기

커넥터 주소는 이 서비스를 공유해 준 분(운영자)에게 받습니다. 형식은 다음과 같습니다.

```
https://<서버 주소>/<비밀 경로>/mcp
```

- **주소 자체가 접근 키입니다.** 별도 로그인은 없고, 주소를 아는 사람은 누구나 쓸 수 있습니다.
  게시판·단체 채팅방 등 공개된 곳에 올리지 마십시오. 이 저장소에도 주소는 적지 않습니다.
- 주소 끝의 `/mcp`를 뺀 주소를 브라우저로 열면 **이용 안내 페이지**가 나옵니다(주소 복사 버튼 포함).

## 2. Claude에 연결하기

### Claude 웹(claude.ai)·데스크톱 앱

1. Claude에서 **설정 → 커넥터(Connectors) → 커스텀 커넥터 추가**를 엽니다.
2. 이름에 `울산대 규정`, URL에 받은 커넥터 주소를 붙여넣고 **추가**를 누릅니다.
3. 새 대화를 시작하면 바로 쓸 수 있습니다. 대화 입력창의 도구 메뉴에서 커넥터가 켜져 있는지 확인하십시오.

메뉴 이름과 위치는 Claude 버전에 따라 조금 다를 수 있습니다. 조직(팀) 요금제에서는 관리자만
커스텀 커넥터를 추가할 수 있도록 설정되어 있을 수 있습니다.

### Claude Code (터미널)

```bash
claude mcp add --transport http uou-rules "<받은 커넥터 주소>"
```

등록한 뒤 `claude mcp list`에서 `uou-rules`가 연결됨(connected)으로 나오면 됩니다.

### 그 밖의 MCP 클라이언트

**Streamable HTTP** 방식의 원격 MCP 서버를 지원하는 클라이언트라면 커넥터 주소를 서버 URL로 넣으면 됩니다.
인증 설정은 필요 없습니다. 어떤 AI 모델로 쓰느냐에 따라 답의 품질이 달라집니다 — [검색 성능](docs/EVALUATION.md) 참고.

## 3. 이렇게 질문하세요

등록한 뒤에는 규정에 관해 그냥 물어보면 됩니다. Claude가 관련 조문을 찾아 인용하며 답합니다.

- 일반휴학은 최대 몇 학기까지 가능해?
- 교원 연구년 신청 자격 조건을 알려줘
- 연구비 관리 규정에서 연구활동비 사용 기준 찾아줘
- 대학원 학위논문 제출 자격시험 규정은?
- 교원인사위원회는 어떻게 구성돼? 근거 조문도 보여줘

더 정확한 답을 얻는 요령:

- **규정 이름이나 조문 번호를 알면 같이 말하십시오.** (예: "학칙 제30조", "위임전결규정 별표")
- **조직·신분을 밝히십시오.** 위임전결표처럼 부서마다 표가 따로 있는 별표는 같은 업무가 여러 부서에
  나옵니다. "○○팀 기준으로"처럼 말하면 그 부서의 표로 답합니다.
- **두 규정에 걸친 질문은 "관련 규정을 모두" 찾아 달라고 하십시오.** 벤치마크에서 AI가 가장 자주 놓친 것이
  두 번째 근거 조문이었습니다.
- 답변에 붙은 **원문 링크**로 조문을 직접 확인하십시오.

## 4. 제공 도구

Claude가 질문에 맞춰 알아서 고릅니다. 직접 이름을 부를 필요는 없습니다.

| 도구 | 하는 일 |
|---|---|
| `search_rule` | 자연어 질문으로 조문·별표 검색 (하이브리드 검색 + 리랭킹) |
| `get_provision` | 조문 하나의 전문 (앞뒤 조문 포함 가능) |
| `list_rules` | 규정 목록·이름 검색 |
| `get_rule_full` | 규정 전문 (긴 규정은 나눠서) |
| `get_rule_history` | 제정·개정 연혁 |
| `get_annexes` | 별표·별지서식 (Markdown 변환본) |

모든 결과에는 규정관리시스템의 **원문 주소**가 붙습니다.

## 5. 알아 두실 점

- **갱신**: 매일 새벽 규정관리시스템의 개정·제정을 확인해 반영합니다. 개정 직후 하루 정도는 이전 조문이
  나올 수 있습니다.
- **별표·서식**: HWP 첨부를 글자로 변환한 것이라 표가 복잡하면 칸 대응이 깨질 수 있습니다. 결재권자처럼
  표의 표시(○)를 읽어야 하는 답은 원문 첨부로 확인하십시오(답변에 그런 안내가 붙습니다).
- **연결이 안 될 때**: 주소 끝이 `/mcp`인지, 앞뒤에 공백이 들어가지 않았는지 확인하십시오. 그래도 안 되면
  서버 점검 중일 수 있으니 주소를 받은 운영자에게 문의하십시오.
- **질문 기록**: 운영자는 서비스 개선을 위해 도구 호출 기록(검색어 포함)을 남길 수 있습니다.
  개인정보나 민감한 내용은 질문에 넣지 마십시오.

## 직접 운영하려면

이 저장소에는 서비스의 소스 코드가 함께 들어 있습니다(규정 데이터는 없음). 다른 기관이나 개인이
같은 서비스를 직접 띄우려면 [직접 운영하기](docs/SELF_HOSTING.md)와 [설치 안내](docs/INSTALL_GUIDE.md)를 보십시오.
공유받은 주소로 쓰는 분은 설치할 필요가 없습니다.

웹 매뉴얼: https://dongjukim-79.github.io/uou-rule-mcp/

## 라이선스

코드는 [MIT 라이선스](LICENSE)입니다.
이 라이선스는 **코드에만** 적용됩니다. 규정 원문의 출처와 권리는 울산대학교에 있습니다.

<!-- family:start -->
## 함께 만든 도구

같은 제작자(Kim DongJu)가 만들어 공개한 도구입니다.

- **[UWIN MCP](https://github.com/dongjukim-79/uwin-mcp-dist)** — UWIN ERP 업무를 AI 앱에 말로 시키는 자동화 도구 — 품의·예산·출장 등 저장까지 · [소개 페이지](https://dongjukim-79.github.io/uwin-mcp-dist/intro.html)
- **[가명화 MCP](https://github.com/dongjukim-79/pseudonymizer-mcp)** — 생성형 AI로 민감자료를 다룰 때 개인정보를 내 PC에서 가역 가명화하는 엔진 + MCP 서버 · [소개 페이지](https://dongjukim-79.github.io/pseudonymizer-mcp/)
- **[행사의 여왕](https://github.com/dongjukim-79/UOU_Event_Helper)** — 학교 행사(세미나·공유회·경진대회)의 행정 산출물을 계획부터 결과보고까지 만드는 로컬 웹앱
- **[주차등록 자동화 도우미](https://github.com/dongjukim-79/uou-parking-helper)** — QR로 모은 행사 참석자 차량번호를 nicepark 웹할인시스템에 일괄 등록하는 프로그램 · [소개 페이지](https://dongjukim-79.github.io/uou-parking-helper/)
- **[나만의 AI 비서 만들기](https://github.com/dongjukim-79/my-ai-secretary-guide)** — 프롬프트 하나를 붙여 넣으면 인터뷰부터 시작해 내 업무 비서를 만들어 주는 안내서 · [소개 페이지](https://dongjukim-79.github.io/my-ai-secretary-guide/)
- **[AI 에이전트 클러스터 시작 꾸러미](https://github.com/dongjukim-79/agent-cluster-kit)** — 여러 대의 컴퓨터에 있는 Claude를 지식 저장소와 작업 위임으로 묶는 설계서와 템플릿
- **[UOU 디자인 문법 (정본)](https://github.com/dongjukim-79/uou-design-md)** — 울산대 업무용 화면·문서·홍보물 디자인 규칙(DESIGN-UOU.md)과 학교 로고 SVG
- **[UOU 디자인 문법 · 울리니 공식형](https://github.com/dongjukim-79/uou-design-ulrinee-classic)** — 정본 디자인 문법 + 공식 마스코트 울리니(공식형)
- **[UOU 디자인 문법 · 울리니 모던형](https://github.com/dongjukim-79/uou-design-ulrinee-modern)** — 모던형 디자인 문법 + 공식 마스코트 울리니
<!-- family:end -->
