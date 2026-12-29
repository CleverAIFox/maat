"""국민참여입법센터 정보공개 API에서 자치법규 의견제시 사례를 받는 근거 출처(#44).

받는 것(안내 https://opinion.lawmaking.go.kr/api/apiGuideInfo, 2026-12-29 확인):

- 목록(`list`): `rest/loLsExample.xml`. 인자 pageIndex, pageSize. 응답에
  totalCnt, pageIndex, pageSize와 사례마다 caseSeq, caseNo, caseNm, reqOrgNm,
  reqOrgAsndofiNm, cdtDt가 있다.
- 상세(`detail`): `rest/loLsExample/{caseSeq}.xml`. 응답에 caseNo, caseNm,
  reqOrgNm, reqOrgAsndofiNm, cdtDt와 내용 목록(ctsCls 질의요지·의견·이유, cts)이 있다.

응답은 XML 글 그대로 {"형식": "xml", "본문": 글}로 돌려준다. OC는 환경 변수
LAWMAKING_OC로만 받는다(`just secret run`, secrets.txt의 lawmaking-oc).
로그인 ID에서 나온 값이라 요청 인자, 원응답, 오류 글 어디에도 남기지 않는다.
신청한 IP에서만 허가하므로 403이면 등록 IP가 바뀌었는지 먼저 본다.
"""

from __future__ import annotations

import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from maat.adapters.call import TransientError, call
from maat.core.bronze import LAWMAKING, REDACTED, Request, SourceError, scrub

ROOT = "https://www.lawmaking.go.kr/rest/"
TIMEOUT_SECONDS = 30
# 이보다 오래 걸린 응답은 느려진 것으로 보고 멈춘다(#44, 사용자 지시 2026-12-29).
SLOW_SECONDS = 20.0
_OC_PARAM = re.compile(r"([?&](?:amp;)?)OC=[^&\"'<>\s]*")


class Slow(SourceError):
    """응답이 SLOW_SECONDS보다 늦었다. 받던 일을 멈춘다."""


def clean(text: str, oc: str) -> str:
    """응답 글에서 OC를 지운다. 주소 안의 OC 인자는 통째로 지운다."""
    text = _OC_PARAM.sub(lambda m: m.group(1), text)
    return text.replace(oc, REDACTED) if oc else text


class Lawmaking:
    """국민참여입법센터 정보공개 API 근거 출처."""

    def __init__(self, oc: str | None = None) -> None:
        self.oc = oc if oc is not None else os.environ.get("LAWMAKING_OC", "")

    def url(self, req: Request) -> str:
        """요청 주소(OC 포함). 화면과 기록에 쓰지 않는다."""
        if req.op == "list":
            path, query = "loLsExample.xml", dict(req.args)
        else:
            seq = req.args.get("caseSeq", "")
            if not seq.isdigit():
                raise SourceError("상세 요청의 caseSeq는 숫자다")
            path, query = f"loLsExample/{seq}.xml", {}
        return f"{ROOT}{path}?{urllib.parse.urlencode({'OC': self.oc, **query})}"

    def _once(self, req: Request) -> dict[str, Any]:
        began = time.monotonic()
        try:
            with urllib.request.urlopen(self.url(req), timeout=TIMEOUT_SECONDS) as res:
                text = res.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code == 429 or exc.code >= 500:
                raise TransientError(f"의견제시 {req.op}: HTTP {exc.code}") from None
            raise SourceError(f"의견제시 {req.op}: HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError) as exc:
            # 오류에 주소(OC 포함)가 실리지 않게 원인을 끊는다.
            raise TransientError(f"의견제시 {req.op}: {type(exc).__name__}") from None
        took = time.monotonic() - began
        if took > SLOW_SECONDS:
            raise Slow(f"의견제시 {req.op}: {took:.0f}초 걸림")
        ret = re.search(r"<retMsg>(.*?)</retMsg>", text)
        if not ret or ret.group(1).strip() != "200":
            raise SourceError(f"의견제시 {req.op}: 오류 응답")
        return {"형식": "xml", "본문": clean(text, self.oc)}

    def fetch(self, req: Request) -> dict[str, Any]:
        """요청 하나를 보내 OC를 지운 원응답을 돌려준다.

        Raises:
            TransientError: 3번 모두 일시 오류일 때.
            SourceError: OC가 없거나, 모르는 요청이거나, 오류 응답·403일 때.
            Slow: 응답이 늦었을 때.
        """
        if req.source != LAWMAKING or req.op not in ("list", "detail"):
            raise SourceError(f"받지 않는 요청: {req.source} {req.op}")
        if "OC" in req.args:
            raise SourceError("요청 인자에 OC를 넣지 않는다. 어댑터가 붙인다")
        if not self.oc:
            raise SourceError("LAWMAKING_OC가 없다. just secret run으로 실행한다")
        return scrub(call(lambda: self._once(req)), (self.oc,))
