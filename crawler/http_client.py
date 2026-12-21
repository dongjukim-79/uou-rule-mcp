"""요청 간격·재시도가 적용된 HTTP 세션. 로그인 POST는 재시도 금지(캡차 활성화 위험)."""
import logging
import random
import time

import requests

from .config import MIN_DELAY, MAX_DELAY, load_env

log = logging.getLogger(__name__)

# 기본은 정체를 밝히는 UA. 학교 사이트는 브라우저가 아닌 UA에도 같은 응답을 준다(2026-11-06
# 본문·개정일 검색·첨부 확인). 로그인(SSO)을 쓰는 학내 운영은 CRAWLER_USER_AGENT로 브라우저
# UA를 줄 수 있다 — SSO 화면이 브라우저가 아닐 때 다르게 굴 가능성을 피하려고.
DEFAULT_UA = "uou-rule-mcp/1.0"


class Http:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = load_env().get("CRAWLER_USER_AGENT") or DEFAULT_UA

    def _pause(self):
        time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))

    def _request(self, method: str, url: str, retries: int = 3, **kw) -> requests.Response:
        kw.setdefault("timeout", 60)
        last = None
        for attempt in range(1, retries + 1):
            self._pause()
            try:
                r = self.s.request(method, url, **kw)
                if r.status_code >= 500:
                    raise requests.HTTPError(f"{r.status_code} server error", response=r)
                r.raise_for_status()
                return r
            except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as e:
                last = e
                if attempt < retries:
                    wait = 2 ** attempt
                    log.warning("%s %s 실패(%s) — %ds 후 재시도 %d/%d", method, url, e, wait, attempt, retries)
                    time.sleep(wait)
        raise last

    def get(self, url: str, **kw) -> requests.Response:
        return self._request("GET", url, **kw)

    def post(self, url: str, *, retries: int = 3, **kw) -> requests.Response:
        return self._request("POST", url, retries=retries, **kw)

    def post_xhr(self, url: str, data: dict, **kw) -> requests.Response:
        """lmxsrv areaC 계열은 X-Requested-With 없으면 페이지 셸만 반환."""
        headers = kw.pop("headers", {})
        headers["X-Requested-With"] = "XMLHttpRequest"
        return self._request("POST", url, data=data, headers=headers, **kw)

    def post_once(self, url: str, **kw) -> requests.Response:
        """재시도 없는 단일 POST (로그인 전용)."""
        return self._request("POST", url, retries=1, **kw)
