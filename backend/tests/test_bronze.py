import io
import json
import urllib.error
from typing import Any

import httpx
import pytest
from anyio import ClosedResourceError
from mcp.shared.exceptions import McpError
from mcp.types import ErrorData

from maat.adapters import lawapi, lawmaking
from maat.adapters.lawapi import LawApi
from maat.adapters.lawmaking import Lawmaking
from maat.adapters.lawmcp import _transient
from maat.core.bronze import (
    LAW_API,
    LAW_MCP,
    LAWMAKING,
    Request,
    SourceError,
    collect_ordinance,
    collect_precedent,
    fetch_once,
    has_secret,
    linked_law_refs,
    parse_law_ref,
    request_key,
    scrub,
)

OC = "fakeoc123"


def text(body: dict[str, Any]) -> dict[str, Any]:
    """law-mcp 원응답 꼴."""
    return {"content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False)}]}


PAIRS = {
    "조별_연결": [
        {
            "조례_조": "제3조",
            "인용_법_조": ["주차장법 제2조", "주차장법 시행규칙 제1조의2"],
        },
        {"조례_조": "제4조", "연계_법_조": ["주차장법 제4조", "주차장법 제2조"]},
    ]
}


class FakeSource:
    """기준일마다 다른 문안을 주는 가짜 출처. 부른 요청을 센다."""

    def __init__(self) -> None:
        self.calls: list[Request] = []

    def fetch(self, req: Request) -> dict[str, Any]:
        self.calls.append(req)
        if req.op == "compare_ordinance_with_law":
            return text(PAIRS)
        if req.op == "get_ordinance":
            return text({"조례": req.args["mst"]})
        if req.op == "get_law_as_of_date":
            return text({"조": req.args["no"], "기준일": req.args["date"]})
        return {"PrecService": {"판례정보일련번호": req.args["ID"]}}


class MemoryStore:
    def __init__(self) -> None:
        self.rows: dict[str, tuple[Request, dict[str, Any]]] = {}

    def get(self, key: str) -> dict[str, Any] | None:
        row = self.rows.get(key)
        return row[1] if row else None

    def put(self, req: Request, key: str, response: dict[str, Any]) -> bool:
        if key in self.rows:
            return False
        self.rows[key] = (req, response)
        return True


def test_request_key_ignores_arg_order() -> None:
    a = Request(
        LAW_MCP, "get_law_as_of_date", {"law_name": "주차장법", "date": "20200101"}
    )
    b = Request(
        LAW_MCP, "get_law_as_of_date", {"date": "20200101", "law_name": "주차장법"}
    )
    assert request_key(a) == request_key(b)
    c = Request(
        LAW_MCP, "get_law_as_of_date", {"law_name": "주차장법", "date": "20210101"}
    )
    assert request_key(a) != request_key(c)


def test_parse_law_ref() -> None:
    assert parse_law_ref("주차장법 시행규칙 제1조의2") == (
        "주차장법 시행규칙",
        "제1조의2",
    )
    assert parse_law_ref("지방자치법 제22조") == ("지방자치법", "제22조")
    with pytest.raises(ValueError):
        parse_law_ref("주차장법")


def test_linked_law_refs_dedup_and_filter() -> None:
    assert linked_law_refs(PAIRS) == [
        ("주차장법", "제2조"),
        ("주차장법", "제4조"),
        ("주차장법 시행규칙", "제1조의2"),
    ]
    assert linked_law_refs(PAIRS, ("제4조",)) == [
        ("주차장법", "제2조"),
        ("주차장법", "제4조"),
    ]


def test_collect_saves_ordinance_and_laws_once() -> None:
    src, store = FakeSource(), MemoryStore()
    got = collect_ordinance(src, store, "2171833", "20200101")
    assert got.fetched == 5 and got.reused == 0  # 짝 목록, 조례, 조문 셋
    again = collect_ordinance(src, store, "2171833", "20200101")
    assert again.fetched == 0 and again.reused == 5
    assert len(src.calls) == 5
    assert len(store.rows) == 5


def test_changing_as_of_fetches_that_days_article() -> None:
    src, store = FakeSource(), MemoryStore()
    collect_ordinance(src, store, "2171833", "20200101", ("제4조",))
    got = collect_ordinance(src, store, "2171833", "20250101", ("제4조",))
    # 조례와 짝 목록은 mst가 판을 정하므로 다시 쓰고, 조문만 새 기준일로 받는다.
    assert got.fetched == 2 and got.reused == 2
    dates = sorted(
        json.loads(r[1]["content"][0]["text"])["기준일"]
        for r in store.rows.values()
        if r[0].op == "get_law_as_of_date"
    )
    assert dates == ["20200101", "20200101", "20250101", "20250101"]


def test_bad_as_of_is_refused() -> None:
    with pytest.raises(ValueError):
        collect_ordinance(FakeSource(), MemoryStore(), "1", "2020-01-01")


def test_precedent_saved_once() -> None:
    src, store = FakeSource(), MemoryStore()
    assert collect_precedent(src, store, "172734") is True
    assert collect_precedent(src, store, "172734") is False
    assert len(src.calls) == 1


def test_scrub_removes_oc_everywhere() -> None:
    raw = {
        "PrecService": {
            "판례상세링크": f"/DRF/lawService.do?OC={OC}&target=prec&ID=1",
            "판례내용": f"본문 {OC} 끝",
            "목록": [{"주소": f"https://x?OC={OC}"}, {"사건번호": "2012추145"}],
        }
    }
    clean = scrub(raw, (OC,))
    assert not has_secret(clean, (OC,))
    assert clean["PrecService"]["판례내용"] == "본문 *** 끝"
    assert clean["PrecService"]["목록"] == [{}, {"사건번호": "2012추145"}]
    assert has_secret(raw, (OC,))


def test_fetch_once_refuses_response_with_oc() -> None:
    class Leaky:
        def fetch(self, req: Request) -> dict[str, Any]:
            return {"링크아님": "https://x?OC=abc"}

    store = MemoryStore()
    with pytest.raises(SourceError):
        fetch_once(Leaky(), store, Request(LAW_API, "prec", {"ID": "1"}))
    assert store.rows == {}


class FakeHttp(io.BytesIO):
    def __enter__(self) -> FakeHttp:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def test_lawapi_scrubs_oc_and_hides_it_from_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []

    def ok(url: str, timeout: float) -> FakeHttp:
        seen.append(url)
        body = {"PrecService": {"판례상세링크": f"?OC={OC}", "사건번호": "2012추145"}}
        return FakeHttp(json.dumps(body, ensure_ascii=False).encode())

    monkeypatch.setattr(lawapi.urllib.request, "urlopen", ok)
    got = LawApi(OC).fetch(Request(LAW_API, "prec", {"ID": "172734"}))
    assert f"OC={OC}" in seen[0]  # 키는 요청에만 붙는다
    assert not has_secret(got, (OC,))
    assert got == {"PrecService": {"사건번호": "2012추145"}}

    def down(url: str, timeout: float) -> FakeHttp:
        raise urllib.error.URLError(f"연결 실패 {url}")

    monkeypatch.setattr(lawapi.urllib.request, "urlopen", down)
    monkeypatch.setattr(lawapi, "call", lambda fn: fn())
    with pytest.raises(Exception) as info:
        LawApi(OC).fetch(Request(LAW_API, "prec", {"ID": "1"}))
    assert OC not in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__


def test_lawapi_refuses_oc_in_args_and_missing_key() -> None:
    with pytest.raises(SourceError):
        LawApi(OC).fetch(Request(LAW_API, "prec", {"ID": "1", "OC": OC}))
    with pytest.raises(SourceError):
        LawApi("").fetch(Request(LAW_API, "prec", {"ID": "1"}))


def test_lawmcp_transient_errors() -> None:
    req = httpx.Request("POST", "https://x")
    busy = httpx.HTTPStatusError(
        "x", request=req, response=httpx.Response(503, request=req)
    )
    bad = httpx.HTTPStatusError(
        "x", request=req, response=httpx.Response(404, request=req)
    )
    assert _transient(ExceptionGroup("g", [busy]))
    assert _transient(httpx.ConnectError("x"))
    assert not _transient(ExceptionGroup("g", [bad]))
    assert not _transient(ValueError("x"))
    upstream = McpError(
        ErrorData(code=-32603, message="법제처 API 오류 — 잠시 후 다시 시도할 것.")
    )
    assert _transient(ExceptionGroup("g", [upstream]))
    assert _transient(
        ExceptionGroup("g", [ExceptionGroup("h", [ClosedResourceError()])])
    )
    assert not _transient(McpError(ErrorData(code=-32001, message="다시 시도")))


def test_lawapi_ordinance_list_uses_search_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []

    def ok(url: str, timeout: float) -> FakeHttp:
        seen.append(url)
        return FakeHttp(json.dumps({"OrdinSearch": {"totalCnt": "0"}}).encode())

    monkeypatch.setattr(lawapi.urllib.request, "urlopen", ok)
    LawApi(OC).fetch(Request(LAW_API, "ordin-list", {"query": "화천군", "nw": "2"}))
    LawApi(OC).fetch(Request(LAW_API, "ordin", {"MST": "842499"}))
    assert "/DRF/lawSearch.do?" in seen[0] and "target=ordin" in seen[0]
    assert "/DRF/lawService.do?" in seen[1] and "MST=842499" in seen[1]
    with pytest.raises(SourceError):
        LawApi(OC).fetch(Request(LAW_API, "law", {"MST": "1"}))


def test_lawmaking_urls_scrub_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    """의견제시 API(#44): 목록·상세 주소, 응답의 OC 지우기, 403과 오류 응답."""
    seen: list[str] = []
    body = (
        "<result><retMsg>200</retMsg><totalCnt>1</totalCnt>"
        f'<a href="https://x/y?OC={OC}&amp;caseSeq=1">링크</a>'
        f"<caseSeq>2018000011</caseSeq><note>{OC}</note></result>"
    )

    def ok(url: str, timeout: float) -> FakeHttp:
        seen.append(url)
        return FakeHttp(body.encode())

    monkeypatch.setattr(lawmaking.urllib.request, "urlopen", ok)
    got = Lawmaking(OC).fetch(
        Request(LAWMAKING, "list", {"pageIndex": "2", "pageSize": "100"})
    )
    Lawmaking(OC).fetch(Request(LAWMAKING, "detail", {"caseSeq": "2018000011"}))
    assert "/rest/loLsExample.xml?" in seen[0] and "pageIndex=2" in seen[0]
    assert "/rest/loLsExample/2018000011.xml?" in seen[1]
    assert f"OC={OC}" in seen[0]  # OC는 요청에만 붙는다
    assert not has_secret(got, (OC,))
    assert "<caseSeq>2018000011</caseSeq>" in got["본문"]
    with pytest.raises(SourceError):
        Lawmaking(OC).fetch(Request(LAWMAKING, "detail", {"caseSeq": "1/../x"}))
    with pytest.raises(SourceError):
        Lawmaking(OC).fetch(Request(LAWMAKING, "list", {"OC": OC}))
    with pytest.raises(SourceError):
        Lawmaking("").fetch(Request(LAWMAKING, "list", {}))

    def forbidden(url: str, timeout: float) -> FakeHttp:
        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr(lawmaking.urllib.request, "urlopen", forbidden)
    with pytest.raises(SourceError) as info:
        Lawmaking(OC).fetch(Request(LAWMAKING, "list", {}))
    assert "403" in str(info.value) and OC not in str(info.value)

    monkeypatch.setattr(
        lawmaking.urllib.request,
        "urlopen",
        lambda url, timeout: FakeHttp(b"<result><retMsg>500</retMsg></result>"),
    )
    with pytest.raises(SourceError):
        Lawmaking(OC).fetch(Request(LAWMAKING, "list", {}))
