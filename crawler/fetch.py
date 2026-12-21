"""규정 본문·제목/첨부·파일 수집.

산출물: data/raw/{규정번호}_{SEQ}/
  content.html   — lawFullContent.do (서버 렌더링 전문)
  title.html     — lawFullLawTitle.do?showAttach=1 (첨부 링크 포함)
  view.html      — lawFullView.do (파일럿 시 저장, 연혁 endpoint 탐색용)
  meta.json      — seq/hseq/제목/경로/첨부목록/수집시각
  attachments/   — 별지서식 HWP + 전문 HWP/PDF
"""
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

from .config import (URL_CONTENT, URL_TITLE, URL_VIEW, URL_FILEDOWN,
                     EMPTY_CONTENT_THRESHOLD)
from .http_client import Http

log = logging.getLogger(__name__)

_RULE_NO = re.compile(r"^(\d+(?:-\d+)+)\s")
# view.html의 연혁 select: <option value="{hseq}"> <script>showDate('YYYYMMDD'..)</script> 개정 ...
_HIST_OPT = re.compile(r'<option[^>]*value="(\d+)"[^>]*>(.*?)</option>', re.S)
_HIST_DATE = re.compile(r"showDate\('(\d{8})'")
_HIST_KIND = re.compile(r"(제정|전부개정|일부개정|개정|폐지)")
# fileDown 계열 JS 호출 후보: fnFileDown('123','ori') / fileDown(123, 'oriPdf') 등
_FILECALL = re.compile(r"(?:\w*[Ff]ile[Dd]own\w*)\(\s*'?(\d+)'?\s*,\s*'(\w+)'\s*\)")
# 호출 인접 텍스트에서 파일명 추출용
_FILENAME = re.compile(r"([^<>\"'\\/]+\.(?:hwp|hwpx|pdf|doc|docx|xls|xlsx))", re.I)


def rule_dirname(title: str, seq: int) -> str:
    m = _RULE_NO.match(title.strip())
    prefix = m.group(1) if m else "x"
    return f"{prefix}_{seq}"


def dir_for_seq(out_root: Path, title: str, seq: int) -> Path:
    """SEQ가 같은 기존 디렉터리가 있으면 그것을 재사용한다.

    디렉터리 이름은 규정번호를 담는데, 번호는 나중에 붙거나 바뀔 수 있다. 이름만 보고
    새로 만들면 같은 규정이 두 벌 쌓이고 그대로 중복 색인된다
    (2026-09-03: 제목 없이 받은 x_490과 번호가 붙은 5-1-101_490이 동시에 존재했다).
    SEQ는 변하지 않으므로 SEQ를 기준으로 붙인다.
    """
    hit = sorted(p for p in out_root.glob(f"*_{seq}") if p.is_dir())
    return hit[0] if hit else out_root / rule_dirname(title, seq)


def split_rule_no(title: str, seq: int) -> tuple[str, str]:
    """제목 → (규정번호, 규정명).

    번호가 아직 붙지 않은 신규 제정 규정은 디렉터리명과 같은 `x_{SEQ}`를 임시 번호로 쓴다.
    번호 없는 제목을 그냥 공백으로 쪼개면 규정명 첫 낱말이 번호로 둔갑하므로
    (예: '이차전지교육연구센터 운영 규정' → 번호 '이차전지교육연구센터'), 제목을 번호와
    이름으로 나누는 곳은 전부 이 함수를 거친다. 포털 트리에 등재되면 다음 갱신에서
    실번호로 바뀐다.
    """
    t = (title or "").strip()
    m = _RULE_NO.match(t)
    if m:
        no = m.group(1)
        return no, t[len(no):].strip()
    return f"x_{seq}", t


_BODY_TITLE = re.compile(r"^[「\[]([^」\]]{2,60})[」\]]")
_BODY_HEAD = re.compile(r"^(.{2,60}?)\s*제\s*1\s*[조장]")


def title_from_content(content_html: str) -> str:
    """본문 첫머리에서 규정명을 뽑는다 — 목록에서 제목을 못 얻었을 때의 대비책.

    좌측 트리에 아직 없는 신규 제정 규정은 검색 결과로만 발견되어 제목이 빈 채로 들어온다
    (tree.py의 '트리에 없는 검색 항목'). 제목이 비면 청킹이 통째로 멈추므로
    (2026-09-03 실제 발생: 465건이 신규 2건 때문에 색인되지 않음) 본문에서라도 채운다.
    본문은 「규정명」으로 시작하는 것이 보통이고, 아니면 '제 1 조/장' 앞부분을 쓴다.
    """
    t = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", content_html)
    t = re.sub(r"<[^>]+>", " ", t).replace("&nbsp;", " ")
    t = re.sub(r"\s+", " ", t).strip()[:300]
    for rx in (_BODY_TITLE, _BODY_HEAD):
        m = rx.match(t)
        if m:
            return m.group(1).strip()
    return ""


def parse_attachments(title_html: str) -> list[dict]:
    """title.html에서 (FILE_SEQ, FILE_TYPE, 파일명 추정) 추출.
    마크업 확정 전이므로 관대한 파싱 — 원본 title.html이 보존되므로 재파싱 가능."""
    names = [(fm.start(), fm.group(1).strip()) for fm in _FILENAME.finditer(title_html)]
    out = []
    for m in _FILECALL.finditer(title_html):
        file_seq, file_type = m.group(1), m.group(2)
        # 호출 위치에서 가장 가까운 파일명(±300자 이내)을 채택
        near = [(abs(pos - m.start()), n) for pos, n in names if abs(pos - m.start()) <= 300]
        out.append({
            "file_seq": file_seq,
            "file_type": file_type,
            "name": min(near)[1] if near else None,
        })
    # 중복 제거 (순서 유지)
    seen, uniq = set(), []
    for a in out:
        key = (a["file_seq"], a["file_type"])
        if key not in seen:
            seen.add(key)
            uniq.append(a)
    return uniq


def parse_history(view_html: str) -> list[dict]:
    """view.html의 #histroySeq 옵션에서 연혁 목록 추출(2026-08-06 실측 마크업).
    반환: [{hseq, date(YYYYMMDD), kind}] — 최신이 먼저."""
    m = re.search(r'<select[^>]*id="histroySeq".*?</select>', view_html, re.S)
    if not m:
        return []
    out = []
    for hseq, body in _HIST_OPT.findall(m.group(0)):
        d = _HIST_DATE.search(body)
        k = _HIST_KIND.search(body)
        out.append({"hseq": int(hseq),
                    "date": d.group(1) if d else None,
                    "kind": k.group(1) if k else None})
    return out


def fetch_history(http: Http, seq: int, history: list[dict], out_dir: Path,
                  skip_hseq: int | None = None) -> int:
    """연혁 전문 아카이브: history/{date}_{hseq}.html (현행본 skip_hseq 제외)."""
    hist_dir = out_dir / "history"
    n = 0
    for h in history:
        if h["hseq"] == skip_hseq:
            continue
        dest = hist_dir / f"{h['date'] or 'unknown'}_{h['hseq']}.html"
        if dest.exists():
            continue
        html = http.get(URL_CONTENT, params={"SEQ": seq, "SEQ_HISTORY": h["hseq"]}).text
        hist_dir.mkdir(parents=True, exist_ok=True)
        dest.write_text(html, encoding="utf-8")
        n += 1
    return n


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_")[:120]


def download_file(http: Http, file_seq: str, file_type: str, dest: Path) -> bool:
    r = http.post(URL_FILEDOWN, data={"FILE_SEQ": file_seq, "FILE_TYPE": file_type})
    body = r.content
    if len(body) < 200 or b"<html" in body[:500].lower():
        log.warning("파일 다운로드 의심(FILE_SEQ=%s, TYPE=%s, %dB) — 저장 생략",
                    file_seq, file_type, len(body))
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(body)
    return True


def fetch_rule(http: Http, rule: dict, out_root: Path,
               with_files: bool = True, save_view: bool = True,
               with_history: bool = False) -> dict:
    """규정 1건 수집. rule: {seq, hseq, title, type_code, path}"""
    seq, hseq = rule["seq"], rule.get("hseq")
    if not hseq:
        return {"seq": seq, "ok": False, "error": "hseq 없음(빈 페이지 방지)"}

    d = dir_for_seq(out_root, rule.get("title", ""), seq)
    d.mkdir(parents=True, exist_ok=True)

    params = {"SEQ": seq, "SEQ_HISTORY": hseq}
    content = http.get(URL_CONTENT, params=params).text
    (d / "content.html").write_text(content, encoding="utf-8")

    title_html = http.get(URL_TITLE, params={**params, "showAttach": 1}).text
    (d / "title.html").write_text(title_html, encoding="utf-8")

    history = []
    hist_fetched = 0
    if save_view:  # 연혁 목록은 view.html의 #histroySeq 옵션에서
        view = http.get(URL_VIEW, params=params).text
        (d / "view.html").write_text(view, encoding="utf-8")
        history = parse_history(view)
        if with_history:
            hist_fetched = fetch_history(http, seq, history, d, skip_hseq=hseq)

    attachments = parse_attachments(title_html)
    downloaded = []
    if with_files:
        att_dir = d / "attachments"
        # 전문 HWP/PDF (FILE_SEQ = hseq)
        for ftype, ext in (("ori", "hwp"), ("oriPdf", "pdf")):
            if download_file(http, str(hseq), ftype, att_dir / f"전문_{seq}.{ext}"):
                downloaded.append({"file_seq": str(hseq), "file_type": ftype,
                                   "saved": f"전문_{seq}.{ext}"})
        # 별지서식 첨부
        for a in attachments:
            base = _safe_name(a["name"]) if a["name"] else f"attach.{a['file_type']}"
            name = f"{a['file_seq']}_{base}"  # 파일명 충돌 방지
            if download_file(http, a["file_seq"], a["file_type"], att_dir / name):
                downloaded.append({**a, "saved": name})

    suspect = len(content) < EMPTY_CONTENT_THRESHOLD

    # 제목·분류를 주지 않는 호출 경로가 있다 — 일일 변경 목록에는 신규 규정의 제목이 없다.
    # 이미 알고 있던 값을 그 때문에 지우지 않는다. 빈 값으로 덮으면 어렵게 붙인 번호가 날아간다.
    prev = {}
    if (d / "meta.json").exists():
        try:
            prev = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        except (ValueError, OSError):
            prev = {}

    title = rule.get("title", "").strip() or (prev.get("title") or "").strip()
    inferred = False
    if not title:
        title = title_from_content(content)
        inferred = bool(title)
        log.warning("목록에도 기존 메타에도 제목이 없어 본문에서 추정: SEQ=%s → %r", seq, title)

    meta = {
        "seq": seq,
        "hseq": hseq,
        "title": title,
        "title_inferred": inferred,
        "type_code": rule.get("type_code", "") or prev.get("type_code", ""),
        "repealed": rule.get("repealed", False),
        "path": rule.get("path") or prev.get("path") or [],
        "history": history,
        "content_chars": len(content),
        "content_suspect_empty": suspect,
        "attachments_parsed": attachments,
        "attachments_downloaded": downloaded,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                 encoding="utf-8")

    # 번호를 뒤늦게 알아냈으면 이름을 맞춘다. 번호가 있는 쪽으로만 바꾼다 — 목록에 제목이
    # 없어 본문에서 추정한 회차가 이미 붙어 있는 번호를 x_로 되돌리면 안 된다.
    want = out_root / rule_dirname(title, seq)
    if want != d and not want.exists() and _RULE_NO.match(title.strip()):
        d.rename(want)
        log.info("디렉터리 이름 정규화: %s → %s", d.name, want.name)
        d = want

    if suspect:
        log.warning("본문 %d자 — 빈 페이지 의심: SEQ=%s %s", len(content), seq, rule.get("title"))
    return {"seq": seq, "ok": not suspect, "dir": d.name,
            "attachments": len(downloaded), "chars": len(content),
            "history_entries": len(history), "history_fetched": hist_fetched}
