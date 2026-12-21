"""울산대 SSO 로그인.

절차(phase0 검증):
1. GET /lmxsrv/member/ulsanHome.do → JS 리다이렉트로 s.ulsan.ac.kr 로그인 페이지 도달(쿠키 확보)
2. 로그인 폼의 hidden 필드 수집 + id/pw 주입 → POST loginProcess
3. JS/폼 리다이렉트 추적으로 rule.ulsan.ac.kr 복귀 → "환영합니다" 확인

실패 시 즉시 중단(재시도 금지 — 캡차 활성화 위험). data/login_debug/에 응답 덤프 저장.
"""
import logging
import re
from pathlib import Path

from .config import BASE, DATA_DIR, URL_HOME, SSO_LOGIN_PROCESS
from .http_client import Http

log = logging.getLogger(__name__)

DEBUG_DIR = DATA_DIR / "login_debug"


class LoginError(RuntimeError):
    pass


_JS_REDIRECT = [
    re.compile(r"location(?:\.href)?\s*=\s*['\"]([^'\"]+)['\"]"),
    re.compile(r"location\.replace\(\s*['\"]([^'\"]+)['\"]"),
    re.compile(r'http-equiv=["\']refresh["\'][^>]*url=([^"\'>\s]+)', re.I),
]
_FORM = re.compile(r"<form[^>]*>.*?</form>", re.S | re.I)
_FORM_ACTION = re.compile(r"action\s*=\s*['\"]([^'\"]*)['\"]", re.I)
_INPUT = re.compile(r"<input[^>]*>", re.I)
_ATTR = re.compile(r"(\w+)\s*=\s*['\"]([^'\"]*)['\"]")


def _absolutize(url: str, current: str) -> str:
    if url.startswith("http"):
        return url
    if url.startswith("/"):
        m = re.match(r"(https?://[^/]+)", current)
        return m.group(1) + url
    return current.rsplit("/", 1)[0] + "/" + url


def _dump(name: str, resp):
    DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    p = DEBUG_DIR / f"{name}.html"
    p.write_text(f"<!-- URL: {resp.url}\nstatus: {resp.status_code} -->\n{resp.text}",
                 encoding="utf-8")


def _form_fields(form_html: str) -> dict:
    """폼 안 모든 input의 name→value (password/checkbox 제외한 기본값 유지)."""
    fields = {}
    for tag in _INPUT.findall(form_html):
        attrs = dict(_ATTR.findall(tag))
        name = attrs.get("name")
        if not name:
            continue
        itype = attrs.get("type", "text").lower()
        if itype in ("checkbox", "radio") and "checked" not in tag.lower():
            continue
        if itype in ("submit", "button", "image"):
            continue
        fields[name] = attrs.get("value", "")
    return fields


def _bridge_action(form_html: str, text: str, current_url: str) -> str | None:
    """브릿지 폼의 action 해석: 폼 속성 → JS 직접 할당 → JS 변수 할당 순."""
    am = _FORM_ACTION.search(form_html)
    if am and am.group(1):
        return _absolutize(am.group(1), current_url)
    m = re.search(r"\.action\s*=\s*['\"]([^'\"]+)['\"]", text)
    if m:
        return _absolutize(m.group(1), current_url)
    m = re.search(r"\.action\s*=\s*(\w+)\s*;", text)
    if m:
        mv = re.search(r"var\s+" + re.escape(m.group(1)) + r"\s*=\s*['\"]([^'\"]+)['\"]", text)
        if mv:
            return _absolutize(mv.group(1), current_url)
    return None


def _is_bridge_form(form_html: str) -> bool:
    """hidden 입력만 있거나 빈 폼(사용자 입력 없음) = SSO 브릿지 폼.
    (saveToken.html의 form-agentProc는 빈 폼을 JS가 그대로 제출한다)"""
    for tag in _INPUT.findall(form_html):
        attrs = dict(_ATTR.findall(tag))
        if attrs.get("type", "text").lower() not in ("hidden", "submit"):
            return False
    return True


# 실행되지 않는 조건 분기의 안내 페이지(보안모듈 설치 등) — 따라가지 않는다
_SKIP_REDIRECT = re.compile(r"download|install|isignplus|plugin|setup", re.I)


def follow_js_redirects(http: Http, resp, max_hops: int = 6, dump_prefix: str | None = None):
    """JS/meta 리다이렉트·자동제출 브릿지 폼을 최대 max_hops회 따라간다."""
    for hop in range(max_hops):
        if dump_prefix:
            _dump(f"{dump_prefix}_hop{hop}", resp)
        text = resp.text
        if "환영" in text or "로그아웃" in text:  # 로그인 완료 — 더 따라가지 않음
            return resp
        # 자동 제출 브릿지 폼 (제출은 인라인 .submit() 또는 외부 스크립트가 수행)
        forms = _FORM.findall(text)
        bridge = None
        if len(forms) == 1 and _is_bridge_form(forms[0]):
            action = _bridge_action(forms[0], text, resp.url)
            if action:
                bridge = (action, _form_fields(forms[0]))
        else:
            # 폼이 여럿이면 action이 명시된 브릿지 폼(hidden 전용/빈 폼)을 선택
            for f in forms:
                am = _FORM_ACTION.search(f)
                if am and am.group(1) and _is_bridge_form(f):
                    bridge = (_absolutize(am.group(1), resp.url), _form_fields(f))
                    break
        if bridge:
            log.debug("브릿지 폼 제출 → %s", bridge[0])
            resp = http.post(bridge[0], data=bridge[1])
            continue
        followed = False
        for pat in _JS_REDIRECT:
            for m in pat.finditer(text):
                url = m.group(1)
                if _SKIP_REDIRECT.search(url):
                    log.debug("리다이렉트 후보 무시(설치 안내 추정): %s", url)
                    continue
                log.debug("JS 리다이렉트 → %s", url)
                resp = http.get(_absolutize(url, resp.url))
                followed = True
                break
            if followed:
                break
        if not followed:
            return resp
    return resp


def login_if_configured(http: Http, env: dict) -> bool:
    """RULE_USER_ID·RULE_USER_PW가 있으면 로그인하고 True, 없으면 비로그인으로 False.

    비로그인으로도 목록·본문·첨부(HWP)·개정일 검색이 모두 된다(2026-11-06 확인: 전수 469건,
    현행 개정판 번호가 로그인 수집본과 전부 일치). 차이는 하나 — 학교가 외부 목록에서 숨긴
    규정(교원 보수 규정·일반직원 보수규정)은 비로그인 목록과 개정일 검색에 나오지 않아
    수집되지 않는다. 공개판은 이 기본값(비로그인)으로 쓰고, 학내 운영만 계정을 둔다.
    """
    uid, pw = env.get("RULE_USER_ID"), env.get("RULE_USER_PW")
    if uid and pw:
        login(http, uid, pw)
        return True
    log.info("계정 미설정 — 비로그인 모드(외부 공개 목록만 수집, 비공개 목록 규정 제외)")
    return False


def login(http: Http, user_id: str, user_pw: str):
    # 1) 규정시스템 → SSO 로그인 페이지 (JS 리다이렉트 추적, 쿠키 확보)
    r = http.get(URL_HOME)
    r = follow_js_redirects(http, r)
    log.info("SSO 로그인 페이지: %s", r.url)
    _dump("1_sso_page", r)

    # 2) 로그인 폼 hidden 필드 수집(있으면) + 계정 주입
    data = {"agentId": "89", "databaseMode": "1", "captcha": ""}
    for form_html in _FORM.findall(r.text):
        f = _form_fields(form_html)
        if "id" in f and "pw" in f or "agentId" in f:
            data.update(f)
            break
    data.update({"id": user_id, "pw": user_pw})
    data.setdefault("captcha", "")
    log.info("loginProcess POST 필드: %s", [k for k in data])

    r = http.post_once(SSO_LOGIN_PROCESS, data=data, headers={"Referer": r.url})
    _dump("2_login_process", r)
    r = follow_js_redirects(http, r, dump_prefix="2f")

    # 3) 복귀 확인 — 브릿지가 어디서 끝났든 rule 메인(main.do)을 직접 조회
    def _logged_in(text: str) -> bool:
        return "환영" in text or "로그아웃" in text or "logout" in text.lower()

    if not _logged_in(r.text):
        from .config import URL_MAIN
        r = http.get(URL_MAIN)
        _dump("3_main", r)
    if not _logged_in(r.text):
        raise LoginError(
            "로그인 확인 실패 — 즉시 중단합니다(재시도 금지: 캡차 활성화 위험). "
            f"최종 URL: {r.url} · 디버그 덤프: {DEBUG_DIR}"
        )
    m = re.search(r"([가-힣]{2,4})님", r.text)
    log.info("로그인 성공: %s", m.group(0) if m else "로그인 마커 확인")
    return r
