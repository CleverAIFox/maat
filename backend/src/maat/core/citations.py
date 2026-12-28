"""인용 검증: 판정자가 댄 근거가 진짜인지 AI 없이 확인한다(#85, ADR-0006).

vault 「maat 판단 보류와 재시도 정책」 4절을 따른다.

- 법령 조문: 판정 기준일에 시행 중이던 그 조의 문안(get_law_as_of_date)에 있어야 한다.
  인용 문구가 있으면 그 문안에 그대로 들어 있어야 한다. 현행본과 견주지 않는다.
  law-mcp verify_citations(조 단위, 현행본)의 답도 받아 기록하지만 결과를 바꾸지 않는다.
- 조례 조문: 자치법규일련번호(mst)가 정한 판의 그 조에 있어야 하고, 문구도 같다.
- 판례: 사건번호로 실제로 조회돼야 한다.

결과는 셋이다. 있음, 없음(지어냄), 확인 못 함(출처 장애). 「확인 못 함」은 없다는 뜻이
아니다. 하나라도 없으면 판정은 보류(근거를 지어냄)로, 없는 것은 없고 확인 못 한 것이
있으면 보류(자료 빠짐)로 바꾼다(2-1절). 지어낸 근거가 붙은 판정은 확정되지 않는다.

문구 대조는 공백을 지우고 가운뎃점(·, ㆍ, ・)을 하나로 본 뒤 글자 그대로 찾는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from maat.core.bronze import (
    LAW_MCP,
    NotFound,
    Request,
    SourceError,
    Unavailable,
    fetch_once,
    payload,
)

if TYPE_CHECKING:
    from maat.core.ports import BronzeStore, Source

FOUND, MISSING, UNVERIFIED = "있음", "없음", "확인 못 함"
FABRICATED, DATA_MISSING = "근거를 지어냄", "자료 빠짐"
LEVELS = ("L1", "L2", "L3")
DOTS = str.maketrans({"ㆍ": "·", "・": "·", "‧": "·"})


@dataclass(frozen=True)
class LawCite:
    """법령 조문 인용. quote가 있으면 그 문구도 대조한다."""

    law: str
    no: str
    quote: str | None = None


@dataclass(frozen=True)
class OrdinanceCite:
    """조례 조문 인용. mst는 조례의 자치법규일련번호다."""

    mst: str
    no: str
    quote: str | None = None


@dataclass(frozen=True)
class PrecedentCite:
    """판례 인용. 사건번호로 조회한다."""

    case_no: str


type Cite = LawCite | OrdinanceCite | PrecedentCite


@dataclass(frozen=True)
class Check:
    """인용 하나의 검증 결과.

    Attributes:
        cite: 인용.
        status: FOUND, MISSING, UNVERIFIED 가운데 하나.
        reason: 그렇게 본 까닭.
        current: law-mcp verify_citations가 본 현행본 실존 여부. 기록만 한다.
    """

    cite: Cite
    status: str
    reason: str
    current: bool | None = None


@dataclass
class Report:
    """인용 검증 결과 묶음."""

    checks: list[Check] = field(default_factory=list)

    @property
    def fabricated(self) -> list[Check]:
        """없는 인용."""
        return [c for c in self.checks if c.status == MISSING]

    @property
    def unverified(self) -> list[Check]:
        """출처 장애로 확인하지 못한 인용."""
        return [c for c in self.checks if c.status == UNVERIFIED]


@dataclass(frozen=True)
class Outcome:
    """인용 검증을 거친 판정.

    Attributes:
        verdict: 판정자의 결론 그대로이거나 「보류」.
        hold: 보류 원인(2-1절). 확정이면 None.
        next_level: 보류일 때 다음 단계. 근거를 지어냄은 L2, 또 그러면 L3.
            자료 빠짐은 None(자료가 모이면 같은 단계로 다시 판정한다).
    """

    verdict: str
    hold: str | None = None
    next_level: str | None = None


def normalize(text: str) -> str:
    """문구 대조용으로 공백을 지우고 가운뎃점을 하나로 맞춘다."""
    return re.sub(r"\s+", "", text.translate(DOTS))


def texts(obj: Any) -> list[str]:
    """JSON 안의 글을 모두 모은다."""
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [t for v in obj.values() for t in texts(v)]
    if isinstance(obj, list):
        return [t for v in obj for t in texts(v)]
    return []


def contains(body: Any, quote: str) -> bool:
    """body의 글 어딘가에 quote가 그대로 들어 있는지 본다."""
    want = normalize(quote)
    return bool(want) and any(want in normalize(t) for t in texts(body))


def _get(source: Source, store: BronzeStore, req: Request) -> dict[str, Any]:
    response, _ = fetch_once(source, store, req)
    return payload(response)


def _current(source: Source, store: BronzeStore, cite: LawCite) -> bool | None:
    """verify_citations가 본 현행본 실존 여부. 못 보면 None."""
    req = Request(LAW_MCP, "verify_citations", {"text": f"{cite.law} {cite.no}"})
    try:
        rows = _get(source, store, req).get("검증", [])
    except SourceError, Unavailable:
        return None
    return bool(rows) and all(r.get("실존") is True for r in rows)


def check_law(source: Source, store: BronzeStore, cite: LawCite, as_of: str) -> Check:
    """법령 조문 하나를 기준일 문안으로 검증한다."""
    current = _current(source, store, cite)
    req = Request(
        LAW_MCP,
        "get_law_as_of_date",
        {"law_name": cite.law, "no": cite.no, "date": as_of},
    )
    body = _get(source, store, req)
    article = body.get("조문_원문")
    if body.get("결과") in ("없음", "시행 전") or not article:
        return Check(cite, MISSING, f"기준일 {as_of}의 판에 그 조가 없다", current)
    if cite.quote and not contains(article, cite.quote):
        why = f"기준일 {as_of}의 그 조 문안에 문구가 없다"
        return Check(cite, MISSING, why, current)
    return Check(cite, FOUND, f"기준일 {as_of}의 판에 있다", current)


def check_ordinance(source: Source, store: BronzeStore, cite: OrdinanceCite) -> Check:
    """조례 조문 하나를 그 판(mst)으로 검증한다."""
    req = Request(LAW_MCP, "get_ordinance", {"mst": cite.mst, "no": cite.no})
    body = _get(source, store, req)
    rows = [r for r in body.get("조문", []) if r.get("조") == cite.no]
    if body.get("결과") == "없음" or not rows:
        return Check(cite, MISSING, "그 판에 그 조가 없다")
    if cite.quote and not contains(rows, cite.quote):
        return Check(cite, MISSING, "그 조 문안에 문구가 없다")
    return Check(cite, FOUND, "그 판에 있다")


def check_precedent(source: Source, store: BronzeStore, cite: PrecedentCite) -> Check:
    """판례 하나를 사건번호로 조회한다."""
    req = Request(LAW_MCP, "get_precedent", {"case_no": cite.case_no})
    try:
        _get(source, store, req)
    except NotFound:
        return Check(cite, MISSING, "사건번호로 조회되지 않는다")
    return Check(cite, FOUND, "조회된다")


def verify(source: Source, store: BronzeStore, cites: list[Cite], as_of: str) -> Report:
    """인용을 모두 검증한다. 받은 원응답은 브론즈에 남는다.

    Args:
        source: 근거 출처.
        store: 브론즈 저장소.
        cites: 판정자가 댄 인용.
        as_of: 판정 기준일(YYYYMMDD).

    Returns:
        인용마다의 결과. 출처 장애는 「확인 못 함」으로 남기고 다음 인용으로 간다.
    """
    report = Report()
    for cite in cites:
        try:
            match cite:
                case LawCite():
                    check = check_law(source, store, cite, as_of)
                case OrdinanceCite():
                    check = check_ordinance(source, store, cite)
                case PrecedentCite():
                    check = check_precedent(source, store, cite)
        except NotFound:
            check = Check(cite, MISSING, "출처가 없다고 답했다")
        except (SourceError, Unavailable) as exc:
            check = Check(cite, UNVERIFIED, f"출처 장애: {type(exc).__name__}")
        report.checks.append(check)
    return report


def decide(verdict: str, report: Report, level: str = "L1") -> Outcome:
    """인용 검증 결과로 판정을 확정하거나 보류로 바꾼다(2-1절).

    Args:
        verdict: 판정자의 결론(위법, 적법, 해석 분기).
        report: verify의 결과.
        level: 지금 단계(L1, L2).

    Returns:
        확정이면 결론 그대로. 없는 인용이 있으면 보류(근거를 지어냄)와 다음 단계,
        확인 못 한 인용만 있으면 보류(자료 빠짐).
    """
    if report.fabricated:
        nxt = LEVELS[min(LEVELS.index(level) + 1, len(LEVELS) - 1)]
        return Outcome("보류", FABRICATED, nxt)
    if report.unverified:
        return Outcome("보류", DATA_MISSING, None)
    return Outcome(verdict)
