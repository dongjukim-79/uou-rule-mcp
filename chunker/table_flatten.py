"""별표의 HTML 표를 행 단위 자연어로 펴는 변환기.

문제: 별표를 HTML 표 그대로 색인하면 태그가 텍스트의 63%(중앙값)를 차지하고,
      "○가 어느 열에 있는가"가 의미를 결정하는데 그 정보가 임베딩에 전달되지 않는다.
      실측: "등록 및 수강 신청지침 전결권자" 미검출, "중국어·중국학 졸업학점" 20위.

해결: 표를 행 단위로 펴서 "분류 / 항목 — 열이름: 값" 문장으로 만든다.
      rowspan/colspan을 전개하되 **같은 셀은 한 번만** 쓰고, ○ 같은 표시는
      그 열의 헤더명으로 바꾼다.

  <tr><td>① 등록 및 수강 신청지침</td><td></td><td></td><td>○</td>…
    → "5. 등록 및 수강 신청 / ① 등록 및 수강 신청지침 — 해당: 전결권자 학 장"

결과(2026-08-08): 별표 청크 469 → 794개, 본문 0.87M → 0.57M자.
청크 p95가 1,153자로 리랭커 입력 창(1,200자) 안에 들어와 절단 손실이 사라졌다.
"""
import re

from bs4 import BeautifulSoup

MARKS = {"○", "◯", "O", "o", "●", "V", "v", "✓", "√", "㉠", "△", "◦", "ㅇ"}

# 한 칸에 표시가 여러 개 몰려 있는 경우("○ ○ ○ ○"). HWP 원본에서는 세로로 항목과
# 맞춰져 있었는데 변환하며 빈 줄이 사라져 **어느 항목의 표시인지 알 수 없다.**
# 이런 표에서 "누가 전결하는가"를 읽어내면 틀린 답이 된다 — 표시만 하고 판단은 넘긴다.
_MULTIMARK = re.compile(r"^[○◯Oo●Vv✓√㉠△◦ㅇ]([\s·,]*[○◯Oo●Vv✓√㉠△◦ㅇ]){2,}$")
_WS = re.compile(r"\s+")


_RULE_LINE = re.compile(r"[━─—=_·]{4,}")


def _clean(s: str) -> str:
    s = _RULE_LINE.sub(" ", (s or "").replace("\xa0", " "))
    return _WS.sub(" ", s).strip()


def expand_grid(table) -> list[list[tuple[str, int]]]:
    """rowspan/colspan을 전개해 직사각 격자로 만든다.
    각 칸은 (텍스트, 원본 셀 id) — 병합 셀을 나중에 한 번만 쓰기 위해 id를 남긴다."""
    grid: list[list[tuple[str, int] | None]] = []
    cid = 0
    for r, tr in enumerate(table.find_all("tr")):
        while len(grid) <= r:
            grid.append([])
        col = 0
        for cell in tr.find_all(["td", "th"]):
            while col < len(grid[r]) and grid[r][col] is not None:
                col += 1
            try:
                rs, cs = int(cell.get("rowspan", 1)), int(cell.get("colspan", 1))
            except ValueError:
                rs = cs = 1
            rs, cs = max(1, min(rs, 200)), max(1, min(cs, 60))
            item = (_clean(cell.get_text(" ", strip=True)), cid)
            cid += 1
            for dr in range(rs):
                rr = r + dr
                while len(grid) <= rr:
                    grid.append([])
                row = grid[rr]
                while len(row) < col + cs:
                    row.append(None)
                for dc in range(cs):
                    row[col + dc] = item
            col += cs
    width = max((len(r) for r in grid), default=0)
    return [[(c if c is not None else ("", -1)) for c in r] + [("", -1)] * (width - len(r))
            for r in grid]


def _header_rows(table, grid, offset: int = 0) -> int:
    """헤더 행 수. th가 이어지는 행 수와, 첫 행 셀의 rowspan 중 큰 값을 쓴다
    (상위 헤더가 rowspan/colspan으로 2단 구성되는 표가 많다).
    offset은 앞서 걷어낸 제목 행 수."""
    trs = table.find_all("tr")[offset:]
    n_th = 0
    for tr in trs:
        if tr.find("th"):
            n_th += 1
        else:
            break
    n_span = 0
    if trs:
        for cell in trs[0].find_all(["td", "th"]):
            try:
                n_span = max(n_span, int(cell.get("rowspan", 1)))
            except ValueError:
                pass
    n = max(n_th, n_span)
    if n == 0 and len(grid) > 1:
        n = 1
    return min(n, max(len(grid) - 1, 0))


def _uniq_cells(row) -> int:
    return len({cid for _, cid in row if cid != -1})


def split_header(grid, table) -> tuple[list[str], list, list[str]]:
    """(열 이름, 데이터 행, 제목 줄). 표 맨 위의 '한 칸으로 전체를 덮는' 행은
    헤더가 아니라 표 제목이므로 분리한다(산학협력단 위임전결표 등)."""
    titles = []
    start = 0
    while start < len(grid) - 1 and _uniq_cells(grid[start]) <= 1:
        t = grid[start][0][0] if grid[start] else ""
        if t:
            titles.append(t)
        start += 1
    grid = grid[start:]

    n_head = _header_rows(table, grid, offset=start)
    if n_head <= 0:
        width = len(grid[0]) if grid else 0
        return [""] * width, grid, titles

    head_rows = grid[:n_head]
    names = []
    for i in range(len(grid[0])):
        parts, seen = [], set()
        for hr in head_rows:
            v = hr[i][0] if i < len(hr) else ""
            if v and v not in seen:
                parts.append(v)
                seen.add(v)
        names.append(" ".join(parts))
    return names, grid[n_head:], titles


def common_prefix(names: list[str]) -> list[str]:
    """3개 이상의 열이 공유하는 긴 앞머리(예: "전결권자", "이수구분별 최소이수학점")."""
    toks = [n.split() for n in names if n]
    best: list[str] = []
    for cand in toks:
        for k in range(len(cand), 0, -1):
            pre = cand[:k]
            if len(" ".join(pre)) <= 4:     # 짧은 접두는 떼어도 이득이 없다
                continue
            share = sum(1 for t in toks if t[:k] == pre and len(t) > k)
            if share >= 3 and len(" ".join(pre)) > len(" ".join(best)):
                best = pre
                break
    return best


def header_line(names: list[str]) -> str:
    """표 항목 줄. 열 이름을 **있는 그대로** 이어 붙인다.

    압축을 시도했다가 되돌렸다(2026-08-08 실측). "전결권자 부총장 | 전결권자 학장 |
    전결권자 부학장 | 전결권자 팀장"을 "전결권자: 부총장, 학장, 부학장, 팀장"으로
    줄이면 머리글이 64자 → 47자가 되지만, 같은 조건에서 **MRR이 0.817 → 0.692로
    떨어졌다**(Q6 1위 → 4위).

    머리글 반복이 청크를 희석시킨다는 게 직관이었지만 측정은 반대였다 — 반복되는
    "전결권자"가 그 표의 어휘 신호를 이루고 있었고, 압축이 그걸 약화시켰다.
    길이를 줄이는 것이 항상 이득은 아니다.
    """
    return " | ".join(dict.fromkeys(n for n in names if n))


def short_names(names: list[str]) -> list[str]:
    """행 문장에서 쓸 짧은 열 이름.

    2단 헤더를 그대로 쓰면 "이수구분별 최소이수학점 교필: 12, 이수구분별 최소이수학점
    교양계: 30, …"처럼 상위 헤더가 열마다 반복돼 문장의 대부분이 중복이 된다.
    3개 이상의 열이 공유하는 긴 앞머리는 떼어낸다(표 항목 줄에는 그대로 남아 있다).
    """
    best = common_prefix(names)
    if not best:
        return list(names)
    out = []
    for n in names:
        t = n.split()
        out.append(" ".join(t[len(best):])
                   if (t[:len(best)] == best and len(t) > len(best)) else n)
    return out


# 열 이름이 이렇게 생겼으면 머리글이 아니라 데이터가 새어든 것이다. 표시(○)의 답으로
# 쓰면 "해당: 세부업무 ① 교원 정원 관리" 같은 없는 답이 나간다(3090 실측 34줄).
# 머리글 인식을 고쳐도 남는 잔여분을 막는 안전망 — 틀린 답보다 없는 답이 낫다.
_DATAISH = re.compile(r"[①-⑳㉠-㉭]|^(단위업무|세부업무)")


def _mark_name(name: str, i: int) -> str | None:
    n = (name or "").strip()
    if not n or _DATAISH.search(n) or len(n) > 28:
        return None
    return n


def row_to_text(names: list[str], row, full: list[str] | None = None) -> str:
    """한 행 → 자연어. 병합 셀은 한 번만, 표시(○)는 그 열 이름으로.

    names는 짧은 이름(값 설명용), full은 원래 이름 — ○ 표시는 그 자체가 답이므로
    "전결권자 학 장"처럼 상위 헤더까지 붙은 원래 이름을 쓴다."""
    labels, pairs, marked, used = [], [], [], set()
    for i, (val, cid) in enumerate(row):
        if not val or (cid != -1 and cid in used):
            continue
        used.add(cid)
        name = names[i] if i < len(names) else ""
        if val in MARKS:
            fname = _mark_name((full[i] if full and i < len(full) else "") or name, i)
            if fname:
                marked.append(fname)
        elif not name:
            labels.append(val)
        else:
            pairs.append((name, val))

    head_vals = [v for _, v in pairs[:2]]
    rest = pairs[2:]
    out = " / ".join(x for x in labels + head_vals if x)
    if rest:
        detail = ", ".join(f"{n}: {v}" for n, v in rest)
        out = f"{out} — {detail}" if out else detail
    if marked:
        m = ", ".join(dict.fromkeys(marked))
        out = f"{out} — 해당: {m}" if out else f"해당: {m}"
    return out.strip(" —/")


_TOP = re.compile(r"^\s*\d+(?:-\d+)?\.\s*\S")     # "43. 의과대학 위임전결권 구분표"
_ANGLE = re.compile(r"<[^<>]*>")           # "<개정 2014. 6. 1, …>" — 검색에 무의미
_MDJUNK = re.compile(r"^[\s|:*#>-]*$")     # 마크다운 표 구분선 등


def _title_clean(s: str) -> str:
    s = _ANGLE.sub("", s or "")
    s = s.strip().lstrip("#*> ").strip()
    return _clean(s)


def label_before(table) -> str:
    """표 바로 앞의 소제목. 위임전결표처럼 한 파일에 부서별 표가 수십 개 이어지는
    경우, 이 라벨이 없으면 "① 등록 및 수강 신청지침 → 학장"이 어느 부서 것인지
    알 수 없어 **다른 부서의 답을 반환**한다(실측: 대학원 표와 의과대학 표가 동점).
    """
    near, top = "", ""
    n = table
    for _ in range(400):
        n = n.previous_sibling
        if n is None:
            break
        if getattr(n, "name", None) == "table":
            # 앞 표의 셀 내용은 제목이 아니다. 행 머리글("43. 시설 및 연구실안전 관리")이
            # 제목 형식과 똑같이 생겨서 읽으면 엉뚱한 소속이 붙는다.
            continue
        s = n.get_text("\n", strip=True) if hasattr(n, "get_text") else str(n)
        lines = [x.strip() for x in (s or "").split("\n") if _clean(x)]
        if not lines:
            continue
        for line in reversed(lines):
            if _MDJUNK.match(line) or line.count("|") >= 3:
                continue
            cand = _title_clean(line)
            if len(cand) < 4:
                continue
            if not near:
                # 앞 블록에 "37. …구분표 / 삭제 / 38. …구분표" 식으로 제목이 여럿이면
                # 표의 임자는 마지막(=가장 가까운) 제목이다.
                near = cand
            if _TOP.match(cand) and "삭제" not in cand:
                top = cand
                break
        if top:
            break
    if top and near and top != near and near not in top:
        return f"{top[:70]} / {near[:40]}"
    return (top or near)[:80]


def flatten_tables(html: str) -> tuple[list[dict], str]:
    """HTML의 표들을 표 단위로 편다.

    반환: ([{title, header, rows}], 표 밖 텍스트)
    한 파일에 표가 여럿이면 **표마다 헤더가 다르므로** 반드시 표 단위로 유지해야 한다
    (섞으면 뒤 표의 행에 앞 표의 헤더가 붙어 잘못된 정보가 된다).
    """
    soup = BeautifulSoup(html, "lxml")
    found = soup.find_all("table")
    labels = [label_before(t) for t in found]     # decompose 전에 미리 걷는다
    tables = []
    for table, label in zip(found, labels):
        grid = expand_grid(table)
        if not grid:
            continue
        names, body, titles = split_header(grid, table)
        shorts = short_names(names)
        rows, prev, aligned = [], None, True
        for row in body:
            if any(_MULTIMARK.match(v) for v, _ in row):
                aligned = False
            t = row_to_text(shorts, row, names)
            if t and t != prev:
                rows.append(t)
                prev = t
        tables.append({
            "aligned": aligned,  # False면 표시(○)와 항목의 대응이 소실된 표
            "label": label,      # 소속(메타 전용 — 본문에 넣으면 검색이 나빠진다)
            "title": " / ".join(titles),
            "header": header_line(names),
            "rows": rows,
        })
        table.decompose()
    return tables, _clean(soup.get_text(" ", strip=True))


def flatten_to_lines(html: str) -> tuple[list[str], str]:
    """표별 헤더를 앞에 붙인 평면 줄 목록(디버깅·표시용)."""
    tables, outside = flatten_tables(html)
    lines = []
    for t in tables:
        if t["title"]:
            lines.append(f"[표] {t['title']}")
        if t["header"]:
            lines.append(f"[표 항목] {t['header']}")
        lines.extend(t["rows"])
    return lines, outside
