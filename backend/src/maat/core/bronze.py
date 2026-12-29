"""브론즈: 법제처 원응답을 고친 데 없이 저장한다(메달리온, ADR-0013 결정 1-1, #83).

- 요청 하나(출처, 동작, 인자)에 키 하나를 매긴다. 같은 요청은 다시 받지 않고 한 번만
  저장한다(fetch_once).
- 저장 전에 OC 키를 지운다. 지우는 것은 OC 값 자체, OC=가 든 문자열, 이름에 「링크」가
  든 칸(법제처 상세 링크에 OC가 들어 있다, #8)뿐이다. 나머지는 받은 그대로 둔다.
- 기준일은 법령 조문의 시점을 정한다(ADR-0007). 조례는 자치법규일련번호(mst)가 판을
  정하므로 기준일을 키에 넣지 않는다.
- 판례도 저장해 뒤에 판단 기준을 뽑는다(사용자 지시, 2026-12-28).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from maat.core.ports import BronzeStore, Source

LAW_MCP = "law-mcp"
LAW_API = "law-api"
# 국민참여입법센터 정보공개 API(자치법규 의견제시 사례, #44).
LAWMAKING = "lawmaking"
REDACTED = "***"
DATE = re.compile(r"^\d{8}$")
LAW_REF = re.compile(r"^(?P<law>.+?)\s*(?P<no>제\d+조(?:의\d+)?)$")


class SourceError(Exception):
    """다시 해도 안 되는 출처 오류. 저장하지 않는다."""


class NotFound(SourceError):
    """출처가 그런 것이 없다고 답했다(없는 판례 등). 장애가 아니다."""


class Unavailable(Exception):  # noqa: N818
    """출처 장애. 다시 해 볼 만하다. 없다는 뜻이 아니다."""


@dataclass(frozen=True)
class Request:
    """근거 출처에 보내는 요청 하나.

    Attributes:
        source: LAW_MCP, LAW_API, LAWMAKING 가운데 하나.
        op: law-mcp 도구 이름이나 Open API 대상(prec 등).
        args: 인자. 비밀값(OC)은 넣지 않는다. 어댑터가 따로 붙인다.
    """

    source: str
    op: str
    args: dict[str, str] = field(default_factory=dict)

    @property
    def as_of(self) -> str | None:
        """기준일(YYYYMMDD). 기준일이 없는 요청은 None."""
        return self.args.get("date")


def request_key(req: Request) -> str:
    """요청의 키. 인자 순서가 달라도 같은 요청이면 같은 키다."""
    canon = json.dumps(
        [req.source, req.op, req.args], ensure_ascii=False, sort_keys=True
    )
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def scrub(obj: Any, secrets: tuple[str, ...] = ()) -> Any:
    """응답에서 OC 키를 지운다. 다른 값은 그대로 둔다.

    Args:
        obj: JSON으로 읽은 응답.
        secrets: 지울 비밀값(OC 값). 빈 문자열은 무시한다.

    Returns:
        지운 사본.
    """
    keep = tuple(s for s in secrets if s)
    if isinstance(obj, dict):
        return {
            k: scrub(v, keep)
            for k, v in obj.items()
            if "링크" not in k and not (isinstance(v, str) and "OC=" in v)
        }
    if isinstance(obj, list):
        return [scrub(v, keep) for v in obj]
    if isinstance(obj, str):
        for s in keep:
            obj = obj.replace(s, REDACTED)
    return obj


def has_secret(obj: Any, secrets: tuple[str, ...] = ()) -> bool:
    """응답에 OC 키가 남았는지 본다. 시험과 저장 직전 검사에 쓴다."""
    text = json.dumps(obj, ensure_ascii=False)
    return "OC=" in text or any(s and s in text for s in secrets)


def payload(response: dict[str, Any]) -> dict[str, Any]:
    """law-mcp 원응답의 첫 글 내용을 JSON으로 읽는다.

    Raises:
        SourceError: 글이 없거나 JSON이 아닐 때.
    """
    for item in response.get("content", []):
        if item.get("type") == "text":
            try:
                body = json.loads(item["text"])
            except json.JSONDecodeError as exc:
                raise SourceError("law-mcp 응답이 JSON이 아니다") from exc
            if isinstance(body, dict):
                return body
    raise SourceError("law-mcp 응답에 글이 없다")


def parse_law_ref(ref: str) -> tuple[str, str]:
    """「주차장법 시행규칙 제1조의2」를 (법령명, 조 번호)로 나눈다.

    Raises:
        ValueError: 조 번호로 끝나지 않을 때.
    """
    m = LAW_REF.match(ref.strip())
    if not m:
        raise ValueError(f"조 번호로 끝나지 않는다: {ref}")
    return m["law"], m["no"]


def fetch_once(
    source: Source, store: BronzeStore, req: Request
) -> tuple[dict[str, Any], bool]:
    """저장한 원응답이 있으면 그것을, 없으면 받아 저장하고 돌려준다.

    Returns:
        (원응답, 새로 받았는지).

    Raises:
        SourceError: 출처 오류이거나 응답에 OC 키가 남았을 때. 저장하지 않는다.
    """
    key = request_key(req)
    saved = store.get(key)
    if saved is not None:
        return saved, False
    response = source.fetch(req)
    if has_secret(response):
        raise SourceError("응답에 OC 키가 남았다. 저장하지 않는다")
    store.put(req, key, response)
    return response, True


@dataclass
class Collected:
    """collect_ordinance의 결과.

    Attributes:
        mst: 조례의 자치법규일련번호.
        as_of: 기준일.
        law_refs: 받은 상위법 조문(법령명, 조 번호).
        fetched: 새로 받은 요청 수.
        reused: 저장한 것을 다시 쓴 요청 수.
    """

    mst: str
    as_of: str
    law_refs: list[tuple[str, str]] = field(default_factory=list)
    fetched: int = 0
    reused: int = 0

    def count(self, fresh: bool) -> None:
        """요청 하나를 센다."""
        if fresh:
            self.fetched += 1
        else:
            self.reused += 1


def linked_law_refs(
    pairs: dict[str, Any], articles: tuple[str, ...] = ()
) -> list[tuple[str, str]]:
    """compare_ordinance_with_law의 짝 목록에서 상위법 조문을 뽑는다.

    Args:
        pairs: 짝 목록 응답의 내용(payload).
        articles: 고를 조례 조(「제4조」 꼴). 비우면 모든 조.

    Returns:
        겹치지 않게 정렬한 (법령명, 조 번호).
    """
    refs: set[tuple[str, str]] = set()
    for row in pairs.get("조별_연결", []):
        if articles and row.get("조례_조") not in articles:
            continue
        for ref in [*row.get("연계_법_조", []), *row.get("인용_법_조", [])]:
            refs.add(parse_law_ref(ref))
    return sorted(refs)


def collect_ordinance(
    source: Source,
    store: BronzeStore,
    mst: str,
    as_of: str,
    articles: tuple[str, ...] = (),
) -> Collected:
    """조례 하나와 거기 걸린 상위법 조문을 기준일 문안으로 모아 브론즈에 저장한다.

    차례: 짝 목록(compare_ordinance_with_law) → 조례 본문(get_ordinance) →
    짝지은 상위법 조문마다 기준일 문안(get_law_as_of_date).

    Args:
        source: 근거 출처.
        store: 브론즈 저장소.
        mst: 조례의 자치법규일련번호. 조례의 판을 정한다.
        as_of: 기준일(YYYYMMDD). 상위법 조문의 판을 정한다.
        articles: 고를 조례 조. 비우면 모든 조.

    Returns:
        받은 조문과 요청 수.

    Raises:
        ValueError: 기준일이 YYYYMMDD가 아닐 때.
        SourceError: 출처 오류.
    """
    if not DATE.match(as_of):
        raise ValueError(f"기준일은 YYYYMMDD로 쓴다: {as_of}")
    out = Collected(mst=mst, as_of=as_of)
    pairs, fresh = fetch_once(
        source, store, Request(LAW_MCP, "compare_ordinance_with_law", {"mst": mst})
    )
    out.count(fresh)
    _, fresh = fetch_once(
        source, store, Request(LAW_MCP, "get_ordinance", {"mst": mst})
    )
    out.count(fresh)
    out.law_refs = linked_law_refs(payload(pairs), articles)
    for law, no in out.law_refs:
        req = Request(
            LAW_MCP, "get_law_as_of_date", {"law_name": law, "no": no, "date": as_of}
        )
        _, fresh = fetch_once(source, store, req)
        out.count(fresh)
    return out


def collect_precedent(source: Source, store: BronzeStore, prec_id: str) -> bool:
    """판례 본문(판결문 전문 포함)을 Open API로 받아 브론즈에 저장한다.

    law-mcp get_precedent는 판례내용을 잘라 주므로 전문은 Open API로 받는다.

    Returns:
        새로 받았으면 참.
    """
    _, fresh = fetch_once(source, store, Request(LAW_API, "prec", {"ID": prec_id}))
    return fresh
