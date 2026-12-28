import json
from typing import Any

from maat.adapters.call import TransientError
from maat.core.bronze import NotFound, Request
from maat.core.citations import (
    DATA_MISSING,
    FABRICATED,
    FOUND,
    MISSING,
    UNVERIFIED,
    LawCite,
    OrdinanceCite,
    PrecedentCite,
    decide,
    normalize,
    verify,
)

AS_OF = "20200101"
ORDINANCE_6 = "제6조(요금) 요금은 시장이 정한다."
ARTICLE_2020 = {
    "조문": "제4조",
    "제목": "주차환경개선지구의 지정",
    "항": [
        {
            "항번호": "①",
            "내용": "① 시장ㆍ군수 또는 구청장은 ... 비율을 계산할 때 "
            "산입하지 아니한다)이 ...",
        }
    ],
}


def text(body: dict[str, Any]) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False)}]}


class FakeLaw:
    """주차장법 제4조(2020-01-01 판)와 판례 2012추145만 있는 가짜 출처."""

    def __init__(self, down: bool = False) -> None:
        self.down = down
        self.calls: list[Request] = []

    def fetch(self, req: Request) -> dict[str, Any]:
        self.calls.append(req)
        if self.down:
            raise TransientError("law-mcp: ConnectError")
        a = req.args
        if req.op == "verify_citations":
            real = a["text"] == "주차장법 제4조"
            return text({"검증": [{"인용": a["text"], "실존": real}]})
        if req.op == "get_law_as_of_date":
            if a["law_name"] == "주차장법" and a["no"] == "제4조":
                return text({"기준일": a["date"], "조문_원문": ARTICLE_2020})
            return text({"결과": "없음", "요청_조문": a["no"]})
        if req.op == "get_ordinance":
            if a["no"] == "제6조":
                return text({"조문": [{"조": "제6조", "내용": ORDINANCE_6}]})
            return text({"결과": "없음"})
        if req.op == "get_precedent":
            if a["case_no"] == "2012추145":
                return text({"사건번호": "2012추145"})
            raise NotFound("찾지 못했다")
        raise AssertionError(req.op)


class MemoryStore:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    def get(self, key: str) -> dict[str, Any] | None:
        return self.rows.get(key)

    def put(self, req: Request, key: str, response: dict[str, Any]) -> bool:
        if key in self.rows:
            return False
        self.rows[key] = response
        return True


def run(cites: list[Any], down: bool = False):
    return verify(FakeLaw(down), MemoryStore(), cites, AS_OF)


def test_real_citations_pass_and_verdict_stands() -> None:
    report = run(
        [
            LawCite("주차장법", "제4조", "비율을 계산할 때 산입하지 아니한다"),
            OrdinanceCite("2171833", "제6조", "요금은 시장이 정한다"),
            PrecedentCite("2012추145"),
        ]
    )
    assert [c.status for c in report.checks] == [FOUND, FOUND, FOUND]
    assert decide("위법", report).verdict == "위법"
    assert decide("위법", report).hold is None


def test_missing_article_is_caught() -> None:
    report = run([LawCite("주차장법", "제99조")])
    assert report.checks[0].status == MISSING
    assert report.checks[0].current is False


def test_missing_phrase_is_caught() -> None:
    # 2026년 문구(「제외한다」)는 2020-01-01 판에 없다. 현행본과 견주지 않는다.
    report = run([LawCite("주차장법", "제4조", "비율을 계산할 때 제외한다")])
    assert report.checks[0].status == MISSING
    assert "문구" in report.checks[0].reason


def test_missing_ordinance_article_and_phrase_are_caught() -> None:
    report = run(
        [
            OrdinanceCite("2171833", "제60조"),
            OrdinanceCite("2171833", "제6조", "요금은 구청장이 정한다"),
        ]
    )
    assert [c.status for c in report.checks] == [MISSING, MISSING]


def test_missing_precedent_is_caught() -> None:
    report = run([PrecedentCite("2099추9999")])
    assert report.checks[0].status == MISSING


def test_one_fabricated_cite_holds_the_verdict_and_climbs_levels() -> None:
    report = run([LawCite("주차장법", "제4조"), PrecedentCite("2099추9999")])
    first = decide("적법", report)
    assert (first.verdict, first.hold, first.next_level) == ("보류", FABRICATED, "L2")
    second = decide("적법", report, level="L2")
    assert second.next_level == "L3"


def test_outage_is_not_fabrication() -> None:
    report = run([LawCite("주차장법", "제4조"), PrecedentCite("2012추145")], down=True)
    assert {c.status for c in report.checks} == {UNVERIFIED}
    out = decide("위법", report)
    assert (out.verdict, out.hold, out.next_level) == ("보류", DATA_MISSING, None)


def test_normalize_ignores_spaces_and_dot_forms() -> None:
    assert normalize("시장ㆍ군수 또는\n구청장") == normalize("시장·군수또는 구청장")


def test_results_are_cached_in_bronze() -> None:
    src, store = FakeLaw(), MemoryStore()
    cites = [LawCite("주차장법", "제4조"), PrecedentCite("2012추145")]
    verify(src, store, cites, AS_OF)
    n = len(src.calls)
    verify(src, store, cites, AS_OF)
    assert len(src.calls) == n
