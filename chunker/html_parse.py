"""lawFullContent.do HTML → 구조화 파싱 (2026-08-06 실측 마크업 기준).

구조:
  div.JO                     조 컨테이너 (div.chapter를 품으면 장 제목)
    span.article2            "제 N 조 (제목)" + 버튼류
    div.none/.hang/.ho/.mok  본문 줄들 (hang=항①, ho=호1., mok=목가.)
  div.addenda                "부 칙" 헤더, 뒤따르는 형제 div에 항목들
  span.attach_file           별표·별지 파일명
"""
import re

from bs4 import BeautifulSoup

_ART_NO = re.compile(r"제\s*(\d+)\s*조(?:\s*의\s*(\d+))?\s*(?:\(([^)]*)\))?")
_WS = re.compile(r"[ \t ]+")

CONTENT_CLASSES = ("none", "hang", "ho", "mok")


def _line(el) -> str:
    return _WS.sub(" ", el.get_text(" ", strip=True)).strip()


def _content_lines(container) -> list[str]:
    """조/부칙 컨테이너 내부의 본문 줄 추출 (마크업 순서 유지)."""
    lines = []
    for el in container.find_all("div", recursive=True):
        cls = el.get("class") or []
        if any(c in CONTENT_CLASSES for c in cls):
            # 중첩 div(예: hang 안 mok) 중복 방지 — 직속 텍스트만
            inner = el.find("div", class_=lambda c: c in CONTENT_CLASSES)
            if inner:
                # 자식 content div 이전까지의 텍스트만
                own = "".join(
                    t if isinstance(t, str) else t.get_text(" ", strip=True)
                    for t in el.contents
                    if not (getattr(t, "get", None) and t.get("class")
                            and any(c in CONTENT_CLASSES for c in t.get("class")))
                )
                own = _WS.sub(" ", own).strip()
                if own:
                    lines.append(own)
            else:
                t = _line(el)
                if t:
                    lines.append(t)
    return lines


def parse_content(html: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    root = soup.find(id="lawcontent") or soup

    articles = []
    chapter = None
    for jo in root.find_all("div", class_="JO"):
        ch = jo.find("div", class_="chapter")
        if ch:
            chapter = _line(ch)
            continue
        head = jo.find("span", class_="article2")
        if not head:
            # 제목 없는 JO(전문 등) — 본문만 있으면 무명 조로 수집
            lines = _content_lines(jo)
            if lines:
                articles.append({"no": None, "title": None, "chapter": chapter,
                                 "lines": lines})
            continue
        # 버튼 영역 제거 후 헤더 텍스트
        for btn in head.find_all("span", class_="doc_btn"):
            btn.decompose()
        head_text = _line(head)
        m = _ART_NO.search(head_text)
        no = None
        title = None
        if m:
            no = m.group(1) + (f"의{m.group(2)}" if m.group(2) else "")
            title = m.group(3)
        lines = _content_lines(jo)
        articles.append({"no": no, "title": title, "chapter": chapter,
                         "head": head_text, "lines": lines})

    # 부칙: div.addenda 헤더 뒤 형제 블록
    addenda = []
    for ad in root.find_all("div", class_="addenda"):
        header = _line(ad)
        block = []
        sib = ad.find_next_sibling()
        while sib is not None:
            if sib.name == "div" and "addenda" in (sib.get("class") or []):
                break
            if getattr(sib, "find_all", None):
                block += _content_lines(sib)
            sib = sib.find_next_sibling()
        if block:
            addenda.append({"header": header, "lines": block})

    annexes = [_line(sp) for sp in root.find_all("span", class_="attach_file")]
    return {"articles": articles, "addenda": addenda, "annexes": annexes}
