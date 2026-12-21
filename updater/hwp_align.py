"""표시(○)와 항목의 대응이 소실된 별표를 HWP 원본에서 되살린다.

## 무엇이 문제였나

구형 위임전결표는 한 칸에 여러 항목을 세로로 쌓아 만들어져 있다. HWP 원본에서는
세부업무 19줄과 전결권자 열의 ○가 **줄 위치로** 맞춰져 있는데, kordoc 변환은 빈 줄을
버리고 내용만 `<br>`로 이어 붙인다. 그래서 "세부업무 19개, 처장 ○ 13개, 팀장 ○ 4개"처럼
개수가 어긋나고 **누가 전결하는지 읽어낼 수 없게 된다.**

실사용에서 모델이 "등록 및 수강 신청지침 → 처장 전결"이라고 단정한 근거가 이런 표였다.

## 어떻게 되살리나

pyhwp(`hwp5html`)는 셀 안의 **빈 문단까지 그대로** 내놓는다. 실측(공통사항 위임전결표):
한 행의 모든 셀이 문단 31개로 같고, 빈 문단이 ∅로 남아 있어 줄 번호로 정렬이 복원된다.

    셀1(세부업무): ['∅','① 기본 계획의 수립','② 세부시행 계획의 조정', …]
    셀2(총장):     ['∅','○',                 '∅',                    …]
    → ① 기본 계획의 수립 — 해당: 총장

이 모듈은 그렇게 되살린 결과를 **한 줄이 한 `<tr>`인 HTML 표**로 다시 써서,
기존 `chunker/table_flatten.py`가 손대지 않고 그대로 처리하게 한다.

## 범위

2026-08-08 기준 대상은 별표 2건(위임전결 규정 3-1-23의 별표 1·2), 청크 87개(11%)다.
`hwp5html`은 큰 문서에서 느리다(278KB 파일은 샌드박스에서 완료 못 함) — 그래서
필요한 파일에만 쓰고, 시간이 넘으면 기존 변환본을 그대로 둔다.

사용법:
    python3 -m updater.hwp_align <파일.hwp> --preview      # 복원 결과 미리보기
    python3 -m updater.hwp_align <파일.hwp> -o out.md      # md로 저장
"""
import argparse
import hashlib
import html
import logging
import re
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import warnings
import zlib
from pathlib import Path

from bs4 import BeautifulSoup

try:
    from bs4 import XMLParsedAsHTMLWarning
    warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
except ImportError:
    pass

log = logging.getLogger("hwp_align")

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "annex_xhtml"   # hwp5html 결과 캐시(변환이 10분 걸린다) — 키는 content_key()

MARKS = "○◯Oo●Vv✓√△◦ㅇ"
MULTIMARK = re.compile(rf"^[{MARKS}]([\s·,]*[{MARKS}]){{2,}}$")
MARKER = "<!-- hwp_align: 줄 정렬 복원본 -->"
HEAD_MAX = 3            # 머리글로 볼 수 있는 최대 행 수
# hwp5html 상한(초). 3090 실측: 278KB 교무팀 표가 584초(RSS 331MB). 다른 작업과
# 겹칠 여지를 두고 1200으로 잡는다. 초과하면 **조용히** 기존 변환본이 유지되므로
# 실패가 눈에 안 띈다 — 여유를 넉넉히 두는 편이 낫다.
TIMEOUT = int(os.environ.get("HWP_ALIGN_TIMEOUT", "1200"))

# 실행기 탐색용 추가 경로. systemd 유닛은 인터프리터를 절대경로로 부르므로
# .venv/bin이 PATH에 없다 → shutil.which만 쓰면 타이머에서 조용히 실패한다(3090 실측).
_EXTRA_BINS = ("~/.hermes/node/bin", "~/.npm-global/bin", "~/.local/bin",
               "/usr/local/bin", "/usr/bin")


def find_exe(name: str, env_var: str | None = None) -> str | None:
    """실행기 절대경로. venv → 환경변수 → PATH → 흔한 설치 경로 순으로 찾는다."""
    if env_var and os.environ.get(env_var):
        p = Path(os.environ[env_var]).expanduser()
        if p.is_file():
            return str(p)
    venv = Path(sys.executable).parent / name      # 같은 venv에 깔린 콘솔 스크립트
    if venv.is_file():
        return str(venv)
    found = shutil.which(name)
    if found:
        return found
    for d in _EXTRA_BINS:
        p = Path(d).expanduser() / name
        if p.is_file():
            return str(p)
    return None


def needs_align(md_text: str) -> bool:
    """kordoc 변환본이 정렬 소실 상태인가 — 한 칸에 표시가 여럿 몰려 있으면 그렇다."""
    if MARKER in md_text:
        return False
    soup = BeautifulSoup(md_text, "lxml")
    for cell in soup.find_all(["td", "th"]):
        txt = re.sub(r"\s+", " ", cell.get_text(" ", strip=True))
        if MULTIMARK.match(txt):
            return True
    return False


# 캐시 키에 넣는 BodyText 레코드 — 정렬 복원이 실제로 쓰는 문단·글자·셀·표.
# PARA_HEADER(66) · PARA_TEXT(67) · LIST_HEADER(72, 셀 주소·병합·문단 수) · TABLE(77)
_KEY_TAGS = frozenset({66, 67, 72, 77})
_KEY_VERSION = b"hwp_align-cache-v1"


def _records(body: bytes):
    """HWP5 레코드 스트림 → (tag, payload). 헤더: tag 10bit · level 10bit · size 12bit."""
    i = 0
    while i + 4 <= len(body):
        h = struct.unpack_from("<I", body, i)[0]
        tag, size = h & 0x3FF, h >> 20
        i += 4
        if size == 0xFFF:                       # 확장 크기
            size = struct.unpack_from("<I", body, i)[0]
            i += 4
        yield tag, body[i:i + size]
        i += size


def content_key(hwp: Path) -> str:
    """캐시 키 — 파일 바이트가 아니라 정렬 복원에 쓰이는 본문 레코드의 해시.

    규정관리시스템이 별표를 다시 올리면 글자가 같아도 파일 바이트가 바뀐다.
    2026-09-24 재게시 5건을 뜯어 보니 달라진 것은 문서 요약정보·DocInfo와 본문의
    머리말 컨트롤 식별 번호(2바이트)·구역 설정 데이터뿐이었고, 글자가 같은 쌍은
    hwp5html 결과도 바이트까지 같았다(21561↔21749). 파일명이나 파일 해시를 키로 쓰면
    그때마다 10분짜리 변환을 다시 한다.

    그래서 BodyText에서 _KEY_TAGS 레코드만 이어 해시한다. 글자·셀 구조가 바뀌면
    (교무팀 표 오타 수정처럼) 키가 달라져 새로 변환한다. 식별 번호처럼 여기 들어가는
    값이 저장할 때마다 바뀌는 경우에도 캐시를 못 쓸 뿐 틀린 결과를 쓰지는 않는다.
    HWP5가 아니거나 읽지 못하면 파일 바이트 해시로 대신한다.
    """
    h = hashlib.sha256(_KEY_VERSION)
    try:
        import olefile
        with olefile.OleFileIO(str(hwp)) as ole:
            flags = struct.unpack_from("<I", ole.openstream("FileHeader").read(), 36)[0]
            sections = sorted((e for e in ole.listdir() if e[0] == "BodyText"),
                              key=lambda e: int(e[1].removeprefix("Section")))
            if not sections:
                raise ValueError("BodyText 없음")
            for e in sections:
                raw = ole.openstream(e).read()
                body = zlib.decompress(raw, -15) if flags & 1 else raw
                h.update(f"/{e[1]}".encode())
                for tag, payload in _records(body):
                    if tag in _KEY_TAGS:
                        h.update(struct.pack("<HI", tag, len(payload)))
                        h.update(payload)
        return h.hexdigest()
    except Exception as e:
        log.info("본문 레코드로 키를 못 만들어 파일 해시 사용: %s (%s)", hwp.name, e)
        return hashlib.sha256(hwp.read_bytes()).hexdigest()


def to_xhtml(hwp: Path, workdir: Path) -> Path | None:
    """hwp5html로 셀 안 빈 문단이 살아 있는 XHTML을 만든다. 결과는 캐시한다.

    변환이 느리다(3090 실측 584초, 단일 코어 CPU 바운드). 캐시가 없으면 규정이
    개정돼 kordoc이 다시 돌 때마다 10분을 다시 쓰고, 변환 규칙을 손볼 때마다
    재검증에 10분이 든다. 캐시는 content_key()로 찾는다 — 파일명(첨부 번호 포함)을
    키로 쓰던 때는 사이트가 같은 별표를 다시 올리기만 해도 처음부터 다시 변환했다.
    """
    key = content_key(hwp)
    cache = CACHE / key / "index.xhtml"
    if cache.exists() and cache.stat().st_size:
        log.info("XHTML 캐시 사용: %s (%s)", hwp.name, key[:12])
        return cache

    exe = find_exe("hwp5html", "HWP5HTML_BIN")
    if not exe:
        log.warning("hwp5html 없음 — 설치: pip install pyhwp")
        return None
    out = workdir / "out"
    try:
        subprocess.run([exe, "--output", str(out), str(hwp)],
                       capture_output=True, timeout=TIMEOUT, check=True)
    except subprocess.TimeoutExpired:
        log.warning("hwp5html 시간 초과(%ds): %s", TIMEOUT, hwp.name)
        return None
    except subprocess.CalledProcessError as e:
        log.warning("hwp5html 실패: %s — %s", hwp.name,
                    (e.stderr or b"").decode("utf-8", "replace")[:200])
        return None
    p = out / "index.xhtml"
    if not (p.exists() and p.stat().st_size):
        return None
    cache.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(p, cache)
    _note_source(cache.parent, hwp)
    return cache


def _note_source(cache_dir: Path, hwp: Path) -> None:
    """어느 원본에서 온 캐시인지 사람이 볼 수 있게 남긴다(해시 이름만으로는 모른다)."""
    f = cache_dir / "sources.txt"
    seen = f.read_text(encoding="utf-8").splitlines() if f.exists() else []
    if hwp.name not in seen:
        f.write_text("\n".join(seen + [hwp.name]) + "\n", encoding="utf-8")


_SPACED = re.compile(r"^(?:\S ){1,}\S$")
_FIRST_ITEM = re.compile(r"^\s*[①가1]\s*[).]?")
# 항목의 시작 표식. 이걸로 시작하지 않으면 앞 항목이 접혀 넘어온 조각으로 본다.
_ITEM_HEAD = re.compile(r"^\s*(?:[①-⑳㉠-㉭]|[-–·※]|\(?\d+[).]|[가-힣][).])")


def _tidy(s: str) -> str:
    """HWP의 자간 벌리기("전 결 권 자")를 되돌린다. 한 글자 토막만 이어질 때만."""
    s = re.sub(r"\s+", " ", s).strip()
    if _SPACED.match(s) and all(len(t) == 1 for t in s.split(" ")):
        return s.replace(" ", "")
    return s


def _lines(cell) -> list[str]:
    ps = cell.find_all("p")
    if not ps:
        return [_tidy(cell.get_text(" ", strip=True))]
    return [_tidy(p.get_text(" ", strip=True)) for p in ps]


def _group_labels(labels: list[str], items: list[str]) -> list[str] | None:
    """분류 라벨을 항목 묶음에 맞춘다. 못 맞추면 None.

    라벨 셀은 다른 셀과 문단 수가 달라(30 vs 31) 줄 번호가 조금씩 밀린다 — 그대로
    이어 붙이면 "5. 소속 직원의 복무 / ② 일반 사무적인 사항"처럼 **엉뚱한 분류**가 붙는다.
    대신 항목 번호가 ①로 되돌아가는 지점을 묶음 경계로 보고 순서대로 짝짓는다.
    개수가 안 맞으면 추측하지 않고 라벨을 버린다(틀린 분류보다 없는 게 낫다).
    """
    starts = [i for i, it in enumerate(items) if it and _FIRST_ITEM.match(it)]
    if not starts or len(starts) != len(labels):
        return None
    out, g = [], -1
    for i in range(len(items)):
        if g + 1 < len(starts) and i >= starts[g + 1]:
            g += 1
        out.append(labels[g] if g >= 0 else "")
    return out


def _is_head(row) -> bool:
    cells = row.find_all(["td", "th"])
    return bool(cells) and all(len(_lines(c)) <= 1 for c in cells)


def _span(cell, key: str) -> int:
    try:
        return max(1, min(int(cell.get(key, 1)), 200))
    except (TypeError, ValueError):
        return 1


def _grid(table) -> list[list]:
    """rowspan/colspan을 전개해 직사각 격자로 만든다. 칸에는 (셀, 원본행인가)를 담는다.

    데이터 행에도 rowspan이 걸려 있다("1. 전임교원 신규채용 및 면직"이 12행을 덮는 식).
    이걸 펴지 않고 원본 `<tr>`의 셀을 그대로 찍으면 덮인 행은 칸이 하나 모자라
    **열이 통째로 한 칸씩 밀린다** — ○가 옆 열 이름에 붙어 틀린 전결권자가 된다
    (3090 실측: 데이터 행 906개 중 353개, 39%).
    """
    grid: list[list] = []
    for r, tr in enumerate(table.find_all("tr")):
        while len(grid) <= r:
            grid.append([])
        col = 0
        for cell in tr.find_all(["td", "th"]):
            while col < len(grid[r]) and grid[r][col] is not None:
                col += 1
            rs, cs = _span(cell, "rowspan"), _span(cell, "colspan")
            for dr in range(rs):
                rr = r + dr
                while len(grid) <= rr:
                    grid.append([])
                while len(grid[rr]) < col + cs:
                    grid[rr].append(None)
                for dc in range(cs):
                    grid[rr][col + dc] = (cell, dr == 0)
            col += cs
    w = max((len(r) for r in grid), default=0)
    return [r + [None] * (w - len(r)) for r in grid]


def _head_rows(rows) -> int:
    """머리글 행 수 — 첫 행 셀의 rowspan으로 판단한다.

    "모든 셀이 1줄"로 보면 안 된다. 한 항목이 한 행인 표(구형 위임전결표 다수)는
    **데이터 행도 전부 1줄**이라 머리글이 상한(3)까지 먹어 들어가고, 실제 항목이
    열 이름으로 사라진다(3090 실측: 표#0에서 "① 교원 정원 관리 — 총장" 유실).

    2단 머리글은 첫 행 셀에 rowspan=2가 걸려 있다("단위업무"가 두 행을 덮고
    "전결권자"가 colspan으로 하위 직위를 덮는 구조). `chunker/table_flatten`과 같은 규칙.
    """
    if not rows:
        return 0
    span = max((_span(c, "rowspan") for c in rows[0].find_all(["td", "th"])), default=1)
    return min(max(span, 1), max(len(rows) - 1, 0), HEAD_MAX)


def expand_table(table) -> str:
    """줄 단위로 편 HTML 표. 머리글 행은 그대로(th로) 두고, 데이터 행만 줄마다 나눈다."""
    rows = table.find_all("tr")
    if not rows:
        return ""
    n_head = _head_rows(rows)
    out = ["<table>"]
    for r in rows[:n_head]:
        tds = []
        for c in r.find_all(["td", "th"]):
            a = "".join(f' {k}="{c.get(k)}"' for k in ("rowspan", "colspan") if c.get(k))
            tds.append(f"<th{a}>{html.escape(_lines(c)[0] if _lines(c) else '')}</th>")
        out.append("<tr>" + "".join(tds) + "</tr>")

    g = _grid(table)
    for gr in g[n_head:]:
        # 덮인 칸: 값이 1줄이면 분류 라벨이므로 그대로 이어 쓰고(세로 병합의 뜻),
        # 여러 줄이면 첫 행에서만 펴고 나머지 행에서는 비운다(중복 방지).
        cells = []
        for item in gr:
            if item is None:
                cells.append([""])
                continue
            cell, origin = item
            ls = _lines(cell)
            cells.append(ls if (origin or len(ls) <= 1) else [""])
        if not cells:
            continue
        n = max(len(c) for c in cells)
        if n <= 1:                       # 이미 한 줄짜리 행 — 그대로 둔다
            out.append("<tr>" + "".join(f"<td>{html.escape(c[0] if c else '')}</td>"
                                        for c in cells) + "</tr>")
            continue
        grid = [[(c[k] if k < len(c) else "") for c in cells] for k in range(n)]
        labels = _group_labels([v for v in (g[0] for g in grid) if v],
                               [g[1] if len(g) > 1 else "" for g in grid])
        emitted: list[list[str]] = []
        for k, vals in enumerate(grid):
            if not any(vals[1:]):        # 분류만 있고 내용이 없는 줄은 버린다
                continue
            row = [(labels[k] if labels else "")] + vals[1:]
            # HWP에서 한 항목이 두 문단으로 접히면 뒷줄은 표시가 없는 조각이 된다
            # ("… 국내‧외 타 대학간 교류교" / "육 취득학점 인정"). 앞 항목에 이어 붙인다 —
            # 따로 두면 "답 없는 줄"로 남아 전결권자가 없는 항목처럼 보인다.
            if (emitted and row[1] and not _ITEM_HEAD.match(row[1])
                    and not any(v in MARKS for v in row[2:])):
                emitted[-1][1] = (emitted[-1][1] + " " + row[1]).strip()
                continue
            emitted.append(row)
        for row in emitted:
            out.append("<tr>" + "".join(f"<td>{html.escape(v)}</td>" for v in row) + "</tr>")
    out.append("</table>")
    return "\n".join(out)


def align_html(hwp: Path) -> str | None:
    """HWP → 줄 정렬이 복원된 마크다운(HTML 표 포함). 실패하면 None."""
    with tempfile.TemporaryDirectory() as td:
        x = to_xhtml(hwp, Path(td))
        if x is None:
            return None
        soup = BeautifulSoup(x.read_text(encoding="utf-8"), "lxml")
        tables = soup.find_all("table")
        if not tables:
            return None

        # 문단과 표를 **원래 순서대로** 내보낸다.
        #
        # 문서 머리말만 맨 위에 모으면 두 가지가 한꺼번에 망가진다(2026-08-08 실측):
        # 1. `chunker/table_flatten.label_before()`가 "표 바로 앞 소제목"으로 소속을 찾는데,
        #    소제목이 사라져 160청크 전부에 첫 표의 라벨이 붙었다 — 부서 식별이 무효화됐다.
        # 2. 표 밖 텍스트가 짧아져 `split_table`의 lead로 잡히고, 규정명·쪽번호·개정이력이
        #    모든 청크 머리에 반복돼 dense·sparse 신호를 희석시켰다(Q3 미검출).
        parts = [MARKER]
        for el in soup.find_all(["p", "table"]):
            if el.name == "table":
                parts.append(expand_table(el))
            # hwp5html은 표를 <p> 안에 넣는다. 그 문단을 텍스트로 읽으면 표 내용이
            # 통째로 소제목이 된다 — 표를 품은 문단과 표 안 문단은 모두 건너뛴다.
            elif not el.find_parent("table") and el.find("table") is None:
                t = _tidy("".join(ch for ch in el.get_text(" ", strip=True)
                                  if ch.isprintable() and ord(ch) < 0xF0000))
                if len(t) >= 4 and not t.isdigit():
                    parts.append(t)
        return "\n\n".join(p for p in parts if p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("hwp")
    ap.add_argument("-o", "--out")
    ap.add_argument("--preview", action="store_true", help="복원된 행을 사람이 읽는 형태로 출력")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    md = align_html(Path(a.hwp))
    if md is None:
        log.error("복원 실패")
        return 1
    if a.out:
        Path(a.out).write_text(md, encoding="utf-8")
        log.info("저장: %s (%d자)", a.out, len(md))
    if a.preview or not a.out:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from chunker.table_flatten import flatten_to_lines
        lines, _ = flatten_to_lines(md)
        for l in lines[:40]:
            print(" ", l)
        print(f"  … 총 {len(lines)}줄")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
