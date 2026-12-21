"""규정 열거.

경로 1: lawTreeNodes.do 트리 재귀 (제목·규정번호·편 경로 확보, hseq는 0으로 옴)
경로 2: lawListManager_areaC.do 목록 XHR — readLaw('1301', seq, hseq)에서 현행 hseq 추출
경로 3: dateLawSerach_areaC.do 개정일 검색 — 현행 463건 교차검증용
"""
import logging
import re

from .config import DATA_DIR, URL_TREE, URL_LIST, URL_DATE_SEARCH
from .http_client import Http

log = logging.getLogger(__name__)

_TAG = re.compile(r"<[^>]+>")


def _clean_title(title: str) -> tuple[str, bool]:
    """HTML 태그 제거 + [폐지] 여부 반환."""
    repealed = "[폐지]" in title
    t = _TAG.sub("", title).replace("[폐지]", "").strip()
    return t, repealed

# readLaw('1301', 123, 456) / readLaw('1301','123','456')
_READLAW = re.compile(r"readLaw\(\s*'?(\w+)'?\s*,\s*'?(\d+)'?\s*,\s*'?(\d+)'?\s*\)")
# showPopup('/lmxsrv/law/lawFullView.do?SEQ=82&SEQ_HISTORY=3482', ...) — 개정일 검색 응답 실측(2026-08-06)
_VIEWLINK = re.compile(r"lawFullView\.do\?SEQ=(\d+)&(?:amp;)?SEQ_HISTORY=(\d+)")


def _extract_pairs(text: str) -> list[tuple[int, int, str]]:
    """(seq, hseq, type_code) 쌍 추출 — readLaw·lawFullView 두 마크업 모두 지원."""
    out = [(int(s), int(h), tc) for tc, s, h in _READLAW.findall(text)]
    out += [(int(s), int(h), "") for s, h in _VIEWLINK.findall(text)]
    return out


def tree_nodes(http: Http, parent: int, depth: int, lawgroup: int = 1) -> list:
    r = http.get(URL_TREE, params={"LAWGROUP": lawgroup, "PARENT": parent, "TREEDEPTH": depth})
    try:
        return r.json()
    except ValueError:
        log.warning("트리 응답이 JSON 아님 (PARENT=%s): %.200s", parent, r.text)
        return []


def walk_tree(http: Http, lawgroup: int = 1, root_keys=None) -> list[dict]:
    """전체 트리 재귀. leaf(folder=='0') 목록 반환, path에 편/폴더 경로 기록."""
    leaves = []

    def _walk(parent_key, depth, path):
        for node in tree_nodes(http, parent_key, depth, lawgroup):
            title = node.get("title", "")
            if str(node.get("folder", "0")) != "0":
                _walk(node["key"], depth + 1, path + [title])
            else:
                clean, repealed = _clean_title(title)
                leaves.append({
                    "seq": int(node["key"]),
                    "hseq_tree": int(node.get("hseq", 0)),  # 트리에서는 0
                    "title": clean,
                    "repealed": repealed,
                    "type_code": node.get("typeCode", ""),
                    "path": path,
                })

    # 루트 자동 탐색: PARENT=0/1 시도 후 실패하면 실측 추정값(제1편 key=2 확인, 2~7 추정)
    roots = root_keys
    if roots is None:
        for probe in (0, 1):
            nodes = tree_nodes(http, probe, 0, lawgroup)
            if nodes:
                roots = [(n["key"], n.get("title", "")) for n in nodes]
                log.info("트리 루트 자동 탐색 성공(PARENT=%d): %s", probe, roots)
                break
        else:
            roots = [(k, f"제{k - 1}편(추정)") for k in range(2, 8)]
            log.info("트리 루트 자동 탐색 실패 — 추정 루트 사용: %s", roots)
    for key, title in roots:
        _walk(key, 1, [title] if title else [])
    return leaves


def _paged_readlaw(http: Http, url: str, base_data: dict) -> dict[int, dict]:
    """페이지를 넘기며 readLaw 쌍 수집. {seq: {seq, hseq, type_code}}"""
    found: dict[int, dict] = {}
    page = 1
    while True:
        data = dict(base_data, PAGE=page)
        r = http.post_xhr(url, data)
        pairs = _extract_pairs(r.text)
        if page == 1 and not pairs:
            # 진단: 응답 원문 저장 (readLaw 미검출 원인 분석용)
            name = url.rsplit("/", 1)[-1].replace(".do", "")
            dbg = DATA_DIR / "debug"
            dbg.mkdir(parents=True, exist_ok=True)
            (dbg / f"{name}_p1.html").write_text(
                f"<!-- URL: {url}\ndata: {data}\nstatus: {r.status_code}\nlen: {len(r.text)} -->\n{r.text}",
                encoding="utf-8")
            log.warning("%s 1페이지에서 readLaw 미검출(%d자) — data/debug/%s_p1.html 저장",
                        name, len(r.text), name)
        new = 0
        for seq, hseq, type_code in pairs:
            if seq not in found:
                found[seq] = {"seq": seq, "hseq": hseq, "type_code": type_code}
                new += 1
        log.debug("%s PAGE=%d: %d쌍 (신규 %d)", url.rsplit("/", 1)[-1], page, len(pairs), new)
        if not pairs or new == 0:
            break
        page += 1
        if page > 200:  # 안전장치
            log.warning("페이지 200 초과 — 중단")
            break
    return found


def list_rules(http: Http, lawgroup: int = 1) -> dict[int, dict]:
    """목록 XHR로 (seq → 현행 hseq) 수집."""
    return _paged_readlaw(http, URL_LIST, {
        "SEQ": "", "PAGE_MODE": "0", "LAWGROUP": lawgroup, "TREE_MODE": "0",
    })


def list_by_date(http: Http) -> dict[int, dict]:
    """개정일 검색 경로 — 현행 열거 교차검증(페이지당 10건, 47페이지 실측)."""
    return _paged_readlaw(http, URL_DATE_SEARCH, {"SEARCH_DATE": "1"})


def enumerate_current(http: Http, lawgroup: int = 1) -> list[dict]:
    """트리(제목·경로) + 개정일 검색(hseq) 병합. 부족분은 목록 XHR로 보강."""
    leaves = walk_tree(http, lawgroup)
    log.info("트리 leaf: %d건", len(leaves))
    dated = list_by_date(http)  # 1차 hseq 소스 (실측 검증됨)
    log.info("개정일 검색: %d건", len(dated))

    merged = []
    missing = []
    for leaf in leaves:
        info = dated.get(leaf["seq"])
        if info:
            leaf["hseq"] = info["hseq"]
        else:
            missing.append(leaf)
        merged.append(leaf)

    if missing:
        log.info("hseq 미확보 %d건 — 목록 XHR로 보강 시도", len(missing))
        listed = list_rules(http, lawgroup)
        for leaf in missing:
            info = listed.get(leaf["seq"])
            if info:
                leaf["hseq"] = info["hseq"]
            else:
                log.warning("hseq 확보 실패: %s %s%s", leaf["seq"], leaf["title"],
                            " [폐지]" if leaf.get("repealed") else "")

    # 검색에만 있고 트리에 없는 항목도 포함(제목은 추후 title.html에서)
    tree_seqs = {l["seq"] for l in leaves}
    for seq, info in dated.items():
        if seq not in tree_seqs:
            log.warning("트리에 없는 검색 항목: SEQ=%d", seq)
            merged.append({"seq": seq, "hseq": info["hseq"], "title": "",
                           "repealed": False, "type_code": info["type_code"], "path": []})
    return merged
