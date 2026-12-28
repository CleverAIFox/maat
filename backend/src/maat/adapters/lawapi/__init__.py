"""법제처 국가법령정보 공동활용 Open API를 부르는 근거 출처(ADR-0002 예비 경로, #83).

지금은 판례 본문(target=prec)만 받는다. law-mcp는 판결문 전문을 잘라 주기 때문이다.

OC 키는 환경 변수 LAW_OC로만 받는다(`just secret run`, secrets.txt의 law-oc). 요청
인자와 원응답, 오류 글 어디에도 남기지 않는다. 원응답은 저장 전에 scrub을 거친다.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from maat.adapters.call import TransientError, call
from maat.core.bronze import LAW_API, Request, SourceError, scrub

BASE = "https://www.law.go.kr/DRF/lawService.do"
TARGETS = {"prec"}
TIMEOUT_SECONDS = 30


class LawApi:
    """법제처 Open API 근거 출처."""

    def __init__(self, oc: str | None = None) -> None:
        self.oc = oc if oc is not None else os.environ.get("LAW_OC", "")

    def _once(self, req: Request) -> dict[str, Any]:
        query = {**req.args, "target": req.op, "type": "JSON", "OC": self.oc}
        url = f"{BASE}?{urllib.parse.urlencode(query)}"
        try:
            with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as res:
                text = res.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code == 429 or exc.code >= 500:
                raise TransientError(f"Open API {req.op}: HTTP {exc.code}") from None
            raise SourceError(f"Open API {req.op}: HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError) as exc:
            # 오류에 URL(OC 포함)이 실리지 않게 원인을 끊는다.
            raise TransientError(f"Open API {req.op}: {type(exc).__name__}") from None
        try:
            body = json.loads(text)
        except json.JSONDecodeError:
            raise SourceError(
                f"Open API {req.op}: JSON이 아닌 응답(미신청 항목이거나 인증 문제)"
            ) from None
        if isinstance(body, dict) and "result" in body and "msg" in body:
            raise SourceError(f"Open API {req.op}: 오류 응답")
        return body

    def fetch(self, req: Request) -> dict[str, Any]:
        """요청 하나를 보내 OC 키를 지운 원응답을 돌려준다.

        Raises:
            TransientError: 3번 모두 일시 오류일 때.
            SourceError: 키가 없거나, 모르는 대상이거나, 오류 응답일 때.
        """
        if req.source != LAW_API or req.op not in TARGETS:
            raise SourceError(f"받지 않는 요청: {req.source} {req.op}")
        if "OC" in req.args:
            raise SourceError("요청 인자에 OC를 넣지 않는다. 어댑터가 붙인다")
        if not self.oc:
            raise SourceError("LAW_OC가 없다. just secret run으로 실행한다")
        return scrub(call(lambda: self._once(req)), (self.oc,))
