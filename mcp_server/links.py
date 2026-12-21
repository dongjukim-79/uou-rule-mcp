"""규정관리시스템(rule.ulsan.ac.kr) 원문 링크 생성.

TF 위원 의견(2026-08-08): "답변에 규정 링크를 제공해 질문자가 교차검증할 수 있게".

링크 구조 (2026-08-06/08 실측 — Playwright로 사이트 직접 조사):
  조문 원문   {BASE}/lawLinkContentView.do?SEQ={seq}&LINKCODE=c{조:03d}{가지:03d}000
              규정관리시스템이 상호참조에 쓰는 **공식 조문 링크**(link.js의 golink 함수).
              규정명·시행일 헤더 + 해당 조문만 표시. SEQ+LINKCODE 두 개면 동작하고
              가지조문(제26조의3 → c026003000)도 정확. SEQ_HISTORY가 없어 항상 최신 현행본.
  조문 위치   {BASE}/lawFullContent.do?SEQ={seq}&SEQ_HISTORY={hseq}#c{조:03d}{가지:03d}000
              규정 전체 본문에서 해당 조로 스크롤(앞뒤 맥락 확인용).
  규정 전문   {BASE}/lawFullView.do?SEQ={seq}&SEQ_HISTORY={hseq}
              목차·개정정보·전문다운 툴바가 있는 정식 뷰어(조 지정 불가).
  별표·서식   {BASE_PRINT}/pdfView.do?idx={idx}&type=attach
              첨부파일 미리보기(PDF.js). 별표는 규정 본문이 아니라 첨부라서
              조문 링크로는 열 수 없다. idx는 source_file 앞의 숫자와 같다.
              #page=N 앵커도 동작하지만, 청크 조각 번호와 PDF 쪽수가 맞지 않아
              (교무팀 위임전결표: 청크 127조각 vs PDF 182쪽) 쪽 지정은 하지 않는다.

확인된 제약: lawFullView.do는 iframe 껍데기라 **부모 URL로 조를 지정할 수 없다.**
파라미터 후보 19종(ANCHOR/MOVE/JO/SEQ_CONTENTS 등) 모두 무효였고, 사이트 검색 결과도
SEQ·SEQ_HISTORY만 넘긴다. 목차 클릭은 target="lawFullContent"로 iframe만 교체하는 방식.
앵커/LINKCODE 규칙은 학칙·학사운영 규정·정관 전수 대조로 확인(불일치 0).
비로그인으로도 열람 가능하므로 위원들에게 그대로 전달할 수 있다.
"""
import re

BASE = "https://rule.ulsan.ac.kr/lmxsrv/law"
BASE_PRINT = "https://rule.ulsan.ac.kr/lmxsrv/print"

_ART = re.compile(r"^(\d+)(?:의(\d+))?$")
_IDX = re.compile(r"^(\d+)_")


def annex_url(source_file: str | None) -> str | None:
    """별표·서식 원문 뷰어 링크.

    별표는 규정 본문이 아니라 첨부파일이라 조문 링크로는 열리지 않는다.
    규정관리시스템은 첨부 미리보기를 pdfView.do?idx=…&type=attach 로 연다
    (2026-08-08 Playwright 실측 — 로그인 없이 200, PDF.js 뷰어).
    idx는 우리가 저장한 source_file 앞의 숫자와 같다:
        "21291_(별표_2)_2._교무팀_위임전결권_구분표.hwp" → idx=21291
    """
    m = _IDX.match(source_file or "")
    return f"{BASE_PRINT}/pdfView.do?idx={m.group(1)}&type=attach" if m else None


def article_anchor(article_no: str | None) -> str | None:
    """'35의3' → 'c035003000'. 형식이 다르면 None."""
    if not article_no:
        return None
    m = _ART.match(str(article_no).strip())
    if not m:
        return None
    base, sub = int(m.group(1)), int(m.group(2) or 0)
    return f"c{base:03d}{sub:03d}000"


def rule_url(seq: int | str, hseq: int | str) -> str:
    """규정 전문 링크(정식 뷰어 — 목차·개정정보·다운로드 포함)."""
    return f"{BASE}/lawFullView.do?SEQ={seq}&SEQ_HISTORY={hseq}"


def content_url(seq: int | str, hseq: int | str) -> str:
    """본문 프레임 링크(앵커가 동작하는 쪽)."""
    return f"{BASE}/lawFullContent.do?SEQ={seq}&SEQ_HISTORY={hseq}"


def provision_url(seq: int | str, hseq: int | str, article_no: str | None) -> str:
    """조문 원문 링크 — 시스템 공식 조문 뷰(해당 조문만 표시).
    조번호가 없으면(별표 등) 정식 뷰어 링크를 준다."""
    anc = article_anchor(article_no)
    return (f"{BASE}/lawLinkContentView.do?SEQ={seq}&LINKCODE={anc}"
            if anc else rule_url(seq, hseq))


def context_url(seq: int | str, hseq: int | str, article_no: str | None) -> str:
    """규정 전체 본문에서 해당 조 위치로 여는 링크(앞뒤 맥락 확인용)."""
    anc = article_anchor(article_no)
    return f"{content_url(seq, hseq)}#{anc}" if anc else content_url(seq, hseq)


def with_links(payload: dict) -> dict:
    """청크 payload에 url(조 앵커)·rule_url(규정 전문)을 덧붙인다."""
    seq, hseq = payload.get("rule_seq"), payload.get("hseq")
    if not seq or not hseq:
        return payload
    out = dict(payload)
    out["url"] = provision_url(seq, hseq, payload.get("article_no"))
    out["rule_url"] = rule_url(seq, hseq)
    return out
